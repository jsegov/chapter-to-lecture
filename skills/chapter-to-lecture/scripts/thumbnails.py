"""V6 3-Theme 4-Layout High-CTR Educational Thumbnail Studio & Dual VLM Gate.

Compiles up to 3 orthogonal, concept-legible YouTube Dynamic Thumbnails at
``1920x1080`` FHD default (``dpr=1.5`` over a ``1280x720`` logical CSS grid) or
``3840x2160`` 4K UHD (``--uhd``, ``dpr=3.0``) under a strict ``<= 10 MB`` ceiling
(well below YouTube's 50 MB cap while preserving the ``>= 1280x720`` Test & Compare floor):

  1. Full 3-theme support (``warm_chalkboard`` default, ``engineering_vellum``,
     ``editorial_broadsheet``), failing fast on removed legacy presets via
     ``ctl_tokens.ObsidianThemeRemovedError``.
  2. 4 strictly orthogonal layout archetypes (``thumb_big_number_poster.html``,
     ``thumb_full_bleed_paradox.html`` with ``0`` words unlocked,
     ``thumb_magnified_anomaly.html``, ``thumb_split_reality.html``) extending
     ``_thumb_base.html`` with offline vendored ``rough.js`` dry-chalk / red-pencil
     overlays (``outline_black_stroke=False``), zero Split-Mat sidebars, and zero
     4-sided picture frames on ``warm_chalkboard``.
  3. Hard ``$0.00`` linguistic, structural & photometric guardrails:
       - ``lint_thumbnail_jargon()`` (zero Greek symbols, formula pills, insider jargon,
         kicker pills, or dense sentence fragments)
       - ``validate_orthogonal_trio()`` (distinct layouts across A/B/C; max 1 zero-word
         variant; Slot A text-anchored in a 3-slot trio)
       - Refined ``<= 1`` anchor-token ``compute_title_thumb_overlap()``
       - ``lint_paired_title()`` prestige guard
       - ``audit_thumbnail_feed_photometry()`` (internal luminescence on chalkboard vs
         6px dark-ink light-mode keyline on vellum/broadsheet + duration badge safe zone)
       - ``audit_inline_feed_preview_continuity()`` (``t=0:00-0:08`` muted feed preview)
  4. Dual-Mode YouTube Feed Simulator (``youtube_feed_sheet.html``: ``#0F0F0F`` Dark +
     ``#FFFFFF`` Light, desktop + ``168x94`` mobile squint + 4K TV + competitor benchmark).
  5. Dual VLM Gate via ``gemini_qa.py`` enforcing BOTH
     ``cold_viewer_curiosity_pull >= 0.70`` AND ``educational_trust_prestige >= 0.65``
     plus ``factual_math_check == "PASS"`` and bounded max-1 free Playwright copy retry.
  6. ``$0.00`` localized compositing (``--locales es-419,ja-JP``) reusing the exact
     cached zero-text hero PNG across all 4 layouts (including zero-word copy-through)
     + Playwright CJK glyph-tofu check.

CLI usage:
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \\
      uv run --project "$PLUGIN_ROOT" python skills/chapter-to-lecture/scripts/thumbnails.py \\
        --workspace "<CHAPTER_DIR>" \\
        [--plan "<CHAPTER_DIR>/05_output/thumbnails/thumbnail_plan.json"] \\
        [--theme warm_chalkboard|engineering_vellum|editorial_broadsheet] \\
        [--dpr 1.5] [--uhd] [--legacy-2mb] [--feed-sheet [PATH]] \\
        [--batch] [--locales es-419,ja-JP] \\
        [--video-uri <uri>] [--video-path <local_mp4>] \\
        [--skip-vlm-qa] [--dry-run] [--force] [--json]
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import logging
import math
import os
import re
import shutil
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
from pydantic import BaseModel, Field, field_validator, model_validator

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import critic_audit
import ctl_tokens
import gemini_qa
import genmedia_assets
import render_assets
import run_experiments
import schemas
import visual_bible as visual_bible_mod

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants & Locked V6 High-CTR Craft Parameters
# ---------------------------------------------------------------------------

ThemeId = schemas.ThemeId
DEFAULT_THEME_ID: ThemeId = schemas.DEFAULT_THEME_ID
ObsidianThemeRemovedError = ctl_tokens.ObsidianThemeRemovedError

LayoutArchetype = Literal[
    "big_number_poster",
    "full_bleed_paradox",
    "magnified_anomaly",
    "split_reality",
]
ConceptId = Literal["A", "B", "C"]
HookArchetype = Literal[
    "paradox_metric",
    "visual_riddle",
    "mechanism_anomaly",
    "contrast_split",
]
AccentRole = Literal["highlight", "alert", "pass", "primary", "secondary", "ink"]

ARCHETYPE_TEMPLATE_MAP: dict[LayoutArchetype, str] = {
    "big_number_poster": "thumb_big_number_poster.html",
    "full_bleed_paradox": "thumb_full_bleed_paradox.html",
    "magnified_anomaly": "thumb_magnified_anomaly.html",
    "split_reality": "thumb_split_reality.html",
}

# Logical CSS coordinate grid (invariant across 1080p FHD and 4K UHD exports)
THUMB_LOGICAL_WIDTH_PX = 1280
THUMB_LOGICAL_HEIGHT_PX = 720
THUMB_WIDTH_PX = THUMB_LOGICAL_WIDTH_PX
THUMB_HEIGHT_PX = THUMB_LOGICAL_HEIGHT_PX

# 2026-2027 YouTube 4K TV / Living-Room UHD & File Size Spec
THUMB_DEFAULT_DPR: float = 1.5  # 1920x1080 FHD default master
THUMB_UHD_DPR: float = 3.0  # 3840x2160 4K UHD (--uhd flag)
THUMB_MIN_TEST_COMPARE_WIDTH_PX = 1280  # <720p causes Test & Compare to downscale all 3 to 480p
THUMB_MIN_TEST_COMPARE_HEIGHT_PX = 720
THUMB_MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB strict practical PNG ceiling (YouTube cap = 50 MB)
THUMB_LEGACY_2MB_BYTES = 2 * 1024 * 1024  # Optional --legacy-2mb fallback ceiling
THUMB_JPEG_FALLBACK_QUALITY = 95

# Typography & Hierarchy Guardrails (logical 1280x720 CSS px)
THUMB_MIN_PRIMARY_FONT_PX = 72
THUMB_MIN_SECONDARY_FONT_PX = 56
THUMB_MIN_ANY_TEXT_FONT_PX = 48  # Hard-bans unreadable micro-kickers at 168x94px
THUMB_BIG_NUMBER_MIN_PX = 150
THUMB_BIG_NUMBER_MAX_PX = 240
THUMB_MAX_TEXT_ELEMENTS = 2
THUMB_MAX_DISPLAY_WORDS = 3  # 0w unlocked exclusively on full_bleed_paradox
THUMB_FULL_BLEED_MAX_WORDS = 2
THUMB_MAGNIFIED_MAX_WORDS = 2
THUMB_SPLIT_REALITY_MAX_WORDS = 4  # Rare 2+2 twin-label ceiling strictly for split_reality

# Universal YouTube bottom-right duration badge exclusion zone (1280x720 logical px)
YOUTUBE_DURATION_BADGE_BOX: tuple[int, int, int, int] = (1120, 652, 1264, 706)

# Per-Archetype DOM Safe Boxes (1280x720 logical px)
ARCHETYPE_SAFE_BOXES: dict[LayoutArchetype, tuple[int, int, int, int]] = {
    "big_number_poster": (40, 44, 700, 668),
    "full_bleed_paradox": (48, 44, 1180, 640),
    "magnified_anomaly": (44, 40, 1180, 640),
    "split_reality": (36, 32, 1244, 188),
}

# Dual-Axis Watch-Time-Share VLM Gates (curiosity pull + educational prestige)
THUMB_CURIOSITY_PULL_MIN: float = 0.70
THUMB_TRUST_PRESTIGE_MIN: float = 0.65
THUMB_COHESION_ALL_FLAGS_MIN: float = 3.4
THUMB_COHESION_STRICT_MIN: float = 4.0
THUMB_MAX_COPY_RETRIES: int = 1

# Photometric Feed-Pop Floors ($0.00 Pillow/NumPy audit)
Y_YOUTUBE_DARK_BG: float = 0.004777  # Linearized sRGB luminance of #0F0F0F
CHALK_MIN_MEAN_CONTRAST_VS_0F: float = 4.30
CHALK_MIN_CENTER_CONTRAST_VS_0F: float = 5.00
CHALK_MIN_BRIGHT_MASS_FRACTION: float = 0.25
CHALK_MAX_PERIMETER_MEAN_Y: float = 0.12
CHALK_MAX_LEFT38_MEAN_Y: float = 0.45
LIGHT_MIN_MEAN_CONTRAST_VS_0F: float = 8.00
LIGHT_MIN_EDGE_CONTRAST_VS_FF: float = 8.00

# Muted Inline Feed-Preview (0s..8s) & First-30s Promise (0s..35s) Slices
INLINE_PREVIEW_START_OFFSET = "0s"
INLINE_PREVIEW_END_OFFSET = "8s"
FIRST_30S_VIDEO_START_OFFSET = "0s"
FIRST_30S_VIDEO_END_OFFSET = "35s"

# Stage 1 `gemini-decision-2` 9 atomic checks (+ optional 10th when --video-uri passed)
DECISION_TRIAGE_CHECKS: tuple[str, ...] = (
    "mobile_168px_legible",
    "visual_bible_cohesive",
    "concept_metaphor_clear",
    "title_thumb_non_redundant",
    "math_consistent_with_beat",
    "duration_badge_unobstructed",
    "no_clickbait_tropes",
    "cold_viewer_curiosity_pull",
    "educational_trust_prestige",
)

# Composition locks per layout archetype for theme-native NB3 prompts
ARCHETYPE_NB3_COMPOSITION_CLAUSES: dict[LayoutArchetype, str] = {
    "big_number_poster": (
        "COMPOSITION LOCK (big_number_poster): Place an oversized, unmistakable hero object "
        "or expressive physical metaphor in the right/center-right zone (x: 42% to 98%, y: 4% to 100%) "
        "bleeding boldly off the right and bottom edges for cinema scale. Keep the left/center-left "
        "pocket (x: 0% to 44%) calm clean substrate for colossal 200px poster typography, and keep "
        "the bottom-right duration badge corner (x: 87% to 99%, y: 90% to 98%) quiet and clear."
    ),
    "full_bleed_paradox": (
        "COMPOSITION LOCK (full_bleed_paradox): Compose an unmistakable full-bleed edge-to-edge "
        "visual riddle filling 70% to 85% of the entire 16:9 canvas (x: 6% to 94%, y: 6% to 90%), "
        "bleeding boldly off frame edges so a cold viewer grasps the visual paradox in <300ms "
        "even with ZERO text. Never shrink the subject into tiny centered clipart. Keep the "
        "bottom-right duration badge corner (x: 87% to 99%, y: 90% to 98%) calm and clear."
    ),
    "magnified_anomaly": (
        "COMPOSITION LOCK (magnified_anomaly): Render an extreme macro crop filling 80% to 95% "
        "of the 16:9 canvas bleeding off at least two edges, spotlighting one clear visual anomaly "
        "at the specified focal coordinates while keeping the designated headline corner pocket "
        "calm and uncluttered. ABSOLUTELY ZERO AI-drawn arrows, circles, or callout loops "
        "(Playwright rough.js draws deterministic editorial overlays cleanly on top)."
    ),
    "split_reality": (
        "COMPOSITION LOCK (split_reality): Compose a clean symmetric vertical diptych split along "
        "the x=50% centerline comparing two concrete systems, data artifacts, or subtle editorial "
        "mirror states in the lower 75% (y: 24% to 98%), leaving the top band (y: 0% to 24%) clean "
        "substrate for twin bold labels. HARD ANTI-CLICKTRAP CLAUSE: depict contrasting artifacts, "
        "diagrams, or restrained editorial mirror contrast — NEVER stock smiling-vs-angry YouTube "
        "split reaction faces or comic lightning bolts."
    ),
}

THUMB_CONCEPT_METAPHOR_CLAUSE = (
    "CONCEPT-LEGIBLE METAPHOR LAW: Depict concrete, recognizable, domain-legible technical, "
    "scientific, or document artifacts directly tied to the chapter's core tension. "
    "HARD BAN: NO generic abstract sci-fi crystals, floating featureless shards, random "
    "monoliths, shocked open-mouth reaction faces, glossy 3D clickbait arrows, or generic "
    "Wall-Street-suit finance op-ed clichés on technical chapters."
)

CJK_FONT_INSTALL_ADVISORY = (
    "CJK glyph-tofu detected (missing_glyph_ratio > 0.0). Install OS CJK sans fonts before "
    "publishing localized CJK thumbnails (e.g. `sudo apt-get install fonts-noto-cjk` on Ubuntu/Debian)."
)

PUBLISH_PACK_THUMBS_START = "<!-- CTL_SPEC3_DYNAMIC_THUMBNAILS_START -->"
PUBLISH_PACK_THUMBS_END = "<!-- CTL_SPEC3_DYNAMIC_THUMBNAILS_END -->"

# Thin synonym mapping strictly resolved against the active 3-theme manifest (zero hardcoded legacy hexes)
_ACCENT_ROLE_SYNONYMS: dict[str, str] = {
    "highlight": "highlight",
    "amber": "highlight",
    "gold": "highlight",
    "yellow": "highlight",
    "warning": "highlight",
    "alert": "alert",
    "coral": "alert",
    "red": "alert",
    "negative": "alert",
    "pass": "pass",
    "emerald": "pass",
    "green": "pass",
    "positive": "pass",
    "primary": "primary",
    "cyan": "primary",
    "blue": "primary",
    "secondary": "secondary",
    "teal": "secondary",
    "tertiary": "tertiary",
    "purple": "tertiary",
    "ink": "ink",
    "white": "ink",
    "text": "ink",
}

_CAST_KEYWORDS: tuple[str, ...] = (
    "cast",
    "silhouette",
    "human",
    "reviewer",
    "engineer",
    "team",
    "annotator",
    "researcher",
    "analyst",
    "person",
    "people",
)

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

# Zero-Jargon Thumbnail Law regex tables ($0.00 hard gate)
_GREEK_SYMBOL_RE = re.compile(r"[\u0370-\u03FF]")
_FORMULA_PILL_RE = re.compile(
    r"(?:\b[A-Za-z]\s*=\s*-?\d+(?:\.\d+)?\b"
    r"|\b(?:P_e|P_o|R\^2|F1)\s*(?:=|[<>])?"
    r"|\b(?:p_e|p_o|r\^2)\b)",
    re.IGNORECASE,
)
_INSIDER_JARGON_RE = re.compile(
    r"(?:"
    r"\b2\s*[-–]\s*1\s+split\b"
    r"|\bblind\s+review\b"
    r"|\bmodel\s+echo\b"
    r"|\bcohen'?s?\b"
    r"|\bfleiss\b"
    r"|\bkrippendorff\b"
    r"|\bkappa\b"
    r"|\binter[- ]?annotator\b"
    r"|\brubric\b"
    r"|\bchapter\s+\d+\b"
    r"|\bch\.\s*\d+\b"
    r"|\beval\s+harness\b"
    r"|\btrace\s*#?\d+\b"
    r"|\bmethodology\b"
    r"|\bempirical\s+analysis\b"
    r"|\bcomprehensive\s+guide\b"
    r"|\bintroduction\s+to\b"
    r"|\boverview\s+of\b"
    r")",
    re.IGNORECASE,
)
_KICKER_PILL_RE = re.compile(r"(?:[·•|]|\bpass\s*[·•|/]\s*fail\b)", re.IGNORECASE)

# Prestige Title Guard regexes (prohibits clickbait trust collapses & corporate snoozers)
_TITLE_CLICKBAIT_RE = re.compile(
    r"(?:"
    r"\blying\s+to\s+you\b"
    r"|\byou\s+won'?t\s+believe\b"
    r"|\bdestroys\b"
    r"|\bshocking\b"
    r"|\binsane\b"
    r"|\bmind\s+blown\b"
    r"|!!!"
    r")",
    re.IGNORECASE,
)
_TITLE_SNOOZER_RE = re.compile(
    r"^(?:how\s+teams\s+agree|introduction\s+to|overview\s+of|a\s+guide\s+to)\b",
    re.IGNORECASE,
)
_ALLOWED_TITLE_ACRONYMS: frozenset[str] = frozenset(
    {
        "AI",
        "ML",
        "LLM",
        "LLMS",
        "NLP",
        "RL",
        "RAG",
        "API",
        "SQL",
        "CPU",
        "GPU",
        "TPU",
        "RGB",
        "RGBA",
        "UHD",
        "FHD",
        "4K",
        "3D",
        "2D",
        "CTR",
        "VLM",
        "QA",
        "CI",
        "OS",
        "UI",
        "IO",
        "HTTP",
        "JSON",
        "HTML",
        "CSS",
        "JS",
        "PDF",
        "PNG",
    }
)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ThumbnailError(RuntimeError):
    """Base error for V6 Dynamic Thumbnail Studio."""


class ThumbnailValidationError(ValueError):
    """Raised when a thumbnail concept, layout trio, beat citation, or RGBA plate violates contract."""


# ---------------------------------------------------------------------------
# Theme Resolution & Color Helpers
# ---------------------------------------------------------------------------


def _resolve_thumbnail_theme(
    workspace: Path | str | None = None,
    *,
    explicit_theme: str | schemas.ThemeManifest | None = None,
    plan_theme: str | None = None,
    visual_bible: schemas.BookVisualBible | None = None,
) -> schemas.ThemeManifest:
    """Resolve active V6 ``ThemeManifest``; fails fast on removed legacy presets."""
    if isinstance(explicit_theme, schemas.ThemeManifest):
        return explicit_theme
    book_dir = Path(workspace).parent if workspace is not None else None
    for candidate, source in (
        (explicit_theme, "explicit_theme"),
        (plan_theme, "thumbnail_plan.theme_id"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            ctl_tokens.check_not_removed_obsidian_theme(
                candidate,
                source=source,
                book_dir=book_dir,
            )
            return schemas.load_theme_manifest(candidate.strip())
    if workspace is not None:
        return schemas.resolve_theme_manifest(Path(workspace))
    if visual_bible is not None:
        return schemas.load_theme_manifest(visual_bible.aesthetic_preset)
    return schemas.load_theme_manifest(DEFAULT_THEME_ID)


def _resolve_theme_role_hex(
    role_or_token: str,
    theme_manifest: schemas.ThemeManifest,
    tokens: Mapping[str, Any] | None = None,
) -> str:
    """Map a semantic ``AccentRole`` (or synonym) strictly to the active V6 theme's verified hexes."""
    raw = str(role_or_token or "highlight").strip().lower()
    canonical = _ACCENT_ROLE_SYNONYMS.get(raw, raw)

    if canonical == "highlight":
        return theme_manifest.accents.warning_ink
    if canonical == "alert":
        return theme_manifest.accents.negative
    if canonical == "pass":
        return theme_manifest.accents.positive
    if canonical == "primary":
        return theme_manifest.accents.primary
    if canonical == "secondary":
        return theme_manifest.accents.secondary
    if canonical == "tertiary":
        return theme_manifest.accents.tertiary
    if canonical == "ink":
        return theme_manifest.surfaces.text_primary

    palette = (tokens or {}).get("palette") if isinstance(tokens, Mapping) else None
    if isinstance(palette, Mapping):
        for pkey, pval in palette.items():
            if (
                str(pkey).lower() == raw
                and isinstance(pval, str)
                and pval.strip().upper() not in ctl_tokens.BANNED_OBSIDIAN_HEXES
            ):
                return pval.strip()
    return theme_manifest.accents.warning_ink


# ---------------------------------------------------------------------------
# Pure-Python $0.00 Guardrails: Word Count, Jargon, Overlap, Title & Photometry
# ---------------------------------------------------------------------------


def count_display_words(*texts: str | None) -> int:
    """Count displayed content words across thumbnail lines, ignoring bare operator symbols."""
    total = 0
    for text in texts:
        if not text:
            continue
        total += len(_DISPLAY_WORD_RE.findall(str(text)))
    return total


def lint_thumbnail_jargon(*texts: str | None) -> list[str]:
    """Enforce the Zero-Jargon Thumbnail Law ($0.00 pure-Python pre-generation hard gate).

    Rejects:
      - ``banned_greek_symbol``: Greek Unicode characters (e.g. kappa, sigma, mu, lambda)
      - ``banned_formula_pill``: equation/subscript pills (e.g. ``k = 0.48``, ``P_e = 0.87``)
      - ``banned_insider_jargon``: textbook/insider terms (``2-1 SPLIT``, ``BLIND REVIEW``,
        ``MODEL ECHO``, ``COHEN'S KAPPA``, ``CH. 4``, ``RUBRIC``, ``METHODOLOGY``)
      - ``banned_kicker_pill``: mid-dot/pipe micro-kickers (``2 PASS · 1 FAIL``, ``EP 4 | AI``)
      - ``banned_dense_fragment``: dense sentence fragments (>= 5 words in one slot)
    """
    hits: list[str] = []
    for raw in texts:
        if not raw:
            continue
        text = str(raw).strip()
        if not text:
            continue
        greek_m = _GREEK_SYMBOL_RE.search(text)
        if greek_m:
            hits.append(f"banned_greek_symbol ({greek_m.group(0)!r} in {text!r})")
        formula_m = _FORMULA_PILL_RE.search(text)
        if formula_m:
            hits.append(f"banned_formula_pill ({formula_m.group(0)!r} in {text!r})")
        jargon_m = _INSIDER_JARGON_RE.search(text)
        if jargon_m:
            hits.append(f"banned_insider_jargon ({jargon_m.group(0)!r} in {text!r})")
        kicker_m = _KICKER_PILL_RE.search(text)
        if kicker_m:
            hits.append(f"banned_kicker_pill ({kicker_m.group(0)!r} in {text!r})")
        slot_wc = count_display_words(text)
        if slot_wc >= 5 or (slot_wc >= 4 and (";" in text or ":" in text)):
            hits.append(f"banned_dense_fragment ({slot_wc} words in {text!r})")
    return hits


def lint_paired_title(paired_title: str) -> list[str]:
    """Prestige Title Guard ($0.00): flag clickbait hype, corporate snoozers, and bad lengths."""
    advisories: list[str] = []
    cleaned = str(paired_title or "").strip()
    if len(cleaned) > 60:
        advisories.append(f"title_mobile_truncation_risk ({len(cleaned)} chars > 60)")
    elif len(cleaned) < 28:
        advisories.append(f"title_too_terse ({len(cleaned)} chars < 28)")

    cb_m = _TITLE_CLICKBAIT_RE.search(cleaned)
    if cb_m:
        advisories.append(f"clickbait_hype_phrase ({cb_m.group(0)!r} damages educational trust)")

    all_caps_words = [
        tok for tok in re.findall(r"\b[A-Z]{2,}\b", cleaned) if tok not in _ALLOWED_TITLE_ACRONYMS
    ]
    if len(all_caps_words) >= 2:
        advisories.append(f"clickbait_all_caps_shouting ({all_caps_words})")

    sn_m = _TITLE_SNOOZER_RE.search(cleaned)
    if sn_m:
        advisories.append(f"corporate_snoozer_opener ({sn_m.group(0)!r})")
    return advisories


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
    headline_primary: str | None,
    headline_secondary: str | None = None,
) -> tuple[float, bool, list[str]]:
    """Refined short-copy complementarity rule for 0-3 word covers.

    Hard-fails (``is_redundant=True``) when:
      - ``matched_count >= 2`` content tokens echo ``paired_title``, OR
      - a 1-token cover repeats that exact token in ``paired_title``, OR
      - a 3+ token cover echoes ``>= 50%`` of its unique tokens.
    Allows at most 1 numeric/domain anchor bridge token (e.g. ``'85%'`` or ``'ai'``)
    on 2-3 word covers (0 shared tokens preferred).
    """
    thumb_combined = " ".join(p for p in (headline_primary or "", headline_secondary or "") if p)
    thumb_tokens = _extract_content_tokens(thumb_combined)
    if not thumb_tokens:
        return 0.0, False, []
    unique_thumb = set(thumb_tokens)
    title_token_set = set(_extract_content_tokens(paired_title))
    matched_unique = sorted(tok for tok in unique_thumb if tok in title_token_set)
    matched_count = len(matched_unique)
    ratio = round(matched_count / float(len(unique_thumb)), 4)
    is_redundant = (
        matched_count >= 2
        or (len(unique_thumb) == 1 and matched_count == 1)
        or (len(unique_thumb) >= 3 and ratio >= 0.50)
    )
    return ratio, is_redundant, matched_unique


def _srgb_u8_to_linear_y(rgb_u8: np.ndarray) -> np.ndarray:
    """Compute exact WCAG 2.1 linearized sRGB relative luminance ``Y`` array in ``[0, 1]``."""
    s = rgb_u8.astype(np.float64) / 255.0
    lin = np.where(s <= 0.04045, s / 12.92, ((s + 0.055) / 1.055) ** 2.4)
    return 0.2126 * lin[:, :, 0] + 0.7152 * lin[:, :, 1] + 0.0722 * lin[:, :, 2]


def audit_thumbnail_feed_photometry(
    png_path: Path | str,
    theme_id: ThemeId | str = DEFAULT_THEME_ID,
    *,
    dpr: float | None = None,
) -> dict[str, Any]:
    """Run ``$0.00`` pure-NumPy/Pillow photometric feed-pop, framing, and safe-zone audit."""
    path = Path(png_path)
    theme_manifest = _resolve_thumbnail_theme(explicit_theme=theme_id)
    tid = theme_manifest.theme_id

    with Image.open(path) as im:
        rgb = np.asarray(im.convert("RGB"), dtype=np.uint8)

    h, w, _ = rgb.shape
    eff_dpr = float(dpr) if dpr is not None else (float(w) / float(THUMB_LOGICAL_WIDTH_PX))
    y_map = _srgb_u8_to_linear_y(rgb)

    mean_y = float(y_map.mean())
    mean_contrast_vs_0f = (mean_y + 0.05) / (Y_YOUTUBE_DARK_BG + 0.05)

    # Center 60% focal pool (x: 20..80%, y: 20..80%)
    cx0, cx1 = round(w * 0.20), round(w * 0.80)
    cy0, cy1 = round(h * 0.20), round(h * 0.80)
    center_y = float(y_map[cy0:cy1, cx0:cx1].mean())
    center_contrast_vs_0f = (center_y + 0.05) / (Y_YOUTUBE_DARK_BG + 0.05)

    # Bright chalk / luminous mass fraction (pixels with linear Y >= 0.30)
    bright_mass_fraction = float((y_map >= 0.30).mean())

    # Outer 6px perimeter band (scaled proportionally by dpr!)
    band = max(1, min(min(w, h) // 8, round(6.0 * eff_dpr)))
    perim_mask = np.zeros((h, w), dtype=bool)
    perim_mask[:band, :] = True
    perim_mask[h - band :, :] = True
    perim_mask[:, :band] = True
    perim_mask[:, w - band :] = True
    perimeter_mean_y = float(y_map[perim_mask].mean())
    edge_contrast_vs_ff = (1.0 + 0.05) / (perimeter_mean_y + 0.05)

    # Left 38% strip mean Y (catches banned bright Split-Mat cream sidebar on warm_chalkboard!)
    left38_end = max(1, round(w * 0.38))
    left38_mean_y = float(y_map[:, :left38_end].mean())

    # Bottom-right YouTube duration badge safe zone (1120..1264, 652..706 scaled by dpr)
    bx0 = max(0, min(w - 1, round(YOUTUBE_DURATION_BADGE_BOX[0] * eff_dpr)))
    by0 = max(0, min(h - 1, round(YOUTUBE_DURATION_BADGE_BOX[1] * eff_dpr)))
    bx1 = max(bx0 + 1, min(w, round(YOUTUBE_DURATION_BADGE_BOX[2] * eff_dpr)))
    by1 = max(by0 + 1, min(h, round(YOUTUBE_DURATION_BADGE_BOX[3] * eff_dpr)))
    badge_patch = y_map[by0:by1, bx0:bx1]
    badge_mean_y = float(badge_patch.mean())
    badge_std_y = float(badge_patch.std())

    issues: list[str] = []
    if theme_manifest.polarity == "dark_matte":
        min_mean = float(
            theme_manifest.thumbnail.min_mean_contrast_vs_0f or CHALK_MIN_MEAN_CONTRAST_VS_0F
        )
        min_center = float(
            theme_manifest.thumbnail.min_center_contrast_vs_0f or CHALK_MIN_CENTER_CONTRAST_VS_0F
        )
        min_bright = float(
            theme_manifest.thumbnail.min_bright_mass_fraction or CHALK_MIN_BRIGHT_MASS_FRACTION
        )
        if mean_contrast_vs_0f < min_mean:
            issues.append(
                f"chalk_dark_feed_pop_low ({mean_contrast_vs_0f:.2f}:1 < {min_mean:.2f}:1 vs #0F0F0F)"
            )
        if bright_mass_fraction < min_bright and center_contrast_vs_0f < min_center:
            issues.append(
                f"chalk_bright_mass_low (bright={bright_mass_fraction:.3f} < {min_bright:.2f} "
                f"and center_pop={center_contrast_vs_0f:.2f}:1 < {min_center:.2f}:1)"
            )
        if perimeter_mean_y > CHALK_MAX_PERIMETER_MEAN_Y:
            issues.append(
                f"banned_warm_chalkboard_outer_frame (perimeter_mean_Y={perimeter_mean_y:.3f} > "
                f"{CHALK_MAX_PERIMETER_MEAN_Y:.2f})"
            )
        if left38_mean_y > CHALK_MAX_LEFT38_MEAN_Y:
            issues.append(
                f"banned_warm_chalkboard_split_mat_sidebar (left38_mean_Y={left38_mean_y:.3f} > "
                f"{CHALK_MAX_LEFT38_MEAN_Y:.2f})"
            )
    else:
        min_mean_light = float(
            theme_manifest.thumbnail.min_mean_contrast_vs_0f or LIGHT_MIN_MEAN_CONTRAST_VS_0F
        )
        min_edge_ff = float(
            theme_manifest.thumbnail.min_edge_contrast_vs_ff or LIGHT_MIN_EDGE_CONTRAST_VS_FF
        )
        if mean_contrast_vs_0f < min_mean_light:
            issues.append(
                f"light_paper_dark_feed_pop_low ({mean_contrast_vs_0f:.2f}:1 < {min_mean_light:.2f}:1)"
            )
        if edge_contrast_vs_ff < min_edge_ff:
            issues.append(
                f"light_paper_keyline_missing_or_weak (edge_contrast_vs_ffffff="
                f"{edge_contrast_vs_ff:.2f}:1 < {min_edge_ff:.2f}:1; require 6px dark ink keyline)"
            )

    return {
        "theme_id": tid,
        "polarity": theme_manifest.polarity,
        "width_px": w,
        "height_px": h,
        "effective_dpr": round(eff_dpr, 3),
        "mean_Y": round(mean_y, 4),
        "mean_contrast_vs_0f0f0f": round(mean_contrast_vs_0f, 3),
        "center_contrast_vs_0f0f0f": round(center_contrast_vs_0f, 3),
        "bright_mass_fraction": round(bright_mass_fraction, 4),
        "perimeter_mean_Y": round(perimeter_mean_y, 4),
        "edge_contrast_vs_ffffff": round(edge_contrast_vs_ff, 3),
        "left38_mean_Y": round(left38_mean_y, 4),
        "duration_badge_zone_mean_Y": round(badge_mean_y, 4),
        "duration_badge_zone_std_Y": round(badge_std_y, 4),
        "passed": len(issues) == 0,
        "issues": issues,
    }


def audit_inline_feed_preview_continuity(
    video_path: Path | str,
    *,
    theme_id: ThemeId | str = DEFAULT_THEME_ID,
    thumbnail_path: Path | str | None = None,
    paired_title: str | None = None,
) -> dict[str, Any]:
    """Audit ``t=0:00-0:08`` muted YouTube feed-preview continuity against the chosen thumbnail."""
    probe = critic_audit.check_inline_preview_0_8s_frames(
        video_path,
        theme_id=theme_id,
        thumbnail_path=thumbnail_path,
    )
    if paired_title is not None:
        probe = {**probe, "paired_title": paired_title}
    return probe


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


def _choose_headline_font_sizes(
    headline_primary: str | None,
    headline_secondary: str | None,
    *,
    layout_archetype: LayoutArchetype = "big_number_poster",
) -> tuple[int, int, int]:
    """Select generous upright font sizes strictly above hard floors (returns primary, secondary, primary_min)."""
    if not headline_primary:
        return THUMB_MIN_PRIMARY_FONT_PX, THUMB_MIN_SECONDARY_FONT_PX, THUMB_MIN_PRIMARY_FONT_PX

    p_clean = headline_primary.strip()
    p_len = len(p_clean)
    if _CJK_CHAR_RE.search(p_clean):
        p_len = int(p_len * 1.6)

    is_big_num = (
        layout_archetype == "big_number_poster" and p_len <= 6 and bool(re.search(r"\d", p_clean))
    )
    if is_big_num:
        if p_len <= 3:
            p_px = 232
        elif p_len <= 4:
            p_px = 204
        else:
            p_px = 176
        p_min = THUMB_BIG_NUMBER_MIN_PX
    elif layout_archetype == "big_number_poster":
        if p_len <= 8:
            p_px = 136
        elif p_len <= 12:
            p_px = 112
        else:
            p_px = 92
        p_min = THUMB_MIN_PRIMARY_FONT_PX
    elif layout_archetype == "magnified_anomaly":
        if p_len <= 8:
            p_px = 122
        elif p_len <= 12:
            p_px = 104
        else:
            p_px = 88
        p_min = THUMB_MIN_PRIMARY_FONT_PX
    elif layout_archetype == "split_reality":
        if p_len <= 8:
            p_px = 106
        elif p_len <= 12:
            p_px = 90
        else:
            p_px = 76
        p_min = THUMB_MIN_PRIMARY_FONT_PX
    else:
        # full_bleed_paradox optional 1-2w diegetic pocket
        if p_len <= 8:
            p_px = 108
        elif p_len <= 12:
            p_px = 92
        else:
            p_px = 78
        p_min = THUMB_MIN_PRIMARY_FONT_PX

    p_px = max(THUMB_MIN_PRIMARY_FONT_PX, p_px)

    s_px = 76
    if headline_secondary:
        s_clean = headline_secondary.strip()
        s_len = len(s_clean)
        if _CJK_CHAR_RE.search(s_clean):
            s_len = int(s_len * 1.6)
        if layout_archetype == "split_reality":
            if s_len <= 8:
                s_px = 102
            elif s_len <= 12:
                s_px = 86
            else:
                s_px = 72
        else:
            if s_len <= 10:
                s_px = 86
            elif s_len <= 14:
                s_px = 72
            else:
                s_px = 60
    s_px = max(THUMB_MIN_SECONDARY_FONT_PX, s_px)
    return p_px, s_px, p_min


# ---------------------------------------------------------------------------
# Strict V6 Pydantic v2 Schemas
# ---------------------------------------------------------------------------


class AnnotationOverlaySpec(schemas.StrictModel):
    """Deterministic Playwright ``rough.js`` editorial overlay (zero AI arrows, zero black cartoon strokes)."""

    kind: Literal[
        "none",
        "focal_circle_arrow",
        "split_divider",
        "underline_accent",
        "verdict_stamps",
    ] = "none"
    target_cx_pct: float | None = Field(None, ge=10.0, le=90.0)
    target_cy_pct: float | None = Field(None, ge=12.0, le=84.0)
    target_rx_pct: float | None = Field(None, ge=5.0, le=35.0)
    target_ry_pct: float | None = Field(None, ge=5.0, le=35.0)
    arrow_from_pct: tuple[float, float] | None = None
    accent_role: AccentRole = "alert"
    arrow_accent_role: AccentRole = "highlight"
    rough_seed: int = Field(42, ge=1, le=999999)
    # Structural hard-ban on cartoon black outline strokes over powdery chalk
    outline_black_stroke: Literal[False] = False


class ThumbnailConceptSpec(schemas.StrictModel):
    """Single YouTube Dynamic Thumbnail concept bound to a verified storyboard beat & 4-layout grammar."""

    concept_id: ConceptId
    slug: schemas.SlugStr
    layout_archetype: LayoutArchetype = "big_number_poster"
    hook_archetype: HookArchetype = "paradox_metric"
    paired_title: str = Field(..., min_length=15, max_length=70)
    # 0 words UNLOCKED strictly on layout_archetype == "full_bleed_paradox"
    headline_primary: str | None = Field(None, max_length=22)
    headline_secondary: str | None = Field(None, max_length=24)
    text_pocket: Literal["left", "upper_left", "upper_right", "lower_left", "top_split"] = "left"
    accent_role: AccentRole = "highlight"
    secondary_accent_role: AccentRole = "alert"
    annotation: AnnotationOverlaySpec = Field(default_factory=AnnotationOverlaySpec)
    cited_beat_id: str = Field(..., pattern=r"^s[0-9]{2}_b[0-9]{2}$")
    experiment_ref: str | None = None
    nb3_prompt: str = Field(..., min_length=40)
    reuse_transparent_plate: str | None = None
    localized_copy: dict[str, dict[str, str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_thumbnail_v6_copy_and_jargon(self) -> ThumbnailConceptSpec:
        p = (self.headline_primary or "").strip() or None
        s = (self.headline_secondary or "").strip() or None
        if p != self.headline_primary:
            object.__setattr__(self, "headline_primary", p)
        if s != self.headline_secondary:
            object.__setattr__(self, "headline_secondary", s)

        wc = count_display_words(p, s)
        if wc == 0:
            if self.layout_archetype != "full_bleed_paradox":
                raise ValueError(
                    f"0-word thumbnails are unlocked ONLY for layout_archetype='full_bleed_paradox' "
                    f"(got {self.layout_archetype!r} on concept {self.concept_id!r})."
                )
        else:
            if p is None:
                raise ValueError("headline_secondary cannot be set without headline_primary.")
            if self.layout_archetype == "split_reality":
                max_w = THUMB_SPLIT_REALITY_MAX_WORDS
            elif self.layout_archetype == "magnified_anomaly":
                max_w = THUMB_MAGNIFIED_MAX_WORDS
            elif self.layout_archetype == "full_bleed_paradox":
                max_w = THUMB_FULL_BLEED_MAX_WORDS
            else:
                max_w = THUMB_MAX_DISPLAY_WORDS

            if wc > max_w:
                raise ValueError(
                    f"Concept {self.concept_id!r} ({self.layout_archetype}) exceeds max {max_w} "
                    f"display words (got {wc}: {p!r} / {s!r})."
                )
            if self.layout_archetype == "split_reality" and s is None:
                raise ValueError(
                    f"split_reality concept {self.concept_id!r} requires both left "
                    "(headline_primary) and right (headline_secondary) labels."
                )

        jargon_hits = lint_thumbnail_jargon(p, s)
        if jargon_hits:
            raise ValueError(
                f"Concept {self.concept_id!r} violates Zero-Jargon Thumbnail Law: "
                f"{'; '.join(jargon_hits)}"
            )
        return self


def validate_orthogonal_trio(plan: ThumbnailPlan) -> None:
    """Enforce strictly distinct layouts across A/B/C, <=1 zero-word variant, and anchored Slot A."""
    seen_ids: set[str] = set()
    seen_slugs: set[str] = set()
    seen_layouts: dict[str, str] = {}
    zero_word_ids: list[str] = []

    for cand in plan.candidates:
        if cand.concept_id in seen_ids:
            raise ThumbnailValidationError(f"Duplicate thumbnail concept_id: {cand.concept_id!r}")
        seen_ids.add(cand.concept_id)

        if cand.slug in seen_slugs:
            raise ThumbnailValidationError(f"Duplicate thumbnail slug: {cand.slug!r}")
        seen_slugs.add(cand.slug)

        if cand.layout_archetype in seen_layouts:
            other_id = seen_layouts[cand.layout_archetype]
            raise ThumbnailValidationError(
                f"Non-orthogonal layout collision: candidates {other_id!r} and {cand.concept_id!r} "
                f"both use layout_archetype={cand.layout_archetype!r}. Every Test & Compare slot "
                "must use a distinct layout from {big_number_poster, full_bleed_paradox, "
                "magnified_anomaly, split_reality}."
            )
        seen_layouts[cand.layout_archetype] = cand.concept_id

        if cand.headline_primary is None:
            zero_word_ids.append(cand.concept_id)

    if len(zero_word_ids) > 1:
        raise ThumbnailValidationError(
            f"At most 1 zero-word thumbnail is allowed per plan (got {zero_word_ids})."
        )

    if len(plan.candidates) == 3:
        slot_a = next((c for c in plan.candidates if c.concept_id == "A"), None)
        if slot_a is not None and slot_a.headline_primary is None:
            raise ThumbnailValidationError(
                "In a 3-slot Test & Compare trio, Slot 'A' must carry a concrete 1-3 word "
                "anchor (place 0-word full_bleed_paradox in Slot 'B' or 'C')."
            )


class ThumbnailPlan(schemas.StrictModel):
    """Plan defining 1 to 3 genuinely orthogonal V6 YouTube Dynamic Thumbnail variants."""

    schema_version: Literal["2.0"] = "2.0"
    theme_id: ThemeId | None = None
    book_id: schemas.SlugStr | None = None
    chapter_id: schemas.SlugStr | None = None
    lesson_title: str = ""
    duration_label: str | None = None
    candidates: list[ThumbnailConceptSpec] = Field(..., min_length=1, max_length=3)

    @field_validator("theme_id", mode="before")
    @classmethod
    def _reject_removed_theme(cls, v: Any) -> Any:
        if v is None:
            return None
        ctl_tokens.check_not_removed_obsidian_theme(v, source="ThumbnailPlan.theme_id")
        return v

    @model_validator(mode="after")
    def _validate_distinct_orthogonal_candidates(self) -> ThumbnailPlan:
        validate_orthogonal_trio(self)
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
    """Per-candidate generation, photometry, DOM QA, Dual VLM QA, and localization report."""

    concept_id: ConceptId
    slug: schemas.SlugStr
    layout_archetype: LayoutArchetype = "big_number_poster"
    hook_archetype: HookArchetype = "paradox_metric"
    theme_id: ThemeId = DEFAULT_THEME_ID
    paired_title: str
    headline_primary: str | None = None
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
    dpr: float = THUMB_DEFAULT_DPR
    width_px: int = 1920
    height_px: int = 1080
    file_size_bytes: int = Field(0, ge=0)
    display_word_count: int = Field(0, ge=0)
    lexical_overlap_ratio: float = Field(0.0, ge=0.0, le=1.0)
    title_thumb_redundant: bool = False
    jargon_lint_issues: list[str] = Field(default_factory=list)
    title_lint_advisories: list[str] = Field(default_factory=list)
    photometry: dict[str, Any] = Field(default_factory=dict)
    dom_qa_passed: bool = True
    dom_qa_issues: list[str] = Field(default_factory=list)
    decision_triage: dict[str, Any] = Field(default_factory=dict)
    helium_audit: dict[str, Any] = Field(default_factory=dict)
    factual_math_check: Literal["PASS", "FAIL", "SKIPPED"] = "SKIPPED"
    visual_cohesion_score: float | None = Field(default=None, ge=0.0, le=5.0)
    cold_viewer_curiosity_score: float | None = Field(default=None, ge=0.0, le=1.0)
    educational_trust_prestige_score: float | None = Field(default=None, ge=0.0, le=1.0)
    inline_preview_0_8s_aligned: bool | None = None
    passed: bool = True
    failure_reasons: list[str] = Field(default_factory=list)
    retry_count: int = Field(0, ge=0, le=THUMB_MAX_COPY_RETRIES)
    localized_outputs: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ThumbnailPackagingReport(schemas.StrictModel):
    """Top-level ``05_output/thumbnails/packaging_qa_report.json`` V6 manifest."""

    schema_version: Literal["2.0"] = "2.0"
    workspace: str
    theme_id: ThemeId = DEFAULT_THEME_ID
    dpr: float = THUMB_DEFAULT_DPR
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
    inline_preview_dsp: dict[str, Any] = Field(default_factory=dict)
    recommended_upload_order: list[str] = Field(default_factory=list)
    candidates: list[ThumbnailCandidateReport] = Field(default_factory=list)
    advisories: list[str] = Field(default_factory=list)
    telemetry_summary: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


# ---------------------------------------------------------------------------
# Internal Helium Structured Audit Schemas (Stage 2 Dual VLM Gate)
# ---------------------------------------------------------------------------


class HeliumCandidatePackagingAudit(BaseModel):
    """Per-candidate structured response returned by ``gemini-helium`` Stage 2 Dual VLM audit."""

    concept_id: ConceptId
    factual_math_check: Literal["PASS", "FAIL"]
    factual_math_rationale: str = ""
    visual_cohesion_score: float = Field(..., ge=0.0, le=5.0)
    cold_viewer_curiosity_score: float = Field(..., ge=0.0, le=1.0)
    educational_trust_prestige_score: float = Field(..., ge=0.0, le=1.0)
    mobile_168px_legible: bool = True
    visual_bible_cohesive: bool = True
    concept_metaphor_clear: bool = True
    title_thumb_non_redundant: bool = True
    duration_badge_unobstructed: bool = True
    no_clickbait_tropes: bool = True
    first_30s_promise_aligned: bool = True
    inline_preview_0_8s_aligned: bool = True
    no_black_fade_or_logo_bumper: bool = True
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
    """Validate ``cited_beat_id`` against ``director_storyboard.json`` & extract ground truth."""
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
    """Enforce Zero Opaque 4:3 Seam Law: reject unless ``mode == 'RGBA'`` & 4 corners alpha == 0."""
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
# 2. Theme-Native NB3 Prompt Builder, Reference Pack, Caching & Generation
# ---------------------------------------------------------------------------


def _concept_wants_human_cast(concept: ThumbnailConceptSpec) -> bool:
    """F13 fix: detect cast-focused hooks via ``contrast_split`` / ``split_reality`` + cast keywords."""
    prompt_lower = f"{concept.slug} {concept.nb3_prompt}".lower()
    return (
        concept.hook_archetype == "contrast_split"
        or concept.layout_archetype == "split_reality"
        or any(kw in prompt_lower for kw in _CAST_KEYWORDS)
    )


def collect_thumbnail_reference_images(
    concept: ThumbnailConceptSpec,
    *,
    visual_bible: schemas.BookVisualBible | None,
    book_dir: Path | None,
    book_memory: schemas.BookMemory | None,
    workspace_dir: Path,
) -> list[tuple[str, str, bytes, str]]:
    """Collect Visual Bible canonical plates (``PLATE_ORDER``) + optional cast/prop refs (``<= 14``)."""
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

    wants_cast = _concept_wants_human_cast(concept)

    if visual_bible is not None:
        # Use canonical V6 PLATE_ORDER (ref_world_campus, ref_metaphor_object, ref_human_cast, ref_backdrop_texture)
        plate_ids: list[schemas.VisualBiblePlateId] = list(
            genmedia_assets.DEFAULT_BIBLE_REFERENCE_ORDER
        )
        for pid in schemas.PLATE_ORDER:
            if pid not in plate_ids:
                plate_ids.append(pid)
        for pid in plate_ids:
            entry = visual_bible.reference_plates.get(pid)
            if entry is None:
                continue
            cand = Path(entry.path)
            if not cand.is_absolute() and book_dir is not None:
                cand = book_dir / cand
            _add_ref(pid, entry.role, cand)

        # Optional 6-pose diverse cast sheet (`cast_poses_rgba.png`)
        if wants_cast:
            sheet_candidates: list[Path] = []
            if visual_bible.world_kit is not None and visual_bible.world_kit.silhouette_sheet_path:
                sheet_rel = Path(visual_bible.world_kit.silhouette_sheet_path)
                sheet_candidates.append(
                    sheet_rel
                    if sheet_rel.is_absolute() or book_dir is None
                    else (book_dir / sheet_rel)
                )
            if book_dir is not None:
                sheet_candidates.append(book_dir / visual_bible_mod.SILHOUETTE_SHEET_FILENAME)
            for sheet_path in sheet_candidates:
                if sheet_path.is_file():
                    _add_ref(
                        "world_kit_cast_poses_sheet",
                        "Book Story World 6-pose diverse human cast sheet",
                        sheet_path,
                    )
                    break

    if book_memory is not None and book_memory.world_bible is not None:
        wb = book_memory.world_bible
        prompt_lower = f"{concept.slug} {concept.nb3_prompt}".lower()
        prop_items = list(wb.recurring_case_props.items())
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

        if wants_cast and wb.silhouette_pose_dir:
            pose_dir = Path(wb.silhouette_pose_dir)
            if not pose_dir.is_absolute() and book_dir is not None:
                pose_dir = book_dir / pose_dir
            if pose_dir.is_dir():
                for pose_png in sorted(pose_dir.glob("*.png"))[:3]:
                    _add_ref(
                        f"world_pose_{pose_png.stem}",
                        f"Book Story World human cast pose ({pose_png.stem})",
                        pose_png,
                    )

    return refs[: genmedia_assets.MAX_NB3_REFERENCE_IMAGES]


def build_thumbnail_nb3_prompt(
    concept: ThumbnailConceptSpec,
    *,
    theme_manifest: schemas.ThemeManifest | None = None,
    visual_bible: schemas.BookVisualBible | None = None,
    ref_roles: Sequence[tuple[str, str]] = (),
    tokens: Mapping[str, Any] | None = None,
) -> str:
    """Build the locked theme-native zero-text 16:9 NB3 thumbnail hero prompt."""
    theme = theme_manifest or _resolve_thumbnail_theme(visual_bible=visual_bible)
    matching_bible = (
        visual_bible
        if (visual_bible is not None and visual_bible.aesthetic_preset == theme.theme_id)
        else None
    )
    style_lock = (
        matching_bible.style_lock
        if matching_bible is not None
        else schemas.VisualBibleStyleLock(
            immutable_prefix=theme.prompt_dna.immutable_prefix,
            negative_constraints=list(theme.prompt_dna.negative_constraints),
            human_rule=theme.prompt_dna.human_rule,
        )
    )
    primary_hex = _resolve_theme_role_hex(concept.accent_role, theme, tokens)
    secondary_hex = _resolve_theme_role_hex(concept.secondary_accent_role, theme, tokens)

    sections: list[str] = [style_lock.immutable_prefix]
    if ref_roles:
        ref_str = "; ".join(
            f"REF {idx}: {rid} ({role})" for idx, (rid, role) in enumerate(ref_roles, start=1)
        )
        sections.append(f"ATTACHED MASTER STYLE REFERENCES: {ref_str}.")

    if _concept_wants_human_cast(concept):
        sections.append(f"HUMAN FORM RULE: {style_lock.human_rule}")

    sections.append(
        f"HERO SUBJECT ({concept.layout_archetype} / {concept.hook_archetype}): "
        f"{concept.nb3_prompt.strip()}"
    )
    sections.append(ARCHETYPE_NB3_COMPOSITION_CLAUSES[concept.layout_archetype])
    if concept.layout_archetype == "magnified_anomaly":
        cx = concept.annotation.target_cx_pct or 64.0
        cy = concept.annotation.target_cy_pct or 54.0
        sections.append(
            f"FOCAL ANOMALY COORDINATE: Center the anomalous detail cleanly near "
            f"x={cx:.0f}%, y={cy:.0f}% while keeping text pocket {concept.text_pocket!r} open."
        )
    sections.append(
        f"THEME SUBSTRATE & MATERIAL LOCK ({theme.display_name}): {theme.thumbnail.material_clause}"
    )
    sections.append(theme.prompt_dna.thumb_negative_space_clause)
    sections.append(THUMB_CONCEPT_METAPHOR_CLAUSE)
    sections.append(
        f"ALLOWED ACCENTS ({theme.display_name}): anchor focal accents cleanly in "
        f"{primary_hex} and {secondary_hex} harmonizing with {theme.qa_rubric.accent_names_desc}."
    )
    neg = [genmedia_assets.STRICT_ZERO_TEXT_CLAUSE, *style_lock.negative_constraints]
    sections.append("NEGATIVE CONSTRAINTS: " + "; ".join(neg) + ".")
    return "\n".join(sections)


def calibrate_warm_chalkboard_thumbnail_hero(
    rgb_img: Image.Image,
    *,
    theme_manifest: schemas.ThemeManifest | None = None,
) -> Image.Image:
    """Restore matte studio overhead pool (``#2C4038 -> #161F1C``) & chalk pop on dim dark-matte heroes.

    Opaque 16:9 NB3 hero images conditioned on ``#19231F`` Book Visual Bible plates completely cover
    the CSS radial glow pool in ``_thumb_base.html``. When a hero's mean linear luminance falls below
    the ``warm_chalkboard`` natural-luminescence band (``Y < 0.19``), this pure-NumPy pass applies:
      1. An edge-tapered heritage green-slate radial studio pool (zero lift on the outer 6px
         perimeter so ``perimeter_mean_Y`` stays calm and never triggers outer-frame false positives).
      2. A hue-preserving dry-chalk highlight lift capped softly at ``0.94`` linear (zero neon or clip).
    """
    rgb = rgb_img.convert("RGB")
    arr = np.asarray(rgb, dtype=np.uint8)
    y_raw = _srgb_u8_to_linear_y(arr)
    mean_y = float(y_raw.mean())
    if mean_y >= 0.19:
        return rgb

    h, w, _ = arr.shape
    f = arr.astype(np.float32) / 255.0
    lin = np.where(f <= 0.04045, f / 12.92, np.power((f + 0.055) / 1.055, 2.4))
    y = 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = xx / max(1.0, float(w - 1))
    ny = yy / max(1.0, float(h - 1))
    rx = (nx - 0.50) / 0.54
    ry = (ny - 0.46) / 0.54
    radial = np.exp(-1.15 * (rx * rx + ry * ry))
    pool = radial[..., None]

    glow_hex = (
        theme_manifest.thumbnail.glow_center_hex
        if (theme_manifest is not None and theme_manifest.thumbnail.glow_center_hex)
        else "#2C4038"
    )
    gr, gg, gb = ctl_tokens.hex_to_rgb(glow_hex)
    glow_lin = _srgb_u8_to_linear_y(np.array([[[gr, gg, gb]]], dtype=np.uint8))[0, 0]
    glow_vec = np.array([gr, gg, gb], dtype=np.float32) / 255.0
    glow_vec = np.where(
        glow_vec <= 0.04045, glow_vec / 12.92, np.power((glow_vec + 0.055) / 1.055, 2.4)
    )
    glow_unit = glow_vec / max(float(glow_lin), 1e-4)

    deficit = float(np.clip((0.185 - mean_y) / 0.085, 0.35, 1.35))
    slate_lift = glow_unit[None, None, :] * (0.082 * (0.82 + 0.58 * deficit))
    chalk_gain = 1.0 + (0.38 + 0.24 * deficit) * np.clip((y - 0.025) / 0.32, 0.0, 1.0)[
        ..., None
    ] * (0.45 + 0.55 * pool)
    lin_out = lin * chalk_gain + slate_lift * pool * (1.0 - np.clip(y * 1.40, 0.0, 0.88))[..., None]
    lin_out = np.clip(lin_out, 0.0, 0.94)
    srgb = np.where(
        lin_out <= 0.0031308,
        lin_out * 12.92,
        1.055 * np.power(lin_out, 1.0 / 2.4) - 0.055,
    )
    return Image.fromarray(np.clip(np.rint(srgb * 255.0), 0, 255).astype(np.uint8), mode="RGB")


def _resize_hero_bicubic(
    raw_png_bytes: bytes,
    target_size: tuple[int, int] = (1920, 1080),
    *,
    theme_manifest: schemas.ThemeManifest | None = None,
) -> bytes:
    """Decode generated NB3 image, resize via ``BICUBIC``, and apply theme-native substrate calibration."""
    with Image.open(io.BytesIO(raw_png_bytes)) as im:
        rgb = im.convert("RGB")
        if rgb.size != target_size:
            rgb = rgb.resize(target_size, Image.Resampling.BICUBIC)
        if theme_manifest is not None:
            if theme_manifest.polarity == "light_paper":
                rgb = visual_bible_mod.normalize_light_paper_multiply(rgb, theme=theme_manifest)
            elif theme_manifest.polarity == "dark_matte":
                rgb = calibrate_warm_chalkboard_thumbnail_hero(rgb, theme_manifest=theme_manifest)
        buf = io.BytesIO()
        rgb.save(buf, format="PNG", optimize=True)
        return buf.getvalue()


def _generate_dry_run_hero_png(
    concept: ThumbnailConceptSpec,
    out_path: Path,
    *,
    theme_manifest: schemas.ThemeManifest,
    target_size: tuple[int, int] = (1920, 1080),
    tokens: Mapping[str, Any] | None = None,
) -> Path:
    """Synthesize a clean theme-native hero placeholder at ``$0.00`` passing feed photometry."""
    w, h = target_size
    sx = w / float(THUMB_LOGICAL_WIDTH_PX)
    sy = h / float(THUMB_LOGICAL_HEIGHT_PX)

    def _pt(x: float, y: float) -> tuple[int, int]:
        return (round(x * sx), round(y * sy))

    def _box(x0: float, y0: float, x1: float, y1: float) -> list[int]:
        return [round(x0 * sx), round(y0 * sy), round(x1 * sx), round(y1 * sy)]

    acc1 = ctl_tokens.hex_to_rgb(
        _resolve_theme_role_hex(concept.accent_role, theme_manifest, tokens)
    )
    acc2 = ctl_tokens.hex_to_rgb(
        _resolve_theme_role_hex(concept.secondary_accent_role, theme_manifest, tokens)
    )
    ink = ctl_tokens.hex_to_rgb(theme_manifest.surfaces.text_primary)
    pos = ctl_tokens.hex_to_rgb(theme_manifest.accents.positive)
    pri = ctl_tokens.hex_to_rgb(theme_manifest.accents.primary)
    warn_fill = ctl_tokens.hex_to_rgb(theme_manifest.accents.warning_fill)

    if theme_manifest.polarity == "dark_matte":
        # Smooth radial overhead green-slate pool (#2C4038 center -> #161F1C edges, 0 border!)
        center_rgb = np.array(
            ctl_tokens.hex_to_rgb(theme_manifest.surfaces.thumb_glow_center or "#2C4038"),
            dtype=np.float32,
        )
        edge_rgb = np.array(
            ctl_tokens.hex_to_rgb(theme_manifest.surfaces.thumb_glow_edge or "#161F1C"),
            dtype=np.float32,
        )
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        dx = (xx / float(w) - 0.54) / 0.64
        dy = (yy / float(h) - 0.44) / 0.68
        t = np.clip(np.sqrt(dx * dx + dy * dy), 0.0, 1.0)
        bg = (center_rgb * (1.0 - t[:, :, None]) + edge_rgb * t[:, :, None]).astype(np.uint8)
        img = Image.fromarray(bg, mode="RGB")
        draw = ImageDraw.Draw(img)

        # Draw generous high-key Hagoromo chalk masses (>= 35% bright mass, dark outer 6px edge!)
        if concept.layout_archetype == "big_number_poster":
            # Large tilted bright chalk balance board + stacked calibration blocks on right/center-right
            draw.rounded_rectangle(
                _box(660, 74, 1218, 632),
                radius=round(18 * sx),
                fill=ink,
                outline=acc1,
                width=max(2, round(6 * sx)),
            )
            draw.rounded_rectangle(
                _box(704, 120, 1174, 344),
                radius=round(12 * sx),
                fill=acc1,
            )
            draw.rounded_rectangle(
                _box(704, 376, 940, 588),
                radius=round(12 * sx),
                fill=pos,
            )
            draw.rounded_rectangle(
                _box(964, 376, 1174, 588),
                radius=round(12 * sx),
                fill=acc2,
            )
            # Soft glowing chalk arc on center-bottom
            draw.ellipse(
                _box(490, 420, 730, 650),
                fill=pri,
                outline=ink,
                width=max(2, round(5 * sx)),
            )
        elif concept.layout_archetype == "full_bleed_paradox":
            # Twin colossal colliding chalk verdict cards filling 72% of canvas (0-word visual riddle!)
            draw.polygon(
                [_pt(120, 124), _pt(610, 88), _pt(632, 608), _pt(152, 636)],
                fill=ink,
                outline=pos,
                width=max(3, round(8 * sx)),
            )
            draw.polygon(
                [_pt(650, 102), _pt(1152, 134), _pt(1118, 632), _pt(636, 598)],
                fill=acc1,
                outline=acc2,
                width=max(3, round(8 * sx)),
            )
            # Bold checkmark on left card & X on right card
            draw.line(
                [_pt(250, 380), _pt(350, 480), _pt(510, 240)],
                fill=pos,
                width=max(4, round(24 * sx)),
            )
            draw.line([_pt(770, 235), _pt(1010, 485)], fill=acc2, width=max(4, round(24 * sx)))
            draw.line([_pt(1010, 235), _pt(770, 485)], fill=acc2, width=max(4, round(24 * sx)))
        elif concept.layout_archetype == "magnified_anomaly":
            # Extreme macro chalk sheet + highlighted anomalous focal cluster at (target_cx, target_cy)
            draw.rounded_rectangle(
                _box(160, 230, 1210, 650),
                radius=round(18 * sx),
                fill=ink,
                outline=pri,
                width=max(2, round(5 * sx)),
            )
            for row in range(4):
                y0 = 268 + row * 88
                draw.rounded_rectangle(
                    _box(210, y0, 1150, y0 + 56),
                    radius=round(8 * sx),
                    fill=pri if row % 2 == 0 else pos,
                )
            cx = (concept.annotation.target_cx_pct or 64.0) / 100.0 * 1280.0
            cy = (concept.annotation.target_cy_pct or 54.0) / 100.0 * 720.0
            draw.ellipse(
                _box(cx - 120, cy - 90, cx + 120, cy + 90),
                fill=acc2,
                outline=acc1,
                width=max(3, round(8 * sx)),
            )
        else:
            # split_reality: bright balanced twin chalk artifacts in lower 72% (top band clean!)
            draw.rounded_rectangle(
                _box(84, 214, 594, 646),
                radius=round(16 * sx),
                fill=ink,
                outline=pos,
                width=max(2, round(6 * sx)),
            )
            draw.rounded_rectangle(
                _box(128, 260, 550, 460),
                radius=round(10 * sx),
                fill=pos,
            )
            draw.rounded_rectangle(
                _box(686, 214, 1196, 646),
                radius=round(16 * sx),
                fill=acc1,
                outline=acc2,
                width=max(2, round(6 * sx)),
            )
            draw.rounded_rectangle(
                _box(730, 260, 1152, 460),
                radius=round(10 * sx),
                fill=acc2,
            )
    else:
        # Light paper themes: pure flat #FFFFFF paper for 0.00-seam multiply compositing!
        img = Image.new("RGB", (w, h), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        if concept.layout_archetype == "big_number_poster":
            draw.rounded_rectangle(
                _box(690, 90, 1210, 620),
                radius=round(10 * sx),
                fill=warn_fill,
                outline=ink,
                width=max(2, round(5 * sx)),
            )
            draw.rectangle(
                _box(740, 150, 1160, 360),
                fill=pri,
                outline=ink,
                width=max(2, round(4 * sx)),
            )
            draw.ellipse(
                _box(780, 390, 1120, 590),
                fill=acc2,
                outline=ink,
                width=max(2, round(4 * sx)),
            )
        elif concept.layout_archetype == "full_bleed_paradox":
            draw.polygon(
                [_pt(120, 118), _pt(610, 90), _pt(630, 610), _pt(150, 634)],
                fill=warn_fill,
                outline=ink,
                width=max(3, round(6 * sx)),
            )
            draw.polygon(
                [_pt(650, 104), _pt(1152, 134), _pt(1118, 630), _pt(638, 596)],
                fill=pri,
                outline=ink,
                width=max(3, round(6 * sx)),
            )
            draw.line(
                [_pt(250, 380), _pt(350, 480), _pt(510, 240)],
                fill=pos,
                width=max(4, round(20 * sx)),
            )
            draw.line([_pt(770, 235), _pt(1010, 485)], fill=acc2, width=max(4, round(20 * sx)))
            draw.line([_pt(1010, 235), _pt(770, 485)], fill=acc2, width=max(4, round(20 * sx)))
        elif concept.layout_archetype == "magnified_anomaly":
            draw.rectangle(
                _box(180, 230, 1200, 640),
                fill=warn_fill,
                outline=ink,
                width=max(2, round(5 * sx)),
            )
            cx = (concept.annotation.target_cx_pct or 64.0) / 100.0 * 1280.0
            cy = (concept.annotation.target_cy_pct or 54.0) / 100.0 * 720.0
            draw.ellipse(
                _box(cx - 110, cy - 84, cx + 110, cy + 84),
                fill=acc2,
                outline=ink,
                width=max(3, round(6 * sx)),
            )
        else:
            draw.rectangle(
                _box(86, 224, 590, 640),
                fill=pri,
                outline=ink,
                width=max(2, round(5 * sx)),
            )
            draw.rectangle(
                _box(690, 224, 1194, 640),
                fill=warn_fill,
                outline=ink,
                width=max(2, round(5 * sx)),
            )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return _save_bytes_atomic(out_path, buf.getvalue())


def _compute_hero_cache_hash(
    *,
    prompt: str,
    ref_sha256s: Sequence[str],
    visual_bible_sha256: str,
    theme_id: str,
    image_size: str = "1K",
    target_size: tuple[int, int] = (1920, 1080),
    model_id: str = genmedia_assets.GENMEDIA_MODEL,
) -> str:
    return schemas.canonical_sha256(
        {
            "schema": "thumbnail_nb3_hero_v2",
            "theme_id": theme_id,
            "model_id": model_id,
            "aspect_ratio": "16:9",
            "image_size": image_size,
            "target_size": list(target_size),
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
    theme_manifest: schemas.ThemeManifest,
    visual_bible: schemas.BookVisualBible | None,
    book_dir: Path | None,
    book_memory: schemas.BookMemory | None,
    tokens: Mapping[str, Any],
    dpr: float = THUMB_DEFAULT_DPR,
    batch: bool = False,
    dry_run: bool = False,
    force: bool = False,
    client: Any | None = None,
    usage_ledger: gemini_qa.UsageLedger | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, dict[str, Any]]:
    """Resolve, validate, cache, or generate theme-native hero images for every candidate."""
    cache_dir = thumbs_dir / ".hero_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    matching_bible = (
        visual_bible
        if (visual_bible is not None and visual_bible.aesthetic_preset == theme_manifest.theme_id)
        else None
    )
    bible_sha = matching_bible.visual_bible_sha256 if matching_bible is not None else ""
    target_size = (round(THUMB_LOGICAL_WIDTH_PX * dpr), round(THUMB_LOGICAL_HEIGHT_PX * dpr))
    nb3_image_size = "2K" if dpr >= 2.5 else "1K"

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
            visual_bible=matching_bible,
            book_dir=book_dir,
            book_memory=book_memory,
            workspace_dir=workspace_dir,
        )
        ref_roles = [(rid, role) for rid, role, _, _ in refs]
        ref_bytes = [raw for _, _, raw, _ in refs]
        ref_shas = [sha for _, _, _, sha in refs]
        full_prompt = build_thumbnail_nb3_prompt(
            concept,
            theme_manifest=theme_manifest,
            visual_bible=matching_bible,
            ref_roles=ref_roles,
            tokens=tokens,
        )
        cache_hash = _compute_hero_cache_hash(
            prompt=full_prompt,
            ref_sha256s=ref_shas,
            visual_bible_sha256=bible_sha,
            theme_id=theme_manifest.theme_id,
            image_size=nb3_image_size,
            target_size=target_size,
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
            _generate_dry_run_hero_png(
                concept,
                stub_png,
                theme_manifest=theme_manifest,
                target_size=target_size,
                tokens=tokens,
            )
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
                image_size=nb3_image_size,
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
            fallback_image_size=nb3_image_size,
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
            resized_bytes = _resize_hero_bicubic(
                payloads[0], target_size=target_size, theme_manifest=theme_manifest
            )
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
                image_size=nb3_image_size,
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
                fallback_image_size=nb3_image_size,
                fallback_thinking_level="medium",
                wall_s=wall_s,
            )
            if usage_ledger is not None:
                usage_ledger.record(tel)
            resized_bytes = _resize_hero_bicubic(
                payloads[0], target_size=target_size, theme_manifest=theme_manifest
            )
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
# 3. Deterministic Playwright Compositor, DOM QA, Photometry & CJK Tofu Check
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


def _effective_annotation_for_concept(concept: ThumbnailConceptSpec) -> AnnotationOverlaySpec:
    """Resolve layout-appropriate default ``rough.js`` annotation when left at ``kind='none'``."""
    if concept.annotation.kind != "none":
        return concept.annotation
    if concept.layout_archetype == "magnified_anomaly":
        return concept.annotation.model_copy(
            update={
                "kind": "focal_circle_arrow",
                "target_cx_pct": concept.annotation.target_cx_pct or 64.0,
                "target_cy_pct": concept.annotation.target_cy_pct or 54.0,
                "target_rx_pct": concept.annotation.target_rx_pct or 16.0,
                "target_ry_pct": concept.annotation.target_ry_pct or 20.0,
            }
        )
    if concept.layout_archetype == "split_reality":
        return concept.annotation.model_copy(update={"kind": "split_divider"})
    if concept.layout_archetype == "big_number_poster":
        return concept.annotation.model_copy(update={"kind": "underline_accent"})
    return concept.annotation


def inspect_thumbnail_dom_and_glyphs(
    page: Any,
    *,
    layout_archetype: LayoutArchetype = "big_number_poster",
    theme_id: ThemeId = DEFAULT_THEME_ID,
    check_glyph_tofu: bool = False,
) -> dict[str, Any]:
    """Audit rendered V6 thumbnail DOM for typography, zero-word rules, rough.js, and CJK tofu."""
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
                    borderRadiusPx: parseFloat(cs.borderTopLeftRadius) || 0,
                    left: r.left,
                    top: r.top,
                    right: r.right,
                    bottom: r.bottom,
                    width: r.width,
                    height: r.height,
                });
            }
            const heroImg = document.querySelector('.thumb-hero-full, .thumb-hero-rgba-img');
            const roughSvg = document.getElementById('thumb-rough-svg');
            const roughPaths = roughSvg ? Array.from(roughSvg.querySelectorAll('path')) : [];
            const blackStrokePaths = roughPaths.filter((p) => {
                const st = (p.getAttribute('stroke') || window.getComputedStyle(p).stroke || '').trim().toLowerCase();
                return st === '#000' || st === '#000000' || st === 'black' || st === 'rgb(0, 0, 0)';
            }).length;
            return {
                viewportW: window.innerWidth,
                viewportH: window.innerHeight,
                textElements: textNodes,
                heroLoaded: heroImg ? (heroImg.complete && heroImg.naturalWidth > 0) : true,
                roughPathCount: roughPaths.length,
                blackStrokePaths: blackStrokePaths,
                thumbMeta: window.__ctlThumbMeta || {},
            };
        }"""
    )

    issues: list[str] = []
    text_elements: list[dict[str, Any]] = list(dom_metrics.get("textElements") or [])
    rough_path_count = int(dom_metrics.get("roughPathCount", 0))
    black_stroke_paths = int(dom_metrics.get("blackStrokePaths", 0))

    if not dom_metrics.get("heroLoaded", True):
        issues.append("hero_image_failed_to_load")

    if theme_id == "warm_chalkboard" and black_stroke_paths > 0:
        issues.append(
            f"banned_black_outline_stroke_on_chalk ({black_stroke_paths} rough.js path(s))"
        )

    if len(text_elements) == 0:
        if layout_archetype != "full_bleed_paradox":
            issues.append("missing_headline_text")
    elif len(text_elements) > THUMB_MAX_TEXT_ELEMENTS:
        issues.append(
            f"too_many_text_elements ({len(text_elements)} > max {THUMB_MAX_TEXT_ELEMENTS})"
        )

    safe_x0, safe_y0, safe_x1, safe_y1 = ARCHETYPE_SAFE_BOXES[layout_archetype]
    tol = 2.0
    all_texts: list[str] = []

    for item in text_elements:
        role = str(item.get("role", "text"))
        txt = str(item.get("text", ""))
        all_texts.append(txt)
        ff = str(item.get("fontFamily", "")).lower()
        fs_style = str(item.get("fontStyle", "normal")).lower()
        fsize = float(item.get("fontSizePx", 0.0))
        bradius = float(item.get("borderRadiusPx", 0.0))

        if "cmu" in ff or "computer modern" in ff:
            issues.append(f"banned_cmu_serif_font on {role}: {item.get('fontFamily')}")
        if fs_style != "normal":
            issues.append(f"banned_italic_font_style on {role}: {fs_style}")
        if fsize < THUMB_MIN_ANY_TEXT_FONT_PX:
            issues.append(
                f"banned_sub_48px_text on {role}: {fsize:.1f}px < {THUMB_MIN_ANY_TEXT_FONT_PX}px"
            )
        if bradius >= 999.0:
            issues.append(f"banned_pill_badge on {role}: border-radius={bradius:.1f}px")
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
    if layout_archetype == "split_reality":
        max_w = THUMB_SPLIT_REALITY_MAX_WORDS
    elif layout_archetype == "magnified_anomaly":
        max_w = THUMB_MAGNIFIED_MAX_WORDS
    elif layout_archetype == "full_bleed_paradox":
        max_w = THUMB_FULL_BLEED_MAX_WORDS
    else:
        max_w = THUMB_MAX_DISPLAY_WORDS
    if total_words > max_w:
        issues.append(f"too_many_display_words ({total_words} > {max_w} for {layout_archetype})")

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
        "rough_path_count": rough_path_count,
        "black_stroke_paths": black_stroke_paths,
        "glyph_tofu": tofu_report,
    }


def run_playwright_glyph_tofu_check(
    page: Any,
    text: str,
    *,
    font_family_override: str | None = None,
) -> dict[str, Any]:
    """Verify rendered glyphs on an HTML5 canvas against ``.notdef`` tofu boxes."""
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
    expected_size: tuple[int, int] | None = None,
    max_bytes: int = THUMB_MAX_FILE_BYTES,
) -> tuple[Path, Literal["PNG", "JPEG"], int, tuple[int, int]]:
    """Preserve target 1080p/4K dimensions (>= 1280x720 floor) & enforce ``<= max_bytes`` ceiling.

    Never downscales 1920x1080 FHD or 3840x2160 4K UHD back to 1280x720!
    Raises ``ThumbnailValidationError`` if dimensions fall below the 1280x720 Test & Compare floor.
    """
    path = Path(png_path)
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        if expected_size is not None and rgb.size != expected_size:
            rgb = rgb.resize(expected_size, Image.Resampling.BICUBIC)
        w, h = rgb.size
        if w < THUMB_MIN_TEST_COMPARE_WIDTH_PX or h < THUMB_MIN_TEST_COMPARE_HEIGHT_PX:
            raise ThumbnailValidationError(
                f"Thumbnail dimensions {w}x{h} fall below YouTube Test & Compare minimum "
                f"{THUMB_MIN_TEST_COMPARE_WIDTH_PX}x{THUMB_MIN_TEST_COMPARE_HEIGHT_PX}."
            )

        png_buf = io.BytesIO()
        rgb.save(png_buf, format="PNG", optimize=True)
        png_bytes = png_buf.getvalue()

        if len(png_bytes) <= max_bytes:
            _save_bytes_atomic(path, png_bytes)
            return path, "PNG", len(png_bytes), (w, h)

        # Fallback to quality-95 JPEG only when optimized PNG exceeds max_bytes ceiling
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
        return jpg_path, "JPEG", len(jpg_bytes), (w, h)


def render_single_thumbnail(
    concept: ThumbnailConceptSpec,
    *,
    hero_path: Path,
    hero_is_transparent_rgba: bool,
    out_png: Path,
    renderer: render_assets.PlaywrightCardRenderer,
    theme_manifest: schemas.ThemeManifest | None = None,
    tokens: Mapping[str, Any] | None = None,
    dpr: float = THUMB_DEFAULT_DPR,
    max_bytes: int = THUMB_MAX_FILE_BYTES,
    headline_primary: str | None = None,
    headline_secondary: str | None = None,
    override_headlines: bool = False,
    locale: str = "en",
    check_glyph_tofu: bool = False,
) -> dict[str, Any]:
    """Render one V6 thumbnail at ``(round(1280*dpr), round(720*dpr))`` via offline Playwright."""
    theme = theme_manifest or schemas.load_theme_manifest(DEFAULT_THEME_ID)
    resolved_tokens = (
        dict(tokens)
        if tokens is not None
        else ctl_tokens.compile_tokens_dict(theme.model_dump(mode="python"))
    )

    if override_headlines:
        eff_primary = headline_primary
        eff_secondary = headline_secondary
    else:
        eff_primary = headline_primary if headline_primary is not None else concept.headline_primary
        eff_secondary = (
            headline_secondary if headline_secondary is not None else concept.headline_secondary
        )

    primary_px, secondary_px, primary_min_px = _choose_headline_font_sizes(
        eff_primary,
        eff_secondary,
        layout_archetype=concept.layout_archetype,
    )

    accent_hex = _resolve_theme_role_hex(concept.accent_role, theme, resolved_tokens)
    secondary_accent_hex = _resolve_theme_role_hex(
        concept.secondary_accent_role, theme, resolved_tokens
    )
    eff_ann = _effective_annotation_for_concept(concept)
    ann_accent_hex = _resolve_theme_role_hex(eff_ann.accent_role, theme, resolved_tokens)
    ann_arrow_hex = _resolve_theme_role_hex(eff_ann.arrow_accent_role, theme, resolved_tokens)

    thumb_js_spec = {
        "concept_id": concept.concept_id,
        "theme_id": theme.theme_id,
        "polarity": theme.polarity,
        "layout_archetype": concept.layout_archetype,
        "accent_hex": accent_hex,
        "secondary_accent_hex": secondary_accent_hex,
        "pass_hex": theme.accents.positive,
        "keyline_hex": theme.thumbnail.keyline_hex or theme.surfaces.text_primary,
        "annotation": {
            "kind": eff_ann.kind,
            "target_cx_pct": eff_ann.target_cx_pct,
            "target_cy_pct": eff_ann.target_cy_pct,
            "target_rx_pct": eff_ann.target_rx_pct,
            "target_ry_pct": eff_ann.target_ry_pct,
            "arrow_from_pct": list(eff_ann.arrow_from_pct) if eff_ann.arrow_from_pct else None,
            "accent_hex": ann_accent_hex,
            "arrow_accent_hex": ann_arrow_hex,
            "rough_seed": eff_ann.rough_seed,
            "outline_black_stroke": False,
        },
    }

    tpl_name = ARCHETYPE_TEMPLATE_MAP[concept.layout_archetype]
    env = _build_thumbnail_jinja_env()
    tpl = env.get_template(tpl_name)
    hero_resolved = Path(hero_path).resolve()
    hero_url = f"https://ctl.local/hero/{hero_resolved.name}"

    html = tpl.render(
        concept_id=concept.concept_id,
        locale=locale,
        theme_id=theme.theme_id,
        polarity=theme.polarity,
        layout_archetype=concept.layout_archetype,
        text_pocket=concept.text_pocket,
        headline_primary=eff_primary,
        headline_secondary=eff_secondary,
        accent_hex=accent_hex,
        secondary_accent_hex=secondary_accent_hex,
        warning_fill_hex=theme.accents.warning_fill,
        keyline_hex=theme.thumbnail.keyline_hex or theme.surfaces.text_primary,
        primary_font_px=primary_px,
        secondary_font_px=secondary_px,
        primary_min_font_px=primary_min_px,
        hero_image_url=hero_url,
        hero_is_transparent_rgba=hero_is_transparent_rgba,
        thumb_js_spec_json=json.dumps(thumb_js_spec, ensure_ascii=False),
    )

    dom_holder: dict[str, Any] = {}
    blocked_urls: list[str] = []
    js_errors: list[str] = []

    def _inspect(page: Any) -> None:
        dom_holder.update(
            inspect_thumbnail_dom_and_glyphs(
                page,
                layout_archetype=concept.layout_archetype,
                theme_id=theme.theme_id,
                check_glyph_tofu=check_glyph_tofu,
            )
        )

    renderer.render_static_viewport(
        html,
        width_px=THUMB_LOGICAL_WIDTH_PX,
        height_px=THUMB_LOGICAL_HEIGHT_PX,
        dpr=float(dpr),
        out_png=out_png,
        extra_roots={"hero": hero_resolved.parent},
        tokens=resolved_tokens,
        inspect_fn=_inspect,
        blocked_urls_out=blocked_urls,
    )

    expected_size = (
        round(THUMB_LOGICAL_WIDTH_PX * float(dpr)),
        round(THUMB_LOGICAL_HEIGHT_PX * float(dpr)),
    )
    final_path, fmt, size_bytes, (final_w, final_h) = enforce_youtube_size_cap(
        out_png,
        expected_size=expected_size,
        max_bytes=max_bytes,
    )
    if blocked_urls:
        dom_holder.setdefault("issues", []).append(
            f"external_network_requests_attempted: {blocked_urls}"
        )
        dom_holder["passed"] = False

    photometry = audit_thumbnail_feed_photometry(
        final_path,
        theme_id=theme.theme_id,
        dpr=float(dpr),
    )

    return {
        "output_path": final_path,
        "output_format": fmt,
        "width_px": final_w,
        "height_px": final_h,
        "dpr": float(dpr),
        "file_size_bytes": size_bytes,
        "output_sha256": schemas.file_sha256(final_path),
        "dom_qa": dom_holder,
        "photometry": photometry,
        "blocked_urls": blocked_urls,
        "js_errors": js_errors,
    }


def render_youtube_feed_mockup(
    candidates_meta: Sequence[Mapping[str, Any]],
    *,
    out_png: Path,
    thumbs_dir: Path,
    lesson_title: str,
    duration_label: str,
    renderer: render_assets.PlaywrightCardRenderer,
    theme_manifest: schemas.ThemeManifest | None = None,
    tokens: Mapping[str, Any] | None = None,
    dpr: float = THUMB_DEFAULT_DPR,
    style_contact_sheet_path: Path | None = None,
) -> dict[str, Any]:
    """Render Dual-Mode (#0F0F0F Dark + #FFFFFF Light) YouTube Home, Mobile & TV feed sheet PNG."""
    theme = theme_manifest or schemas.load_theme_manifest(DEFAULT_THEME_ID)
    resolved_tokens = (
        dict(tokens)
        if tokens is not None
        else ctl_tokens.compile_tokens_dict(theme.model_dump(mode="python"))
    )

    has_bible = style_contact_sheet_path is not None and style_contact_sheet_path.is_file()
    sheet_w = 1640
    sheet_h = 1240 if has_bible else 920

    extra_roots: dict[str, Path] = {"thumbnails": thumbs_dir.resolve()}
    style_url: str | None = None
    if has_bible and style_contact_sheet_path is not None:
        sheet_resolved = style_contact_sheet_path.resolve()
        extra_roots["book"] = sheet_resolved.parent
        style_url = f"https://ctl.local/book/{sheet_resolved.name}"

    target_w = round(THUMB_LOGICAL_WIDTH_PX * float(dpr))
    target_h = round(THUMB_LOGICAL_HEIGHT_PX * float(dpr))
    output_spec_label = (
        f"{target_w}x{target_h} 4K UHD" if dpr >= 2.5 else f"{target_w}x{target_h} FHD"
    )
    tv_spec_tag = "4K TV Master" if dpr >= 2.5 else "1080p TV Ready"

    tpl_candidates: list[dict[str, Any]] = []
    for item in candidates_meta:
        thumb_path = Path(item["output_path"]).resolve()
        try:
            rel_thumb = thumb_path.relative_to(thumbs_dir.resolve()).as_posix()
            thumb_url = f"https://ctl.local/thumbnails/{rel_thumb}"
        except ValueError:
            mount_key = f"thumb_{item['concept_id']}"
            extra_roots[mount_key] = thumb_path.parent
            thumb_url = f"https://ctl.local/{mount_key}/{thumb_path.name}"

        photo = item.get("photometry") or {}
        chips: list[str] = []
        if "mean_contrast_vs_0f0f0f" in photo:
            chips.append(f"#0F Pop {photo['mean_contrast_vs_0f0f0f']:.1f}:1")
        if theme.polarity == "dark_matte" and "bright_mass_fraction" in photo:
            chips.append(f"Bright {photo['bright_mass_fraction'] * 100:.0f}%")
        if theme.polarity == "light_paper" and "edge_contrast_vs_ffffff" in photo:
            chips.append(f"#FF Edge {photo['edge_contrast_vs_ffffff']:.1f}:1")

        tpl_candidates.append(
            {
                "concept_id": item["concept_id"],
                "paired_title": item["paired_title"],
                "layout_archetype": item.get("layout_archetype", "big_number_poster"),
                "hook_archetype": item.get("hook_archetype", "paradox_metric"),
                "cited_beat_id": item["cited_beat_id"],
                "headline_primary": item.get("headline_primary"),
                "headline_secondary": item.get("headline_secondary"),
                "thumb_url": thumb_url,
                "photometry_chips": chips,
                "tv_spec_tag": tv_spec_tag,
            }
        )

    env = _build_thumbnail_jinja_env()
    tpl = env.get_template("youtube_feed_sheet.html")
    html = tpl.render(
        sheet_width_px=sheet_w,
        sheet_height_px=sheet_h,
        theme_id=theme.theme_id,
        polarity=theme.polarity,
        theme_display_name=theme.display_name,
        theme_palette_summary=theme.qa_rubric.palette_description,
        output_spec_label=output_spec_label,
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
                    const collect = (sel, attr) => {
                        const out = {};
                        for (const el of document.querySelectorAll(sel)) {
                            const r = el.getBoundingClientRect();
                            out[el.getAttribute(attr)] = {
                                w: Math.round(r.width),
                                h: Math.round(r.height),
                            };
                        }
                        return out;
                    };
                    return {
                        desktop: collect('[data-desktop-frame]', 'data-desktop-frame'),
                        mobile: collect('[data-mobile-frame]', 'data-mobile-frame'),
                        light_desktop: collect('[data-light-desktop-frame]', 'data-light-desktop-frame'),
                        light_mobile: collect('[data-light-mobile-frame]', 'data-light-mobile-frame'),
                    };
                }"""
            )
        )

    renderer.render_static_viewport(
        html,
        width_px=sheet_w,
        height_px=sheet_h,
        dpr=1.0,
        out_png=out_png,
        extra_roots=extra_roots,
        tokens=resolved_tokens,
        inspect_fn=_inspect_sheet,
    )
    return {
        "feed_mockup_path": out_png,
        "width_px": sheet_w,
        "height_px": sheet_h,
        "frame_metrics": frame_metrics,
    }


# ---------------------------------------------------------------------------
# 4. Dual VLM Packaging Gate (`gemini-decision-2` + `gemini-helium`)
# ---------------------------------------------------------------------------


def build_packaging_decision_questions(
    candidates: Sequence[ThumbnailConceptSpec],
    *,
    theme_manifest: schemas.ThemeManifest | None = None,
    has_video_uri: bool = False,
) -> dict[str, dict[str, Any]]:
    """Construct the 9 atomic ``gemini-decision-2`` checks (+ optional 10th 0-8s check) per candidate."""
    theme = theme_manifest or schemas.load_theme_manifest(DEFAULT_THEME_ID)
    questions: dict[str, dict[str, Any]] = {}

    for cand in candidates:
        cid = cand.concept_id
        is_zero_word = cand.headline_primary is None
        copy_str = (
            "[0-word full-bleed visual paradox]"
            if is_zero_word
            else (
                f"{cand.headline_primary}"
                + (f" / {cand.headline_secondary}" if cand.headline_secondary else "")
            )
        )
        questions[f"{cid}_mobile_168px_legible"] = {
            "type": "noul",
            "instructions": (
                f"For Variant {cid} ({cand.layout_archetype}, {copy_str!r}) in the 168x94 mobile "
                "squint strip, is the focal visual riddle unmistakable and (if text is present) "
                "is every word/number sharply legible without squinting?"
            ),
            "criteria": {
                "true_description": (
                    "Instant visual clarity at 168x94px; crisp upright bold text (or pure 0-word "
                    "visual paradox) with zero ambiguity."
                ),
                "false_description": "Too small, low contrast, muddy, or crowded at 168x94px.",
            },
        }
        questions[f"{cid}_visual_bible_cohesive"] = {
            "type": "noul",
            "instructions": (
                f"Does Variant {cid} faithfully match the active {theme.display_name} theme "
                f"({theme.qa_rubric.palette_description}) and Book Visual Bible craft?"
            ),
            "criteria": {
                "true_description": theme.qa_rubric.palette_true_desc,
                "false_description": theme.qa_rubric.palette_false_desc,
            },
        }
        questions[f"{cid}_concept_metaphor_clear"] = {
            "type": "noul",
            "instructions": (
                f"Does Variant {cid}'s artwork show a concrete, domain-legible visual metaphor "
                "tied directly to the lesson (NOT generic sci-fi shards or off-topic clipart)?"
            ),
            "criteria": {
                "true_description": "Domain-legible visual metaphor tied cleanly to the lesson.",
                "false_description": "Generic sci-fi crystal, clutter, or unrelated art.",
            },
        }
        questions[f"{cid}_title_thumb_non_redundant"] = {
            "type": "noul",
            "instructions": (
                f"Does Variant {cid}'s thumbnail ({copy_str!r}) complement its paired title "
                f"({cand.paired_title!r}) by adding visual/numeric curiosity instead of merely "
                "repeating the title verbatim?"
            ),
            "criteria": {
                "true_description": "Complementary visual/metric hook adding fresh tension to title.",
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
                    "agreement metric misrepresented as worse than random chance)."
                ),
            },
        }
        questions[f"{cid}_duration_badge_unobstructed"] = {
            "type": "noul",
            "instructions": (
                f"Is Variant {cid}'s bottom-right YouTube duration badge completely clear of "
                "thumbnail text and essential focal visual details?"
            ),
            "criteria": {
                "true_description": "Duration badge sits over quiet substrate with zero overlap.",
                "false_description": "Duration badge covers text or essential focal details.",
            },
        }
        questions[f"{cid}_no_clickbait_tropes"] = {
            "type": "noul",
            "instructions": (
                f"Is Variant {cid} completely free of cheap clickbait tropes? NOTE: authentic "
                "hand-drawn powdery chalk loops/arrows and architect red-pencil circles are "
                "APPROVED high-craft editorial direction; FAIL for cartoon black outlines around "
                "chalk, shocked open-mouth reaction faces, smiling-vs-angry split clichés, "
                "glowing 3D prank arrows, or hype badges."
            ),
            "criteria": {
                "true_description": "High-craft editorial direction; zero clickbait slop.",
                "false_description": (
                    "Cartoon black outlines on chalk, shocked reaction faces, smiling-vs-angry "
                    "split tropes, glowing 3D arrows, or hype clutter."
                ),
            },
        }
        questions[f"{cid}_cold_viewer_curiosity_pull"] = {
            "type": "noul",
            "instructions": (
                f"For Variant {cid} ({copy_str!r} + {cand.paired_title!r}), would a curious "
                "developer or smart generalist scrolling YouTube Home who has NEVER read this "
                "textbook understand the tension in <300ms and feel an urgent curiosity pull "
                "to click — with zero insider jargon barrier?"
            ),
            "criteria": {
                "true_description": "Immediate <300ms cold-viewer curiosity pull with zero jargon.",
                "false_description": "Dry textbook slide, insider jargon, or flat curiosity gap.",
            },
        }
        questions[f"{cid}_educational_trust_prestige"] = {
            "type": "noul",
            "instructions": (
                f"Does Variant {cid}'s thumbnail + paired title ({cand.paired_title!r}) project "
                "3Blue1Brown / Veritasium / Vox / Quanta / Stripe Press intellectual authority "
                "and Watch-Time-Share trustworthiness — avoiding both cheap clickbait slop AND "
                "dull corporate slide decks?"
            ),
            "criteria": {
                "true_description": "High-prestige intellectual authority worthy of Watch-Time Share.",
                "false_description": (
                    "Cheap clickbait hype/reaction-face slop OR sterile corporate slide deck."
                ),
            },
        }
        if has_video_uri:
            questions[f"{cid}_inline_preview_0_8s_continuity"] = {
                "type": "noul",
                "instructions": (
                    f"When YouTube muted Playback in Feeds autoplays seconds 0:00-0:08 inside the "
                    f"tile for Variant {cid}, does the video open immediately (zero black fade-in, "
                    "zero channel logo bumper) on a crisp visual confirming the thumbnail's conflict?"
                ),
                "criteria": {
                    "true_description": "Immediate, readable opening visual confirming thumbnail hook.",
                    "false_description": "Black fade-in, logo bumper, or mismatched dead intro.",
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
    *,
    has_video_uri: bool = False,
) -> dict[str, dict[str, Any]]:
    """Read either ``<cid>_<check>`` or unprefixed ``<check>`` answers cleanly."""
    checks = list(DECISION_TRIAGE_CHECKS)
    if has_video_uri:
        checks.append("inline_preview_0_8s_continuity")
    out: dict[str, dict[str, Any]] = {}
    for check in checks:
        prefixed = f"{concept_id}_{check}"
        if prefixed in raw_answers:
            out[check] = dict(raw_answers[prefixed])
        elif check in raw_answers:
            out[check] = dict(raw_answers[check])
    return out


def _decision_noul_value(entry: Mapping[str, Any] | None) -> float | None:
    if not isinstance(entry, Mapping):
        return None
    if "noul" in entry and entry["noul"] is not None:
        return float(entry["noul"])
    if "score" in entry and entry["score"] is not None:
        return float(entry["score"])
    return None


def evaluate_helium_candidate_verdict(
    audit: HeliumCandidatePackagingAudit,
    *,
    video_uri_checked: bool = False,
    decision_scores: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[bool, list[str]]:
    """Apply locked V6 Dual VLM Gate grading rules to one Helium candidate audit.

    Hard-fails if:
      - ``factual_math_check == "FAIL"`` (ALWAYS hard block)
      - ``cold_viewer_curiosity_score < 0.70`` (blocks dry textbook slides)
      - ``educational_trust_prestige_score < 0.65`` (blocks clickbait trust traps)
      - Stage 1 ``decision_scores`` fails curiosity (<0.70) or prestige (<0.65) when Helium
        did not clearly score above floor
      - ``video_uri_checked`` and any 0-8s inline preview or 0-30s promise check fails
      - any binary flag fails, or ``visual_cohesion_score`` falls below calibrated floor
    """
    reasons: list[str] = []
    if audit.factual_math_check == "FAIL":
        detail = f": {audit.factual_math_rationale}" if audit.factual_math_rationale else ""
        reasons.append(f"factual_math_check=FAIL{detail}")

    curiosity = float(audit.cold_viewer_curiosity_score)
    prestige = float(audit.educational_trust_prestige_score)
    if curiosity < THUMB_CURIOSITY_PULL_MIN:
        reasons.append(
            f"cold_viewer_curiosity_low ({curiosity:.2f} < {THUMB_CURIOSITY_PULL_MIN:.2f})"
        )
    if prestige < THUMB_TRUST_PRESTIGE_MIN:
        reasons.append(
            f"educational_trust_prestige_low ({prestige:.2f} < {THUMB_TRUST_PRESTIGE_MIN:.2f})"
        )

    if decision_scores:
        d_cur = _decision_noul_value(decision_scores.get("cold_viewer_curiosity_pull"))
        d_pre = _decision_noul_value(decision_scores.get("educational_trust_prestige"))
        if d_cur is not None and d_cur < THUMB_CURIOSITY_PULL_MIN and curiosity < 0.75:
            reasons.append(
                f"decision_curiosity_pull_low ({d_cur:.2f} < {THUMB_CURIOSITY_PULL_MIN:.2f})"
            )
        if d_pre is not None and d_pre < THUMB_TRUST_PRESTIGE_MIN and prestige < 0.70:
            reasons.append(
                f"decision_trust_prestige_low ({d_pre:.2f} < {THUMB_TRUST_PRESTIGE_MIN:.2f})"
            )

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
        binary_flags["inline_preview_0_8s_aligned"] = audit.inline_preview_0_8s_aligned
        binary_flags["no_black_fade_or_logo_bumper"] = audit.no_black_fade_or_logo_bumper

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
    """Return True if candidate failed ONLY copy/title/prestige/math-text and has a valid copy fix."""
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
    return (
        audit.failure_category in ("typography_or_copy_only", "factual_math")
        or not audit.title_thumb_non_redundant
        or not audit.mobile_168px_legible
        or float(audit.cold_viewer_curiosity_score) < THUMB_CURIOSITY_PULL_MIN
        or float(audit.educational_trust_prestige_score) < THUMB_TRUST_PRESTIGE_MIN
    )


def run_packaging_vlm_qa(
    plan: ThumbnailPlan,
    *,
    theme_manifest: schemas.ThemeManifest,
    ground_truth_by_id: Mapping[str, GroundTruthClaim],
    overlap_by_id: Mapping[str, tuple[float, bool, list[str]]],
    feed_mockup_path: Path,
    style_contact_sheet_path: Path | None,
    client: Any,
    usage_ledger: gemini_qa.UsageLedger | None = None,
    video_uri: str | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> tuple[dict[str, dict[str, Any]], HeliumPackagingBatchAudit]:
    """Execute Stage 1 (``gemini-decision-2``) + Stage 2 (``gemini-helium``) Dual VLM Gate."""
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
                "layout_archetype": cand.layout_archetype,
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

    # --- Stage 1: gemini-decision-2 (9 atomic checks + optional 10th 0-8s check) ---
    shared_input: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                f"YouTube Dual-Mode Feed Simulator ({theme_manifest.display_name} — "
                "#0F0F0F Dark 380x214 + 168x94 AND #FFFFFF Light 320x180 + 168x94):\n"
            ),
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

    decision_questions = build_packaging_decision_questions(
        plan.candidates,
        theme_manifest=theme_manifest,
        has_video_uri=bool(video_uri),
    )
    raw_decision_answers, decision_tel = gemini_qa.run_decision_triage(
        client,
        shared_input,
        decision_questions,
        sleep_fn=sleep_fn,
    )
    if usage_ledger is not None:
        usage_ledger.record(decision_tel)

    decision_by_id = {
        cand.concept_id: _extract_candidate_decision_scores(
            raw_decision_answers,
            cand.concept_id,
            has_video_uri=bool(video_uri),
        )
        for cand in plan.candidates
    }

    # --- Stage 2: gemini-helium (thinking_level="low") Dual Curiosity x Prestige + Math Audit ---
    video_instruction = (
        "Also verify BOTH first_30s_promise_aligned (0s..35s) AND t=0:00-0:08 muted inline "
        "feed-preview continuity (inline_preview_0_8s_aligned + no_black_fade_or_logo_bumper) "
        "against the attached 0s..35s opening video slice: the video MUST open immediately on a "
        "readable visual hook with zero pure-black fade-in and zero channel logo bumper."
        if video_uri
        else (
            "Set first_30s_promise_aligned=true, inline_preview_0_8s_aligned=true, and "
            "no_black_fade_or_logo_bumper=true (no video slice provided)."
        )
    )
    helium_prompt = (
        "You are a strict technical educator and YouTube Watch-Time-Share packaging editor "
        f"auditing V6 {theme_manifest.display_name} Dynamic Thumbnail candidates against "
        "beat-cited mathematical ground truth and the Book Visual Bible.\n"
        f"ACTIVE THEME RUBRIC ({theme_manifest.theme_id}): {theme_manifest.qa_rubric.palette_description}\n"
        "CRITICAL DUAL-AXIS & MATH CONSISTENCY RULES:\n"
        "1. MATH CONSISTENCY (HARD BLOCK): Compare EVERY number, sign, and verbal claim in each "
        "candidate's paired_title, headline_primary, and headline_secondary against its "
        "ground_truth_claim JSON (spoken_text, caption_text, display_latex, experiment_metrics). "
        "If any number or sign contradicts the cited beat, you MUST set factual_math_check='FAIL'!\n"
        "2. DUAL WATCH-TIME-SHARE GATE: Score BOTH cold_viewer_curiosity_score (0.0..1.0, floor "
        f">= {THUMB_CURIOSITY_PULL_MIN:.2f} — instant <300ms outsider pull, zero jargon) AND "
        f"educational_trust_prestige_score (0.0..1.0, floor >= {THUMB_TRUST_PRESTIGE_MIN:.2f} — "
        "3B1B / Veritasium / Quanta / Stripe Press authority, penalizing cheap clickbait hype "
        "phrases like 'Lying to You' or reaction-face clichés!).\n"
        "3. Visual cohesion rubric (1.0..5.0): >= 3.4 with all binary flags true passes; "
        "authentic powdery chalk loops/arrows or architect red-pencil callouts are APPROVED craft.\n"
        "4. If a candidate fails ONLY on text copy, title redundancy, clickbait title phrasing, "
        "or math text while its artwork passes visual cohesion, set "
        "failure_category='typography_or_copy_only' (or 'factual_math') and populate concise "
        "zero-jargon suggested_headline_primary (<= 22 chars), suggested_headline_secondary "
        "(<= 24 chars, total <= 3 display words), and/or high-prestige suggested_paired_title "
        "(28..60 chars).\n"
        f"5. {video_instruction}\n"
        f"\nCandidate ground_truth_claim JSON:\n{claims_json}\n"
        f"\nStage 1 gemini-decision-2 triage summary:\n"
        f"{json.dumps(decision_by_id, ensure_ascii=False)}"
    )

    helium_contents: list[Any] = [
        helium_prompt,
        "YouTube Dual-Mode Feed Contact Sheet (#0F0F0F Dark + #FFFFFF Light):",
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
        helium_contents.append(
            "Opening 0s..35s Lecture Video Slice (0-8s Inline Preview & 30s Hook):"
        )
        helium_contents.append(_make_video_uri_part(video_uri))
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
        f"- **Active V6 Theme:** `{report.theme_id}` (`dpr={report.dpr:g}`)",
        f"- **Studio Upload Order:** {' -> '.join(ordered_ids)}",
    ]
    if report.feed_mockup_path:
        table_lines.append(f"- **Dual-Mode Feed Contact Sheet:** `{report.feed_mockup_path}`")
    table_lines.extend(
        [
            "",
            "| Variant | Layout | Paired Title | On-Thumb Copy | Beat | Math QA | File |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for c in ordered:
        copy_txt = (
            "[0-word visual paradox]"
            if not c.headline_primary
            else (
                c.headline_primary + (f" / {c.headline_secondary}" if c.headline_secondary else "")
            )
        )
        file_cell = f"`{c.output_path}`" if c.output_path else "N/A"
        table_lines.append(
            f"| **{c.concept_id}** | `{c.layout_archetype}` | {c.paired_title} | "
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

    marker_re = re.compile(
        re.escape(PUBLISH_PACK_THUMBS_START) + r".*?" + re.escape(PUBLISH_PACK_THUMBS_END),
        re.DOTALL,
    )
    if marker_re.search(original):
        updated = marker_re.sub(dynamic_block, original, count=1)
        _save_text_atomic(publish_pack_path, updated)
        return True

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
# 6. Auto-Drafting a Valid Orthogonal V6 Plan When `--plan` Is Omitted
# ---------------------------------------------------------------------------


def _slugify_short(text: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")
    if len(slug) < 2:
        return fallback
    return slug[:48]


def draft_default_thumbnail_plan(
    storyboard: schemas.DirectorStoryboard,
    *,
    theme_id: ThemeId = DEFAULT_THEME_ID,
    duration_label: str | None = None,
) -> ThumbnailPlan:
    """Deterministically draft a valid orthogonal 3-layout V6 ``ThumbnailPlan``."""
    all_beats: list[tuple[schemas.StoryboardScene, schemas.StoryboardBeat]] = [
        (scene, beat) for scene in storyboard.scenes for beat in scene.beats
    ]
    if not all_beats:
        raise ThumbnailValidationError("director_storyboard.json contains zero beats.")

    b_paradox = all_beats[min(len(all_beats) // 2, len(all_beats) - 1)]
    b_riddle = all_beats[0]
    b_anomaly = all_beats[-1]

    core_title = re.sub(r"\s+", " ", storyboard.title).strip() or "System Calibration"

    def _fit_title(prefix: str, suffix: str = "") -> str:
        raw = f"{prefix} {core_title}{suffix}".strip()
        if len(raw) > 66:
            raw = raw[:63].rstrip(" ,;:-") + "..."
        if len(raw) < 28:
            raw = f"{raw}: The Hidden Failure Mode"[:66]
        return raw

    candidates = [
        ThumbnailConceptSpec(
            concept_id="A",
            slug=_slugify_short(f"stat_{storyboard.lesson_id}", "big_number_stat"),
            layout_archetype="big_number_poster",
            hook_archetype="paradox_metric",
            paired_title=_fit_title("The Hidden Trap Behind"),
            headline_primary="85%",
            headline_secondary="= COIN FLIP",
            text_pocket="left",
            accent_role="highlight",
            secondary_accent_role="alert",
            annotation=AnnotationOverlaySpec(kind="underline_accent", accent_role="alert"),
            cited_beat_id=b_paradox[1].beat_id,
            experiment_ref=b_paradox[1].visual_track.experiment_ref or b_paradox[0].experiment_ref,
            nb3_prompt=(
                f"Oversized hand-drawn balance scale tipping dramatically under skewed calibration "
                f"blocks representing the core statistical paradox of {core_title}, positioned on "
                "the right half and bleeding off the right and bottom frame edges."
            ),
        ),
        ThumbnailConceptSpec(
            concept_id="B",
            slug=_slugify_short(f"paradox_{storyboard.lesson_id}", "visual_paradox"),
            layout_archetype="full_bleed_paradox",
            hook_archetype="visual_riddle",
            paired_title=_fit_title("Why Smart Teams Disagree on"),
            headline_primary=None,
            headline_secondary=None,
            text_pocket="upper_left",
            accent_role="pass",
            secondary_accent_role="alert",
            annotation=AnnotationOverlaySpec(kind="none"),
            cited_beat_id=b_riddle[1].beat_id,
            experiment_ref=b_riddle[1].visual_track.experiment_ref or b_riddle[0].experiment_ref,
            nb3_prompt=(
                f"Full-bleed visual riddle of two oversized verdict cards colliding over the exact "
                f"same technical specimen from {core_title}, one boldly stamped with a green check "
                "and the other slashed with a coral cross, filling 80% of the canvas with zero text."
            ),
        ),
        ThumbnailConceptSpec(
            concept_id="C",
            slug=_slugify_short(f"anomaly_{storyboard.lesson_id}", "magnified_anomaly"),
            layout_archetype="magnified_anomaly",
            hook_archetype="mechanism_anomaly",
            paired_title=_fit_title("The Subtle Flaw Inside"),
            headline_primary="SAME FLAW.",
            headline_secondary=None,
            text_pocket="upper_left",
            accent_role="highlight",
            secondary_accent_role="alert",
            annotation=AnnotationOverlaySpec(
                kind="focal_circle_arrow",
                target_cx_pct=64.0,
                target_cy_pct=54.0,
                target_rx_pct=16.0,
                target_ry_pct=20.0,
                accent_role="alert",
                arrow_accent_role="highlight",
            ),
            cited_beat_id=b_anomaly[1].beat_id,
            experiment_ref=b_anomaly[1].visual_track.experiment_ref or b_anomaly[0].experiment_ref,
            nb3_prompt=(
                f"Extreme macro editorial close-up of a precision measurement instrument and "
                f"annotated scorecards for {core_title}, revealing one unmistakable glowing-free "
                "structural anomaly centered near the right-center focal area."
            ),
        ),
    ]
    return ThumbnailPlan(
        theme_id=theme_id,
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


def _auto_detect_local_video(
    workspace: Path, explicit_video_path: str | Path | None
) -> Path | None:
    if explicit_video_path is not None:
        vp = Path(explicit_video_path).expanduser().resolve()
        return vp if vp.is_file() else None
    for name in ("lecture_final.mp4", "lecture_draft.mp4"):
        cand = workspace / "05_output" / name
        if cand.is_file():
            return cand.resolve()
    return None


def generate_thumbnails(
    workspace: str | Path,
    *,
    plan_path: str | Path | None = None,
    plan: ThumbnailPlan | Mapping[str, Any] | None = None,
    theme_id: str | None = None,
    dpr: float = THUMB_DEFAULT_DPR,
    uhd: bool = False,
    legacy_2mb: bool = False,
    feed_sheet_path: str | Path | None = None,
    batch: bool = False,
    locales: Sequence[str] = (),
    video_uri: str | None = None,
    video_path: str | Path | None = None,
    skip_vlm_qa: bool = False,
    dry_run: bool = False,
    force: bool = False,
    client: Any | None = None,
    renderer: render_assets.PlaywrightCardRenderer | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> ThumbnailPackagingReport:
    """Compile V6 3-Theme 4-Layout Thumbnails, dual-mode feed sheet, Dual VLM QA & ``$0`` locales."""
    ws = Path(workspace).resolve()
    sb_path = ws / "02_pedagogy" / "director_storyboard.json"
    if not sb_path.is_file():
        raise FileNotFoundError(f"director_storyboard.json not found at {sb_path}")
    storyboard = schemas.DirectorStoryboard.model_validate_json(sb_path.read_text(encoding="utf-8"))

    eff_dpr = float(THUMB_UHD_DPR if uhd else dpr)
    if not math.isfinite(eff_dpr) or eff_dpr < 1.0:
        raise ThumbnailValidationError(f"dpr must be finite and >= 1.0 (got {eff_dpr!r}).")
    max_bytes = THUMB_LEGACY_2MB_BYTES if legacy_2mb else THUMB_MAX_FILE_BYTES

    thumbs_dir = ws / "05_output" / "thumbnails"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    resolved_plan_path = (
        Path(plan_path).resolve() if plan_path is not None else (thumbs_dir / "thumbnail_plan.json")
    )

    # Resolve Book Visual Bible + optional Spec 2 BookMemory + active V6 ThemeManifest
    visual_bible, book_dir = visual_bible_mod.resolve_book_visual_bible(ws)
    book_memory = genmedia_assets._load_book_memory_optional(book_dir, workspace_dir=ws)

    if plan is not None:
        active_plan = (
            plan if isinstance(plan, ThumbnailPlan) else ThumbnailPlan.model_validate(plan)
        )
    elif resolved_plan_path.is_file():
        active_plan = ThumbnailPlan.model_validate_json(
            resolved_plan_path.read_text(encoding="utf-8")
        )
    else:
        initial_theme = _resolve_thumbnail_theme(
            ws,
            explicit_theme=theme_id,
            visual_bible=visual_bible,
        )
        active_plan = draft_default_thumbnail_plan(storyboard, theme_id=initial_theme.theme_id)

    theme_manifest = _resolve_thumbnail_theme(
        ws,
        explicit_theme=theme_id,
        plan_theme=active_plan.theme_id,
        visual_bible=visual_bible,
    )
    tokens = ctl_tokens.compile_tokens_dict(theme_manifest.model_dump(mode="python"))

    duration_label = _resolve_duration_label(ws, storyboard, active_plan.duration_label)
    lesson_title = active_plan.lesson_title.strip() or storyboard.title
    active_plan = active_plan.model_copy(
        update={
            "theme_id": theme_manifest.theme_id,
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

    style_contact_sheet_path: Path | None = None
    if (
        visual_bible is not None
        and visual_bible.aesthetic_preset == theme_manifest.theme_id
        and book_dir is not None
    ):
        cand_sheet = book_dir / visual_bible.style_contact_sheet_path
        if cand_sheet.is_file():
            style_contact_sheet_path = cand_sheet.resolve()

    usage_ledger = gemini_qa.UsageLedger()
    advisories: list[str] = []

    # 2. Resolve / validate RGBA reuse or generate/cache theme-native 16:9 NB3 hero plates
    hero_info_by_id = prepare_hero_images(
        active_plan,
        workspace_dir=ws,
        thumbs_dir=thumbs_dir,
        theme_manifest=theme_manifest,
        visual_bible=visual_bible,
        book_dir=book_dir,
        book_memory=book_memory,
        tokens=tokens,
        dpr=eff_dpr,
        batch=batch,
        dry_run=dry_run,
        force=force,
        client=client,
        usage_ledger=usage_ledger,
        sleep_fn=sleep_fn,
    )

    # 3. Render base 1080p/4K PNGs + Dual-Mode YouTube feed sheet via offline Playwright
    owned_renderer: render_assets.PlaywrightCardRenderer | None = None
    active_renderer = renderer
    if active_renderer is None:
        owned_renderer = render_assets.PlaywrightCardRenderer()
        active_renderer = owned_renderer

    try:
        render_by_id: dict[str, dict[str, Any]] = {}
        overlap_by_id: dict[str, tuple[float, bool, list[str]]] = {}
        title_advisories_by_id: dict[str, list[str]] = {}
        retry_counts: dict[str, int] = {c.concept_id: 0 for c in active_plan.candidates}
        resolved_feed_png = (
            Path(feed_sheet_path).expanduser().resolve()
            if feed_sheet_path is not None
            else (thumbs_dir / "youtube_feed_mockup.png")
        )

        def _render_all_and_sheet(cur_plan: ThumbnailPlan) -> Path:
            render_by_id.clear()
            overlap_by_id.clear()
            title_advisories_by_id.clear()
            sheet_items: list[dict[str, Any]] = []
            for cand in cur_plan.candidates:
                hero = hero_info_by_id[cand.concept_id]
                ov = compute_title_thumb_overlap(
                    cand.paired_title,
                    cand.headline_primary,
                    cand.headline_secondary,
                )
                overlap_by_id[cand.concept_id] = ov
                title_advisories_by_id[cand.concept_id] = lint_paired_title(cand.paired_title)
                out_png = thumbs_dir / f"thumb_{cand.concept_id}_{cand.slug}.png"
                rendered = render_single_thumbnail(
                    cand,
                    hero_path=hero["path"],
                    hero_is_transparent_rgba=bool(hero["is_transparent_rgba"]),
                    out_png=out_png,
                    renderer=active_renderer,
                    theme_manifest=theme_manifest,
                    tokens=tokens,
                    dpr=eff_dpr,
                    max_bytes=max_bytes,
                    locale="en",
                    check_glyph_tofu=bool(
                        _CJK_CHAR_RE.search(
                            f"{cand.headline_primary or ''} {cand.headline_secondary or ''}"
                        )
                    ),
                )
                render_by_id[cand.concept_id] = rendered
                sheet_items.append(
                    {
                        "concept_id": cand.concept_id,
                        "paired_title": cand.paired_title,
                        "layout_archetype": cand.layout_archetype,
                        "hook_archetype": cand.hook_archetype,
                        "cited_beat_id": cand.cited_beat_id,
                        "headline_primary": cand.headline_primary,
                        "headline_secondary": cand.headline_secondary,
                        "output_path": rendered["output_path"],
                        "photometry": rendered["photometry"],
                    }
                )
            render_youtube_feed_mockup(
                sheet_items,
                out_png=resolved_feed_png,
                thumbs_dir=thumbs_dir,
                lesson_title=lesson_title,
                duration_label=duration_label,
                renderer=active_renderer,
                theme_manifest=theme_manifest,
                tokens=tokens,
                dpr=eff_dpr,
                style_contact_sheet_path=style_contact_sheet_path,
            )
            return resolved_feed_png

        feed_mockup_path = _render_all_and_sheet(active_plan)

        # 3b. Optional $0.00 local t=0:00-0:08 muted inline feed-preview continuity probe
        inline_preview_dsp: dict[str, Any] = {}
        local_video = _auto_detect_local_video(ws, video_path)
        if local_video is not None:
            slot_a_cand = next(
                (c for c in active_plan.candidates if c.concept_id == "A"),
                active_plan.candidates[0],
            )
            slot_a_out = render_by_id[slot_a_cand.concept_id]["output_path"]
            inline_preview_dsp = audit_inline_feed_preview_continuity(
                local_video,
                theme_id=theme_manifest.theme_id,
                thumbnail_path=slot_a_out,
                paired_title=slot_a_cand.paired_title,
            )
            if inline_preview_dsp.get("checked") and not inline_preview_dsp.get("passed", True):
                advisories.append(
                    "t=0:00-0:08 muted inline feed-preview continuity flagged: "
                    + "; ".join(str(i) for i in (inline_preview_dsp.get("issues") or []))
                )

        # 4. Dual VLM Packaging Gate (with bounded max-1 free Playwright copy/title retry)
        decision_by_id: dict[str, dict[str, Any]] = {}
        helium_by_id: dict[str, HeliumCandidatePackagingAudit] = {}
        recommended_order: list[str] = [c.concept_id for c in active_plan.candidates]
        effective_skip_vlm = bool(skip_vlm_qa or dry_run)

        if not effective_skip_vlm:
            qa_client = client if client is not None else gemini_qa.make_v1beta_client()
            decision_by_id, helium_batch = run_packaging_vlm_qa(
                active_plan,
                theme_manifest=theme_manifest,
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

            repaired_candidates: list[ThumbnailConceptSpec] = []
            did_retry = False
            for cand in active_plan.candidates:
                audit = helium_by_id.get(cand.concept_id)
                if audit is not None:
                    vlm_ok, _ = evaluate_helium_candidate_verdict(
                        audit,
                        video_uri_checked=bool(video_uri),
                        decision_scores=decision_by_id.get(cand.concept_id),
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
                    theme_manifest=theme_manifest,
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

        # 5. $0.00 Localized Compositing (`--locales es-419,ja-JP`) + 0-word pass-through + CJK Tofu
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
                base_rendered = render_by_id[cand.concept_id]
                loc_entry = cand.localized_copy.get(lang) or {}
                has_loc_primary = "primary" in loc_entry or "headline_primary" in loc_entry
                loc_primary = (
                    (loc_entry.get("primary") or loc_entry.get("headline_primary"))
                    if has_loc_primary
                    else cand.headline_primary
                )
                loc_secondary = (
                    loc_entry.get("secondary")
                    if "secondary" in loc_entry
                    else loc_entry.get("headline_secondary", cand.headline_secondary)
                )
                loc_title = (
                    loc_entry.get("title") or loc_entry.get("paired_title") or cand.paired_title
                )

                # Zero-word language-universal full_bleed_paradox copies cleanly at $0.00!
                if not loc_primary and cand.layout_archetype == "full_bleed_paradox":
                    base_path = Path(base_rendered["output_path"])
                    out_loc_path = (
                        lang_dir / f"thumb_{cand.concept_id}_{cand.slug}_{lang}{base_path.suffix}"
                    )
                    shutil.copy2(base_path, out_loc_path)
                    localized_by_id[cand.concept_id][lang] = {
                        "locale": lang,
                        "headline_primary": None,
                        "headline_secondary": None,
                        "paired_title": loc_title,
                        "hero_image_sha256": hero["sha256"],
                        "output_path": _rel_path(out_loc_path, ws),
                        "output_sha256": schemas.file_sha256(out_loc_path),
                        "output_format": base_rendered["output_format"],
                        "file_size_bytes": out_loc_path.stat().st_size,
                        "dom_qa_passed": True,
                        "dom_qa_issues": [],
                        "missing_glyph_ratio": 0.0,
                        "missing_chars": [],
                        "checked_chars": 0,
                        "zero_word_passthrough": True,
                    }
                    continue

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
                    theme_manifest=theme_manifest,
                    tokens=tokens,
                    dpr=eff_dpr,
                    max_bytes=max_bytes,
                    headline_primary=loc_primary,
                    headline_secondary=loc_secondary,
                    override_headlines=True,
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
            photo = rendered["photometry"]
            ov_ratio, ov_redundant, ov_tokens = overlap_by_id[cand.concept_id]
            jargon_issues = lint_thumbnail_jargon(cand.headline_primary, cand.headline_secondary)
            t_adv = title_advisories_by_id.get(cand.concept_id, [])

            if ov_redundant:
                advisories.append(
                    f"Variant {cand.concept_id} lexical redundancy flagged "
                    f"({ov_ratio:.0%} overlap with paired_title: {ov_tokens})."
                )
            for adv in t_adv:
                advisories.append(f"Variant {cand.concept_id} title advisory: {adv}")

            failure_reasons: list[str] = []
            if jargon_issues:
                failure_reasons.extend(jargon_issues)
            if not dom_qa.get("passed", True):
                failure_reasons.extend(list(dom_qa.get("issues") or []))
            if not photo.get("passed", True):
                failure_reasons.extend(list(photo.get("issues") or []))
            if rendered["file_size_bytes"] > max_bytes:
                failure_reasons.append(
                    f"file_size_exceeds_cap ({rendered['file_size_bytes']} > {max_bytes})"
                )

            factual_status: Literal["PASS", "FAIL", "SKIPPED"] = "SKIPPED"
            cohesion_score: float | None = None
            curiosity_score: float | None = None
            prestige_score: float | None = None
            inline_aligned: bool | None = (
                bool(inline_preview_dsp.get("passed"))
                if inline_preview_dsp.get("checked")
                else None
            )
            helium_dict: dict[str, Any] = {}
            if not effective_skip_vlm:
                audit = helium_by_id.get(cand.concept_id)
                if audit is None:
                    failure_reasons.append("missing_helium_candidate_audit")
                    factual_status = "FAIL"
                else:
                    factual_status = audit.factual_math_check
                    cohesion_score = round(float(audit.visual_cohesion_score), 3)
                    curiosity_score = round(float(audit.cold_viewer_curiosity_score), 3)
                    prestige_score = round(float(audit.educational_trust_prestige_score), 3)
                    if video_uri:
                        inline_aligned = bool(
                            audit.inline_preview_0_8s_aligned
                            and audit.no_black_fade_or_logo_bumper
                            and (inline_aligned is not False)
                        )
                    helium_dict = audit.model_dump(mode="json")
                    vlm_ok, vlm_reasons = evaluate_helium_candidate_verdict(
                        audit,
                        video_uri_checked=bool(video_uri),
                        decision_scores=decision_by_id.get(cand.concept_id),
                    )
                    if not vlm_ok:
                        failure_reasons.extend(vlm_reasons)

            cand_reports.append(
                ThumbnailCandidateReport(
                    concept_id=cand.concept_id,
                    slug=cand.slug,
                    layout_archetype=cand.layout_archetype,
                    hook_archetype=cand.hook_archetype,
                    theme_id=theme_manifest.theme_id,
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
                    dpr=eff_dpr,
                    width_px=int(rendered["width_px"]),
                    height_px=int(rendered["height_px"]),
                    file_size_bytes=int(rendered["file_size_bytes"]),
                    display_word_count=count_display_words(
                        cand.headline_primary, cand.headline_secondary
                    ),
                    lexical_overlap_ratio=ov_ratio,
                    title_thumb_redundant=ov_redundant,
                    jargon_lint_issues=jargon_issues,
                    title_lint_advisories=t_adv,
                    photometry=photo,
                    dom_qa_passed=bool(dom_qa.get("passed", True)),
                    dom_qa_issues=list(dom_qa.get("issues") or []),
                    decision_triage=decision_by_id.get(cand.concept_id, {}),
                    helium_audit=helium_dict,
                    factual_math_check=factual_status,
                    visual_cohesion_score=cohesion_score,
                    cold_viewer_curiosity_score=curiosity_score,
                    educational_trust_prestige_score=prestige_score,
                    inline_preview_0_8s_aligned=inline_aligned,
                    passed=len(failure_reasons) == 0,
                    failure_reasons=failure_reasons,
                    retry_count=retry_counts[cand.concept_id],
                    localized_outputs=localized_by_id[cand.concept_id],
                )
            )

        plan_out_path = thumbs_dir / "thumbnail_plan.json"
        schemas.save_json_atomic(plan_out_path, active_plan)

        overall_passed = all(c.passed for c in cand_reports)
        report = ThumbnailPackagingReport(
            workspace=ws.as_posix(),
            theme_id=theme_manifest.theme_id,
            dpr=eff_dpr,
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
            inline_preview_dsp=inline_preview_dsp,
            recommended_upload_order=recommended_order,
            candidates=cand_reports,
            advisories=advisories,
            telemetry_summary=usage_ledger.summary(),
            created_at=datetime.now(UTC),
        )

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
    """Ensure ``$0.00`` localized thumbnails exist for ``locale`` without clobbering VLM QA reports."""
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

    theme_manifest = _resolve_thumbnail_theme(
        ws,
        explicit_theme=report.theme_id,
        plan_theme=plan.theme_id,
    )
    tokens = ctl_tokens.compile_tokens_dict(theme_manifest.model_dump(mode="python"))
    eff_dpr = float(report.dpr or THUMB_DEFAULT_DPR)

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
            has_loc_primary = "primary" in loc_entry or "headline_primary" in loc_entry
            loc_primary = (
                (loc_entry.get("primary") or loc_entry.get("headline_primary"))
                if has_loc_primary
                else cand.headline_primary
            )
            loc_secondary = (
                loc_entry.get("secondary")
                if "secondary" in loc_entry
                else loc_entry.get("headline_secondary", cand.headline_secondary)
            )
            loc_title = loc_entry.get("title") or loc_entry.get("paired_title") or cand.paired_title

            # Zero-word language-universal full_bleed_paradox copies cleanly at $0.00!
            if (
                not loc_primary
                and cand.layout_archetype == "full_bleed_paradox"
                and crep.output_path
            ):
                base_path = (ws / crep.output_path).resolve()
                if base_path.is_file():
                    out_loc_path = (
                        lang_dir / f"thumb_{cand.concept_id}_{cand.slug}_{lang}{base_path.suffix}"
                    )
                    shutil.copy2(base_path, out_loc_path)
                    merged_locs = dict(crep.localized_outputs)
                    merged_locs[lang] = {
                        "locale": lang,
                        "headline_primary": None,
                        "headline_secondary": None,
                        "paired_title": loc_title,
                        "hero_image_sha256": crep.hero_image_sha256,
                        "output_path": _rel_path(out_loc_path, ws),
                        "output_sha256": schemas.file_sha256(out_loc_path),
                        "output_format": crep.output_format,
                        "file_size_bytes": out_loc_path.stat().st_size,
                        "dom_qa_passed": True,
                        "dom_qa_issues": [],
                        "missing_glyph_ratio": 0.0,
                        "missing_chars": [],
                        "checked_chars": 0,
                        "zero_word_passthrough": True,
                    }
                    updated_candidates.append(
                        crep.model_copy(update={"localized_outputs": merged_locs})
                    )
                    continue

            out_loc_png = lang_dir / f"thumb_{cand.concept_id}_{cand.slug}_{lang}.png"
            loc_res = render_single_thumbnail(
                cand,
                hero_path=hero_path,
                hero_is_transparent_rgba=(crep.hero_source == "reused_rgba_plate"),
                out_png=out_loc_png,
                renderer=active_renderer,
                theme_manifest=theme_manifest,
                tokens=tokens,
                dpr=eff_dpr,
                headline_primary=loc_primary,
                headline_secondary=loc_secondary,
                override_headlines=True,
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
            "V6 3-Theme 4-Layout High-CTR Thumbnail Studio: generate orthogonal 1920x1080 / "
            "3840x2160 UHD thumbnails (<= 10 MB), dual-mode YouTube feed sheet, Dual VLM QA, "
            "0-8s inline preview continuity, and $0.00 localized variants."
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
        "--theme",
        default=None,
        help="Optional V6 theme ID (warm_chalkboard, engineering_vellum, editorial_broadsheet).",
    )
    parser.add_argument(
        "--dpr",
        type=float,
        default=THUMB_DEFAULT_DPR,
        help="Device scale factor over 1280x720 logical grid (default: 1.5 -> 1920x1080 FHD).",
    )
    parser.add_argument(
        "--uhd",
        action="store_true",
        help="Render 3840x2160 4K UHD thumbnails (dpr=3.0, NB3 2K, <= 10 MB cap).",
    )
    parser.add_argument(
        "--legacy-2mb",
        action="store_true",
        help="Enforce optional legacy 2 MB file size cap instead of 10 MB V6 ceiling.",
    )
    parser.add_argument(
        "--feed-sheet",
        nargs="?",
        const="default",
        default=None,
        metavar="PATH",
        help=(
            "Emit Dual-Mode YouTube feed sheet (optional output PNG path; defaults to "
            "05_output/thumbnails/youtube_feed_mockup.png)."
        ),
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
        help="Optional Gemini Files API URI for 0-8s inline preview & first-30s (0s..35s) promise check.",
    )
    parser.add_argument(
        "--video-path",
        default=None,
        help="Optional local MP4 path for $0.00 t=0:00-0:08 muted inline feed-preview check.",
    )
    parser.add_argument(
        "--skip-vlm-qa",
        action="store_true",
        help="Skip Stage 1/2 Gemini VLM QA gates (run deterministic DOM + photometry + size QA only).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Synthesize deterministic $0.00 theme-native hero placeholders and skip Gemini API calls.",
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
    resolved_feed_override = None if args.feed_sheet in (None, "default") else Path(args.feed_sheet)
    report = generate_thumbnails(
        args.workspace,
        plan_path=args.plan,
        theme_id=args.theme,
        dpr=float(args.dpr),
        uhd=bool(args.uhd),
        legacy_2mb=bool(args.legacy_2mb),
        feed_sheet_path=resolved_feed_override,
        batch=bool(args.batch),
        locales=locales_list,
        video_uri=args.video_uri,
        video_path=args.video_path,
        skip_vlm_qa=bool(args.skip_vlm_qa),
        dry_run=bool(args.dry_run),
        force=bool(args.force),
    )

    if args.json:
        print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
    else:
        status = "PASS" if report.passed else "FAIL"
        print(
            f"[thumbnails] {status} — theme={report.theme_id} dpr={report.dpr:g} | "
            f"{len(report.candidates)} variant(s) | runtime={report.duration_label} | "
            f"feed={report.feed_mockup_path} | publish_pack_updated={report.publish_pack_updated}"
        )
        for cand in report.candidates:
            c_status = "PASS" if cand.passed else f"FAIL ({'; '.join(cand.failure_reasons)})"
            print(
                f"  - Variant {cand.concept_id} ({cand.layout_archetype}/{cand.slug}): {c_status} | "
                f"{cand.width_px}x{cand.height_px} {cand.output_format} "
                f"({cand.file_size_bytes:,} B) | math={cand.factual_math_check}"
            )
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
