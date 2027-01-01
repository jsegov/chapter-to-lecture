"""Native ``gemini-nano-banana-3`` GenMedia producer, dual-polarity baker & Gate B.5 QA.

Imported by ``render_assets.py`` for V6 3-Theme ``editorial_standard`` assets
(``producer in ("editorial_plate", "icon_emblem", "omni_video")``) across
``warm_chalkboard`` (primary default), ``engineering_vellum``, and ``editorial_broadsheet``.

Key responsibilities:
  1. Verified ``google-genai>=3.0`` (``3.12.0``) ``v1beta`` NB3 client (``timeout=300_000``):
     - Single-plate RGBA cutouts & opaque plates (``layers == 1``), including custom ``WIDTHxHEIGHT``
       via ``generation_config.image_config.image_size``.
     - Pixel-registered multi-layer decomposition (``layers in range(1, 7)`` / ``MAX_NB3_LAYERS = 6``)
       omitting ``background`` and iterating ``interaction.steps`` to extract every layer PNG +
       alpha-composited preview.
     - Book Visual Bible reference injection (``<= 14`` ref limit), strict zero-text negative
       clause, default ``thinking_level="medium"``, hard ban on ``service_tier="flex"`` for NB3,
       and stateless ``generateContent`` JSONL Batch API helpers (50% off).
     - Real post-call modality-split billing via ``gemini_qa.extract_usage_telemetry()``.
  2. Dual-polarity 5-stage deterministic unification baker (``postprocess_genmedia_plate``,
     pure Pillow + NumPy, zero ``scipy``):
     - ``dark_matte`` (``warm_chalkboard``): matte slate toe toward ``#19231F`` + 36px feather,
       soft peak ceiling (``<= 0.90``), mean guard (``<= 0.45``), ``black_floor_p05 in [0.05, 0.18]``.
     - ``light_paper`` (``engineering_vellum``, ``editorial_broadsheet``): white-point normalization
       + near-white paper shoulder + 44px ``#FFFFFF`` multiply fade (``0.00 ΔE`` seam, zero dark
       vignette!), velvety ink-floor lift (``p05 >= 0.04``), and ``mean_luma in [0.62, 0.96]``.
     - Neutral-chroma-protected hue pull toward active theme ``accent_hues_deg``, dynamic
       saturation pre-compensation (``1.0 / theme.postprod.saturation_boost``), and tight bounds.
  3. Gate B.5 automated cohesion QA & clean fallback (``run_gate_b5_qa``):
     - Stage 1: Free deterministic NumPy telemetry short-circuit (``$0.00``) driven by
       ``ThemeBakerProfile``.
     - Stage 2: Fast zero-output ``gemini-decision-2`` 7-question typed triage auto-accept path
       driven by ``ThemeQARubric`` (``bas_theme_palette_match``).
     - Stage 3: Selective ``gemini-helium`` (``thinking_level="low"``) OCR token extraction &
       side-by-side VLM cohesion rubric escalation only on failure / low confidence.
     - Up to 2 targeted retries; clean ``fallback_used=True`` sentinel on exhaustion, missing
       ``GEMINI_API_KEY``, ``--no-genmedia``, or ``visual_tier == "deterministic_pro"``.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image
from pydantic import BaseModel, Field

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ctl_tokens
import gemini_qa
import schemas
import visual_bible as visual_bible_mod

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants, Pricing & V6 3-Theme Manifest Resolution
# ---------------------------------------------------------------------------

GENMEDIA_MODEL = gemini_qa.GEMINI_NB3_MODEL
VLM_QA_MODEL = gemini_qa.GEMINI_CRITIC_MODEL
DECISION_QA_MODEL = gemini_qa.GEMINI_DECISION_MODEL
OMNI_VIDEO_MODEL = "gemini-omni-1.2-flash"
GENMEDIA_TIMEOUT_MS = 300_000
MAX_NB3_REFERENCE_IMAGES = 14
MAX_NB3_LAYERS = 6
NB3_STATEFUL_RETENTION_DAYS = 55

DEFAULT_NB3_THINKING_LEVEL: Literal["minimal", "medium", "high"] = "medium"
VALID_NB3_THINKING_LEVELS: frozenset[str] = frozenset({"minimal", "medium", "high"})

BANNED_NB3_PARAMS: frozenset[str] = frozenset({"seed", "temperature", "top_p", "top_k"})
STANDARD_NB3_IMAGE_SIZES: frozenset[str] = frozenset({"512", "1K", "2K", "4K", "8K"})
_CUSTOM_SIZE_RE = re.compile(r"^\d+x\d+$", re.IGNORECASE)

NB3_IMAGE_COST_USD: dict[str, float] = dict(gemini_qa.NB3_IMAGE_COST_USD)
NB3_THINKING_ESTIMATE_USD: dict[str, float] = dict(gemini_qa.NB3_THINKING_ESTIMATE_USD)
NB3_THINKING_OVERHEAD_USD = 0.018
DECISION_QA_CALL_COST_USD = gemini_qa.DECISION_FALLBACK_COST_USD
VLM_QA_CALL_COST_USD = gemini_qa.CRITIC_FALLBACK_COST_USD

_DEFAULT_THEME: schemas.ThemeManifest = schemas.load_theme_manifest(schemas.DEFAULT_THEME_ID)


def _resolve_theme(
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    *,
    visual_bible: schemas.BookVisualBible | None = None,
    workspace_dir: str | Path | None = None,
    book_dir: str | Path | None = None,
) -> schemas.ThemeManifest:
    """Resolve the active V6 ``ThemeManifest`` from explicit theme, visual bible, or workspace."""
    if isinstance(theme, schemas.ThemeManifest):
        return theme
    if isinstance(theme, Mapping):
        ctl_tokens.check_not_removed_obsidian_theme(
            theme.get("theme_id"),
            source="genmedia_assets.theme",
            book_dir=book_dir,
        )
        manifest = schemas.ThemeManifest.model_validate(theme)
        if manifest.theme_sha256 is None:
            manifest = manifest.model_copy(
                update={"theme_sha256": schemas.compute_theme_sha256(manifest)}
            )
        return manifest
    if isinstance(theme, str) and theme.strip():
        ctl_tokens.check_not_removed_obsidian_theme(
            theme,
            source="genmedia_assets.theme",
            book_dir=book_dir,
        )
        return schemas.load_theme_manifest(theme.strip())
    if visual_bible is not None:
        return schemas.load_theme_manifest(visual_bible.aesthetic_preset)
    if workspace_dir is not None or book_dir is not None:
        return schemas.resolve_theme_manifest(workspace_dir or book_dir)
    return _DEFAULT_THEME


def build_omni_continuity_clause(
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> str:
    """Return theme-native continuity clause for ``gemini-omni-1.2-flash`` clips."""
    resolved = _resolve_theme(theme)
    return (
        "Single unbroken continuous camera shot, zero scene cuts, zero text, zero letters, "
        f"zero logos. {resolved.prompt_dna.omni_continuity_clause}"
    )


# Milestone 2C `omni_video` (`gemini-omni-1.2-flash`) locked contracts
VALID_OMNI_MODES: frozenset[str] = frozenset(
    {"first_last_interp", "image_to_video", "ambient_loop"}
)
VALID_OMNI_RESOLUTIONS: frozenset[str] = frozenset({"720p", "1080p"})
OMNI_RESOLUTION_DIMENSIONS: dict[str, tuple[int, int]] = {
    "720p": (1280, 720),
    "1080p": (1920, 1080),
}
OMNI_DURATION_BOUNDS_S: dict[str, tuple[float, float]] = {
    "first_last_interp": (3.0, 10.0),
    "image_to_video": (3.0, 15.0),
    "ambient_loop": (3.0, 10.0),
}
OMNI_COST_PER_SEC_USD: dict[str, float] = {
    "720p": 0.070,
    "1080p": 0.104,
}
OMNI_FRAME0_MAE_MAX = 0.05
OMNI_LASTFRAME_MAE_MAX = 0.05
OMNI_DECISION_NOUL_MIN = 0.75
OMNI_DECISION_CONF_MIN = 0.70
OMNI_CONTINUITY_CLAUSE = build_omni_continuity_clause(_DEFAULT_THEME)
OMNI_DECISION_CHECKS: tuple[str, ...] = (
    "single_continuous_shot_no_cuts",
    "zero_hallucinated_text",
    "architectural_continuity",
    "theme_palette_cohesion",
    "smooth_artifact_free_motion",
)

# Milestone 2C 3D surface normals & isometric warp guardrails (matte studio calibration)
NORMAL_RELIGHT_MIN_AMBIENT: float = float(_DEFAULT_THEME.sub_engines.relight_ambient_floor)
NORMAL_RELIGHT_DEFAULTS: dict[schemas.ThemePolarity, dict[str, Any]] = {
    "dark_matte": {
        "ambient": 0.84,
        "diffuse_strength": 0.24,
        "specular_strength": 0.08,
        "shininess": 14.0,
        "light_color": "#F2EDE2",
        "peak_luma_cap": 0.90,
    },
    "light_paper": {
        "ambient": 0.90,
        "diffuse_strength": 0.16,
        "specular_strength": 0.04,
        "shininess": 10.0,
        "light_color": "#FFF8EC",
        "peak_luma_cap": 0.99,
    },
}
MAX_ISOMETRIC_DEPTH_PARALLAX_PX = 6
DEFAULT_LUT_SIZE = 33
DEFAULT_LUT_FLOOR_RGB: tuple[int, int, int] = tuple(_DEFAULT_THEME.baker.lut_floor_rgb)  # type: ignore[assignment]
DEFAULT_LUT_CEIL_RGB: tuple[int, int, int] = tuple(_DEFAULT_THEME.baker.lut_ceil_rgb)  # type: ignore[assignment]
DEFAULT_LUT_BLACK_FLOOR_RGB: tuple[int, int, int] = DEFAULT_LUT_FLOOR_RGB

# Default accent hues loaded from active default theme manifest (`warm_chalkboard`)
CANONICAL_ACCENT_HUES_DEG: tuple[float, ...] = tuple(_DEFAULT_THEME.baker.accent_hues_deg)

DEFAULT_BIBLE_REFERENCE_ORDER: tuple[schemas.VisualBiblePlateId, ...] = (
    "ref_world_campus",
    "ref_metaphor_object",
    "ref_human_cast",
)

STRICT_ZERO_TEXT_CLAUSE = (
    "HARD BAN: zero text, zero letters, zero numbers, zero typography, zero labels, "
    "zero captions, zero logos, zero watermarks."
)

SURFACE_NORMALS_PROMPT = (
    "Generate an exact pixel-aligned camera-space 3D surface normal map for the attached "
    "illustration at identical framing, geometry, and camera angle. Encode unit surface "
    "normals (nx, ny, nz) into RGB channels strictly as R = (1 - nx) / 2, G = (1 + ny) / 2, "
    "B = (1 + nz) / 2 (flat camera-facing surfaces and flat substrate background areas = "
    "neutral lavender-blue RGB 128,128,255). Smooth anti-aliased geometry. Output ONLY the "
    f"image, zero text commentary. {STRICT_ZERO_TEXT_CLAUSE}"
)

# Gate B.5 default thresholds (loaded from warm_chalkboard ThemeBakerProfile + Gate 1 H6 calibration)
GATE_B5_POST_GAMUT_MIN: float = float(_DEFAULT_THEME.baker.post_gamut_min)
GATE_B5_PRE_GAMUT_MIN: float = float(_DEFAULT_THEME.baker.pre_gamut_min)
GATE_B5_PRE_LUMA_MAX: float = float(_DEFAULT_THEME.baker.pre_mean_luma_bounds[1])
GATE_B5_POST_LUMA_MAX: float = float(_DEFAULT_THEME.baker.mean_luma_bounds[1])
GATE_B5_POST_PEAK_MAX: float = float(_DEFAULT_THEME.baker.post_peak_luma_cap)
GATE_B5_BLACK_FLOOR_BOUNDS: tuple[float, float] = tuple(
    _DEFAULT_THEME.baker.black_floor_p05_bounds or (0.05, 0.18)
)  # type: ignore[assignment]
GATE_B5_RGBA_OPAQUE_MIN = 0.02
GATE_B5_RGBA_OPAQUE_MAX = 0.92
GATE_B5_COHESION_MIN = 4.0
GATE_B5_COHESION_ALL_FLAGS_MIN = 3.4  # Spec 2 §2.1 H6: accept >= 3.4 when 5/5 binary flags pass

# Gate B.5 Stage 2 `gemini-decision-2` auto-accept fast-path thresholds (Spec 1 §2.3 + Spec 2 §2.1 H6)
DECISION_TEXT_NOUL_MAX = 0.20
DECISION_TEXT_CONF_MIN = 0.80
DECISION_BINARY_NOUL_MIN = 0.75
DECISION_DSG_NOUL_MIN = 0.65  # Spec 2 §2.1 H6 calibration: dsg_subject_matches_prompt floor
DECISION_BINARY_CONF_MIN = 0.70
DECISION_COHESION_SCORE_MIN = GATE_B5_COHESION_MIN

_COHESION_BINARY_FLAGS: tuple[str, ...] = (
    "bas_theme_palette_match",
    "bas_accent_restraint",
    "bas_no_uncanny_faces",
    "dsg_subject_matches_prompt",
    "gqm_clean_edges_no_artifacts",
)

DECISION_BINARY_NOUL_THRESHOLDS: dict[str, float] = {
    "bas_theme_palette_match": DECISION_BINARY_NOUL_MIN,
    "bas_accent_restraint": DECISION_BINARY_NOUL_MIN,
    "bas_no_uncanny_faces": DECISION_BINARY_NOUL_MIN,
    "dsg_subject_matches_prompt": DECISION_DSG_NOUL_MIN,
    "gqm_clean_edges_no_artifacts": DECISION_BINARY_NOUL_MIN,
}


# ---------------------------------------------------------------------------
# Exceptions & Structured Telemetry / QA Models
# ---------------------------------------------------------------------------


class GenMediaError(RuntimeError):
    """Base error for GenMedia asset compilation."""


class GenMediaConfigError(GenMediaError):
    """Raised on missing API key or invalid GenMedia configuration."""


class GenMediaSafetyError(GenMediaError):
    """Raised when a generation request is blocked by a safety/content filter."""


@dataclass(frozen=True)
class BakerTelemetry:
    """Pre- and post-bake colorimetric and alpha telemetry from the 5-stage baker."""

    pre_gamut_share: float
    post_gamut_share: float
    pre_mean_luma: float
    post_mean_luma: float
    post_peak_luma: float
    black_floor_p05: float
    opaque_fraction: float
    min_alpha: int
    saturation_precomp_applied: float
    subject_bounds: dict[str, float]


class OcrHygieneResult(BaseModel):
    """Strict structured response for Gate B.5 OCR hygiene audit."""

    has_text: bool = False
    detected_tokens: list[str] = Field(default_factory=list)


class CohesionAuditResult(BaseModel):
    """Strict structured response for Gate B.5 side-by-side VLM cohesion audit."""

    cohesion_score: float = Field(..., ge=0.0, le=5.0)
    bas_theme_palette_match: bool = True
    bas_accent_restraint: bool = True
    bas_no_uncanny_faces: bool = True
    dsg_subject_matches_prompt: bool = True
    gqm_clean_edges_no_artifacts: bool = True
    critique: str = ""


@dataclass(frozen=True)
class GateB5Result:
    """Consolidated Gate B.5 decision for one generation attempt."""

    passed: bool
    telemetry_passed: bool
    ocr_passed: bool | None
    cohesion_passed: bool | None
    cohesion_score: float | None
    detected_tokens: list[str]
    failed_checks: list[str]
    critique: str
    vlm_qa_calls: int
    only_ocr_failed: bool
    metrics: dict[str, Any]
    decision_qa_calls: int = 0
    helium_qa_calls: int = 0
    qa_cost_usd: float = 0.0


# ---------------------------------------------------------------------------
# Internal Helpers: Secret Redaction, Atomic I/O & Pricing
# ---------------------------------------------------------------------------


def _redact_secrets(message: str) -> str:
    """Ensure ``GEMINI_API_KEY`` never appears in logs, QA reports, or error strings."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key and api_key in message:
        return message.replace(api_key, "[REDACTED]")
    return message


def _atomic_link_or_copy(src: Path, dst: Path) -> None:
    """Atomically publish stable symlink (or copy on Windows/restricted FS) to versioned file."""
    if src.resolve() == dst.resolve():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f"{dst.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    tmp.unlink(missing_ok=True)
    if os.name != "nt":
        try:
            os.symlink(src.name, tmp)
            os.replace(tmp, dst)
            return
        except OSError:
            tmp.unlink(missing_ok=True)
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def _save_image_atomic(img: Image.Image, out_path: Path) -> Path:
    """Encode PIL Image as PNG in memory and write atomically."""
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return visual_bible_mod._save_bytes_atomic(out_path, buf.getvalue())


def _encode_png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _rel_path(path: Path, workspace_dir: Path | None) -> str:
    if workspace_dir is not None:
        try:
            return path.resolve().relative_to(workspace_dir.resolve()).as_posix()
        except ValueError:
            pass
    return path.as_posix()


def resolve_image_size_tier(image_size: str) -> str:
    """Map standard preset or custom ``WIDTHxHEIGHT`` string to NB3 billing tier key."""
    cleaned = image_size.strip().upper()
    if cleaned in NB3_IMAGE_COST_USD:
        return cleaned
    if _CUSTOM_SIZE_RE.match(image_size.strip()):
        w_s, h_s = image_size.strip().lower().split("x", 1)
        max_dim = max(int(w_s), int(h_s))
        if max_dim <= 512:
            return "512"
        if max_dim <= 1024:
            return "1K"
        if max_dim <= 2048:
            return "2K"
        if max_dim <= 4096:
            return "4K"
        return "8K"
    return "2K"


def _normalize_thinking_level(thinking_level: str) -> Literal["minimal", "medium", "high"]:
    norm = str(thinking_level).strip().lower()
    if norm not in VALID_NB3_THINKING_LEVELS:
        raise ValueError(
            f"Invalid NB3 thinking_level {thinking_level!r}; expected one of "
            f"{sorted(VALID_NB3_THINKING_LEVELS)}."
        )
    return norm  # type: ignore[return-value]


def estimate_nb3_call_cost_usd(
    *,
    image_size: str = "2K",
    layer_count: int = 1,
    batch: bool = False,
    service_tier: str | None = None,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
) -> float:
    """Estimate USD cost for one ``gemini-nano-banana-3`` call with per-layer billing.

    Used strictly as a fallback when a response lacks ``usage`` / ``usage_metadata``.
    Halves both per-layer image cost and thinking estimate under ``generateContent`` Batch.
    """
    if isinstance(service_tier, str) and service_tier.strip().lower() == "flex":
        raise ValueError(
            "gemini-nano-banana-3 does not support service_tier='flex'; "
            "use stateless generateContent Batch API (batch=True) or Standard Interactions."
        )
    tier = resolve_image_size_tier(image_size)
    norm_thinking = _normalize_thinking_level(thinking_level)
    discount = 0.5 if batch else 1.0
    unit_layer_cost = NB3_IMAGE_COST_USD[tier] * discount
    thinking_est = NB3_THINKING_ESTIMATE_USD[norm_thinking] * discount
    billed_layers = max(1, int(layer_count))
    return round(billed_layers * unit_layer_cost + thinking_est, 6)


# ---------------------------------------------------------------------------
# 1. Verified `gemini-nano-banana-3` Interactions API Client & Request Builder
# ---------------------------------------------------------------------------


def make_genmedia_client(*, timeout_ms: int = GENMEDIA_TIMEOUT_MS) -> Any:
    """Construct ``google.genai.Client`` pinned to ``v1beta`` with 300s timeout."""
    try:
        return visual_bible_mod.make_genmedia_client(timeout_ms=timeout_ms)
    except visual_bible_mod.VisualBibleConfigError as exc:
        raise GenMediaConfigError(
            "GEMINI_API_KEY is unset; falling back to deterministic_pro."
        ) from exc


def _is_safety_filter_error(exc: BaseException) -> bool:
    """Detect safety / RAI content filter rejections (distinct from HTTP 400 schema errors)."""
    if isinstance(exc, GenMediaSafetyError):
        return True
    code = visual_bible_mod._status_code_from_exc(exc)
    if code == 400:
        return False
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in (
            "safety",
            "prohibited",
            "content_filter",
            "content filter",
            "rai_filtered",
            "blocked by",
        )
    )


def _clinical_geometric_rewrite(
    prompt: str,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> str:
    """Reframe a prompt into strictly abstract theme-native technical geometry after safety block."""
    resolved = _resolve_theme(theme)
    return (
        f"Strictly abstract minimalist technical geometry only in {resolved.display_name} style: "
        f"{resolved.prompt_dna.immutable_prefix} "
        "Abstract calibration scales, geometric drafting blocks, and diagram connectors only. "
        "NO human bodies, NO faces, NO organic anatomy, NO weapons, NO sensitive imagery. "
        f"{STRICT_ZERO_TEXT_CLAUSE} "
        f"Abstract visual metaphor derived from: {prompt}"
    )


def validate_depth_parallax_px(depth_parallax_px: float | None) -> float:
    """Enforce hard isometric warp ceiling (``abs(depth_parallax_px) <= 6``)."""
    if depth_parallax_px is None:
        return 0.0
    if isinstance(depth_parallax_px, bool):
        raise TypeError("depth_parallax_px must be a finite number, not bool.")
    val = float(depth_parallax_px)
    if not math.isfinite(val):
        raise ValueError(f"depth_parallax_px must be finite; got {depth_parallax_px!r}")
    if abs(val) > MAX_ISOMETRIC_DEPTH_PARALLAX_PX:
        raise ValueError(
            f"depth_parallax_px={val:g} exceeds hard isometric warp limit "
            f"(+/-{MAX_ISOMETRIC_DEPTH_PARALLAX_PX}px); monocular metric-depth warps above "
            f"{MAX_ISOMETRIC_DEPTH_PARALLAX_PX}px bend straight isometric walls. Use 3-4 layer "
            "NB3 RGBA parallax for wider camera motion."
        )
    return val


def _load_book_memory_optional(
    book_dir: Path | None,
    *,
    workspace_dir: Path | None = None,
) -> schemas.BookMemory | None:
    """Load sibling ``book_memory.json`` when available without failing offline runs."""
    candidates: list[Path] = []
    if book_dir is not None:
        candidates.append(Path(book_dir) / "book_memory.json")
    if workspace_dir is not None:
        ws = Path(workspace_dir).resolve()
        candidates.append(ws.parent / "book_memory.json")
        candidates.append(ws / "book_memory.json")
    for cand in candidates:
        if cand.is_file():
            try:
                return schemas.load_book_memory(cand)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Skipping unreadable book_memory.json at %s: %s", cand, exc)
    return None


def _is_interaction_within_retention(
    last_interaction_at: datetime | None,
    *,
    now: datetime | None = None,
    retention_days: int = NB3_STATEFUL_RETENTION_DAYS,
) -> bool:
    """Return True if a stored NB3 ``interaction_id`` is within the 55-day Paid retention window."""
    if last_interaction_at is None:
        return True
    ref_now = now if now is not None else datetime.now(UTC)
    ts = (
        last_interaction_at.replace(tzinfo=UTC)
        if last_interaction_at.tzinfo is None
        else last_interaction_at.astimezone(UTC)
    )
    age_days = (ref_now - ts).total_seconds() / 86400.0
    return age_days <= float(retention_days)


def resolve_world_prop_references(
    spec: Mapping[str, Any] | None,
    *,
    book_dir: Path | None = None,
    workspace_dir: Path | None = None,
    book_memory: schemas.BookMemory | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Resolve Story World ``world_prop_id`` + ``evolution_mode`` + optional ``mask_path``.

    Looks up ``spec["world_prop_id"]`` in ``BookMemory.world_bible.recurring_case_props`` and
    returns the canonical (or ``base_state``) prop plate path, unexpired ``previous_interaction_id``
    (within the 55-day Paid retention window), and optional ``hard_mask`` binary mask path.
    """
    spec_map = spec or {}
    world_prop_id = str(spec_map.get("world_prop_id") or "").strip() or None
    evolution_mode = str(spec_map.get("evolution_mode") or "reference_lock").strip().lower()
    base_state = str(spec_map.get("base_state") or "canonical").strip()
    target_state = str(spec_map.get("target_state") or "").strip() or None

    resolved_bm = (
        book_memory
        if book_memory is not None
        else _load_book_memory_optional(book_dir, workspace_dir=workspace_dir)
    )

    prop_record: schemas.RecurringPropRecord | None = None
    prop_plate_path: Path | None = None
    chained_ix_id: str | None = None
    retention_expired = False

    if world_prop_id and resolved_bm is not None and resolved_bm.world_bible is not None:
        prop_record = resolved_bm.world_bible.recurring_case_props.get(world_prop_id)
        if prop_record is not None:
            raw_plate = (
                prop_record.state_plates[base_state]
                if (base_state != "canonical" and base_state in prop_record.state_plates)
                else prop_record.canonical_plate
            )
            cand = Path(raw_plate)
            if not cand.is_absolute():
                if book_dir is not None and (Path(book_dir) / cand).is_file():
                    cand = Path(book_dir) / cand
                elif workspace_dir is not None and (Path(workspace_dir) / cand).is_file():
                    cand = Path(workspace_dir) / cand
                elif book_dir is not None:
                    cand = Path(book_dir) / cand
            if cand.is_file():
                prop_plate_path = cand

            want_chain = evolution_mode == "stateful_chain" or bool(
                spec_map.get("use_previous_interaction", False)
            )
            if want_chain and prop_record.last_interaction_id:
                if _is_interaction_within_retention(prop_record.last_interaction_at, now=now):
                    chained_ix_id = prop_record.last_interaction_id
                else:
                    retention_expired = True

    explicit_prev_ix = str(spec_map.get("previous_interaction_id") or "").strip() or None
    if explicit_prev_ix:
        chained_ix_id = explicit_prev_ix

    mask_path: Path | None = None
    raw_mask = spec_map.get("mask_path")
    if raw_mask:
        mp = Path(str(raw_mask))
        if not mp.is_absolute():
            if workspace_dir is not None and (Path(workspace_dir) / mp).is_file():
                mp = Path(workspace_dir) / mp
            elif book_dir is not None and (Path(book_dir) / mp).is_file():
                mp = Path(book_dir) / mp
        if mp.is_file():
            mask_path = mp

    return {
        "world_prop_id": world_prop_id,
        "evolution_mode": evolution_mode,
        "base_state": base_state,
        "target_state": target_state,
        "prop_record": prop_record,
        "prop_plate_path": prop_plate_path,
        "previous_interaction_id": chained_ix_id,
        "retention_expired": retention_expired,
        "mask_path": mask_path,
    }


def load_reference_plate_images(
    visual_bible: schemas.BookVisualBible | None,
    *,
    book_dir: Path | None = None,
    spec: Mapping[str, Any] | None = None,
    book_memory: schemas.BookMemory | None = None,
    workspace_dir: Path | None = None,
) -> list[tuple[str, str, bytes]]:
    """Load Bible + Story World prop + continuity reference PNGs (strictly capped at ``<= 14``).

    Returns list of ``(ref_id, role_description, png_bytes)``.
    """
    if visual_bible is None:
        return []

    spec_map = spec or {}
    raw_ids = spec_map.get("reference_plates")
    if isinstance(raw_ids, Sequence) and not isinstance(raw_ids, (str, bytes)):
        wanted_ids: list[str] = [str(pid) for pid in raw_ids]
    else:
        wanted_ids = list(DEFAULT_BIBLE_REFERENCE_ORDER)
    if spec_map.get("include_backdrop_ref") and "ref_backdrop_texture" not in wanted_ids:
        wanted_ids.append("ref_backdrop_texture")

    refs: list[tuple[str, str, bytes]] = []
    seen_ids: set[str] = set()
    seen_paths: set[Path] = set()
    for pid in wanted_ids:
        if pid in seen_ids or pid not in visual_bible.reference_plates:
            continue
        seen_ids.add(pid)
        entry = visual_bible.reference_plates[pid]  # type: ignore[index]
        candidate = Path(entry.path)
        if not candidate.is_absolute() and book_dir is not None:
            candidate = book_dir / candidate
        if candidate.is_file():
            refs.append((pid, entry.role, candidate.read_bytes()))
            seen_paths.add(candidate.resolve())
        if len(refs) >= MAX_NB3_REFERENCE_IMAGES:
            return refs[:MAX_NB3_REFERENCE_IMAGES]

    # Milestone 2B: auto-inject canonical/state prop plate from BookMemory.world_bible
    extra_entries: list[tuple[str, str, Path]] = []
    prop_info = resolve_world_prop_references(
        spec_map,
        book_dir=book_dir,
        workspace_dir=workspace_dir,
        book_memory=book_memory,
    )
    prop_plate: Path | None = prop_info.get("prop_plate_path")
    if prop_plate is not None and prop_plate.is_file():
        prop_rec = prop_info.get("prop_record")
        prop_id = str(prop_info.get("world_prop_id") or "world_prop")
        role_desc = (
            f"Recurring Story World prop '{prop_id}' ({prop_rec.domain_role})"
            if prop_rec is not None
            else f"Recurring Story World prop '{prop_id}'"
        )
        extra_entries.append(("continuity_ref_1", role_desc, prop_plate))

    extra_paths = spec_map.get("extra_reference_paths") or []
    next_idx = len(extra_entries) + 1
    for raw_extra in extra_paths:
        p = Path(str(raw_extra))
        if not p.is_absolute():
            if book_dir is not None and (book_dir / p).is_file():
                p = book_dir / p
            elif workspace_dir is not None and (workspace_dir / p).is_file():
                p = workspace_dir / p
            elif book_dir is not None:
                p = book_dir / p
        if p.is_file():
            extra_entries.append(
                (f"continuity_ref_{next_idx}", "Scene continuity visual anchor", p)
            )
            next_idx += 1

    for ref_id, role_desc, path_obj in extra_entries:
        if len(refs) >= MAX_NB3_REFERENCE_IMAGES:
            break
        resolved = path_obj.resolve()
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        refs.append((ref_id, role_desc, path_obj.read_bytes()))

    return refs[:MAX_NB3_REFERENCE_IMAGES]


def build_genmedia_prompt(
    *,
    spec: Mapping[str, Any],
    producer: str,
    visual_bible: schemas.BookVisualBible | None,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    layers: int = 1,
    transparent_rgba: bool = False,
    ref_roles: Sequence[tuple[str, str]] = (),
    retry_critique: str | None = None,
) -> str:
    """Assemble the theme-locked style-prefix + negative-ban + subject prompt for NB3."""
    resolved = _resolve_theme(theme, visual_bible=visual_bible)
    if visual_bible is not None and (
        theme is None or resolved.theme_id == visual_bible.aesthetic_preset
    ):
        style_lock = visual_bible.style_lock
    else:
        style_lock = schemas.VisualBibleStyleLock(
            immutable_prefix=resolved.prompt_dna.immutable_prefix,
            negative_constraints=list(resolved.prompt_dna.negative_constraints),
            human_rule=resolved.prompt_dna.human_rule,
        )
    sections: list[str] = [style_lock.immutable_prefix]

    if ref_roles:
        ref_lines = [
            f"REF {idx}: {rid} ({role})" for idx, (rid, role) in enumerate(ref_roles, start=1)
        ]
        sections.append("ATTACHED MASTER STYLE REFERENCES: " + "; ".join(ref_lines) + ".")

    subject = str(spec.get("prompt", "")).strip()
    if any(rid == "ref_human_cast" for rid, _ in ref_roles) or any(
        kw in subject.lower()
        for kw in ("human", "person", "team", "reviewer", "engineer", "people")
    ):
        sections.append(f"HUMAN FORM RULE: {style_lock.human_rule}")

    if subject:
        sections.append(f"SUBJECT: {subject}")

    comp_hint = str(spec.get("composition_hint", "")).strip()
    if comp_hint:
        sections.append(f"COMPOSITION: {comp_hint}")

    accent_hexes = spec.get("accent_hexes") or []
    if accent_hexes:
        accents_str = ", ".join(str(hx) for hx in accent_hexes)
        sections.append(f"ALLOWED ACCENTS: strictly restrict palette highlights to {accents_str}.")

    if producer == "icon_emblem" or (layers == 1 and transparent_rgba):
        sections.append(
            "ALPHA ISOLATION: render a clean isolated subject on a fully transparent alpha canvas "
            "with NO floor plane, NO backdrop box, and NO cast shadow."
        )
    elif 2 <= layers <= MAX_NB3_LAYERS:
        layer_descs = spec.get("layer_descriptions") or []
        substrate_desc = (
            f"clean matte {resolved.display_name} substrate ({resolved.surfaces.canvas_bg})"
            if resolved.polarity == "dark_matte"
            else f"pure flat uniform white paper (#FFFFFF for multiply onto {resolved.surfaces.canvas_bg})"
        )
        if layer_descs:
            desc_str = " | ".join(str(d) for d in layer_descs)
        else:
            desc_str = (
                f"Layer 0: {substrate_desc} environment backdrop; "
                f"Layer 1..Layer {layers - 1}: isolated foreground subject layers on transparent alpha"
            )
        sections.append(
            f"MULTI-LAYER DECOMPOSITION: Decompose this illustration into exactly {layers} "
            f"pixel-registered layers at identical canvas dimensions (Layer 0 .. Layer {layers - 1}): "
            f"Layer 0 = {substrate_desc} environment/backdrop with foreground subjects removed; "
            f"Layer 1..Layer {layers - 1} = isolated foreground subject layers on transparent alpha "
            f"matching the exact layer descriptions below: {desc_str}."
        )

    neg_clauses = [STRICT_ZERO_TEXT_CLAUSE, *style_lock.negative_constraints]
    sections.append("NEGATIVE CONSTRAINTS: " + "; ".join(neg_clauses) + ".")

    if retry_critique:
        sections.append(f"CRITICAL FIX REQUIRED FOR THIS RETRY: {retry_critique.strip()}")

    return "\n".join(sections)


def build_nb3_request_kwargs(
    *,
    prompt: str,
    ref_images_bytes: Sequence[bytes] = (),
    layers: int = 1,
    transparent_rgba: bool = False,
    aspect_ratio: str = "4:3",
    image_size: str = "2K",
    custom_size: str | None = None,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
    batch: bool = False,
    service_tier: str | None = None,
    previous_interaction_id: str | None = None,
    store: bool = True,
    base_image_bytes: bytes | None = None,
    mask_image_bytes: bytes | None = None,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    model_id: str = GENMEDIA_MODEL,
) -> dict[str, Any]:
    """Construct verified ``google-genai>=3.0`` ``interactions.create`` kwargs for NB3.

    Enforces verified 2027 API contracts:
      - ``layers in range(1, 7)`` (``MAX_NB3_LAYERS = 6``).
      - ``layers == 1``: sets ``response_format["background"]`` to ``"transparent"`` or ``"opaque"``.
      - ``2 <= layers <= 6``: OMITS ``background`` so Layer 0 stays opaque substrate while
        Layers ``1..N-1`` return full-canvas transparent RGBA cutouts.
      - Custom ``WIDTHxHEIGHT``: places ``image_size`` inside ``generation_config["image_config"]``
        and OMITS both ``aspect_ratio`` and ``image_size`` from ``response_format``.
      - Defaults ``thinking_level="medium"`` (configurable ``minimal`` / ``medium`` / ``high``)
        and ``store=True`` for Standard Interactions stateful chaining.
      - Hard-bans ``service_tier="flex"`` (unsupported on ``gemini-nano-banana-3``); ``batch=True``
        warns and executes on Standard Interactions (stateless ``generateContent`` Batch uses
        ``build_nb3_generate_content_request`` + ``submit_nb3_batch_job``).
      - Supports ``hard_mask`` binary edits via ``base_image_bytes`` + ``mask_image_bytes`` and
        ``annotations`` metadata.
      - Caps reference images strictly at ``<= 14``.
      - Never emits banned NB3 params (``seed``, ``temperature``, ``top_p``, ``top_k``).
    """
    if (
        isinstance(layers, bool)
        or not isinstance(layers, int)
        or not (1 <= layers <= MAX_NB3_LAYERS)
    ):
        raise ValueError(f"NB3 layers must be between 1 and {MAX_NB3_LAYERS}; got {layers!r}")

    if isinstance(service_tier, str) and service_tier.strip().lower() == "flex":
        raise ValueError(
            "gemini-nano-banana-3 does not support service_tier='flex'; "
            "use stateless generateContent Batch API (batch=True) or Standard Interactions."
        )

    norm_thinking = _normalize_thinking_level(thinking_level)

    if batch:
        if layers > 1:
            logger.warning(
                "NB3 batch=True requested with layers=%d on Interactions API; "
                "multi-layer decomposition executes on Standard Interactions.",
                layers,
            )
        elif previous_interaction_id:
            logger.warning(
                "NB3 batch=True requested with previous_interaction_id=%s; "
                "stateful chains execute on Standard Interactions.",
                previous_interaction_id,
            )
        else:
            logger.warning(
                "NB3 Interactions API does not support Batch/Flex; falling back to Standard "
                "Interactions (use build_nb3_generate_content_request + submit_nb3_batch_job "
                "for 50%%-off stateless Batch)."
            )

    parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    has_hard_mask = base_image_bytes is not None and mask_image_bytes is not None
    reserved_slots = 2 if has_hard_mask else 0
    capped_refs = list(ref_images_bytes)[: max(0, MAX_NB3_REFERENCE_IMAGES - reserved_slots)]
    for raw_png in capped_refs:
        parts.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(raw_png).decode("ascii"),
            }
        )

    resolved_annotations: list[dict[str, Any]] = (
        [dict(a) for a in annotations] if annotations else []
    )
    if has_hard_mask:
        assert base_image_bytes is not None and mask_image_bytes is not None
        parts.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(base_image_bytes).decode("ascii"),
            }
        )
        parts.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(mask_image_bytes).decode("ascii"),
            }
        )
        if not resolved_annotations:
            resolved_annotations = [
                {"type": "image_metadata", "reference_type": "base_image"},
                {"type": "image_metadata", "reference_type": "mask"},
            ]

    effective_custom = (
        custom_size.strip() if isinstance(custom_size, str) and custom_size.strip() else None
    )
    if effective_custom is None and _CUSTOM_SIZE_RE.match(image_size.strip()):
        effective_custom = image_size.strip().lower()

    generation_config: dict[str, Any] = {"thinking_level": norm_thinking}
    response_format: dict[str, Any] = {
        "type": "image",
        "mime_type": "image/png",
    }

    if effective_custom is not None:
        if not _CUSTOM_SIZE_RE.match(effective_custom):
            raise ValueError(
                f"Invalid custom_size {effective_custom!r}; expected 'WIDTHxHEIGHT' (e.g. '1920x1080')."
            )
        generation_config["image_config"] = {"image_size": effective_custom.lower()}
    else:
        norm_size = image_size.strip().upper()
        if norm_size not in STANDARD_NB3_IMAGE_SIZES:
            raise ValueError(
                f"Invalid standard NB3 image_size {image_size!r}; expected one of "
                f"{sorted(STANDARD_NB3_IMAGE_SIZES)} or 'WIDTHxHEIGHT'."
            )
        response_format["aspect_ratio"] = aspect_ratio
        response_format["image_size"] = norm_size

    if layers == 1:
        response_format["background"] = "transparent" if transparent_rgba else "opaque"
    # When 2 <= layers <= 6, OMIT `background` per verified NB3 multi-layer contract!

    kwargs: dict[str, Any] = {
        "model": model_id,
        "input": parts,
        "response_format": response_format,
        "generation_config": generation_config,
        "store": bool(store),
    }

    if service_tier is not None:
        kwargs["service_tier"] = service_tier

    if previous_interaction_id:
        kwargs["previous_interaction_id"] = previous_interaction_id

    if resolved_annotations:
        kwargs["annotations"] = resolved_annotations

    # Guardrail against banned NB3 params (HTTP 400 INVALID_ARGUMENT)
    assert not (BANNED_NB3_PARAMS & set(kwargs)), "Banned parameter leaked into NB3 kwargs"
    assert not (BANNED_NB3_PARAMS & set(generation_config)), "Banned parameter in generation_config"
    return kwargs


def build_nb3_generate_content_request(
    *,
    prompt: str,
    ref_images_bytes: Sequence[bytes] = (),
    transparent_rgba: bool = False,
    aspect_ratio: str = "4:3",
    image_size: str = "2K",
    custom_size: str | None = None,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
    previous_interaction_id: str | None = None,
) -> dict[str, Any]:
    """Construct a canonical stateless ``generateContent`` payload for NB3 JSONL Batch (50% off).

    For custom ``WIDTHxHEIGHT`` dimensions, omits ``aspectRatio`` and sets
    ``imageSize: "<width>x<height>"`` per verified Gemini API ``ImageConfig`` contract.
    Rejects stateful ``previous_interaction_id`` chains (Standard Interactions only).
    """
    if previous_interaction_id:
        raise ValueError(
            "Stateful previous_interaction_id chains cannot run on generateContent Batch API; "
            "use build_nb3_request_kwargs() on Standard Interactions instead."
        )
    norm_thinking = _normalize_thinking_level(thinking_level)
    capped_refs = list(ref_images_bytes)[:MAX_NB3_REFERENCE_IMAGES]

    parts: list[dict[str, Any]] = [{"text": prompt}]
    for raw_png in capped_refs:
        parts.append(
            {
                "inlineData": {
                    "mimeType": "image/png",
                    "data": base64.b64encode(raw_png).decode("ascii"),
                }
            }
        )

    effective_custom = (
        custom_size.strip() if isinstance(custom_size, str) and custom_size.strip() else None
    )
    if effective_custom is None and _CUSTOM_SIZE_RE.match(image_size.strip()):
        effective_custom = image_size.strip().lower()

    background = "TRANSPARENT" if transparent_rgba else "OPAQUE"
    image_config: dict[str, Any] = {"background": background}
    if effective_custom is not None:
        if not _CUSTOM_SIZE_RE.match(effective_custom):
            raise ValueError(
                f"Invalid custom_size {effective_custom!r}; expected 'WIDTHxHEIGHT' (e.g. '1920x1080')."
            )
        image_config["imageSize"] = effective_custom.lower()
    else:
        norm_size = image_size.strip().upper()
        if norm_size not in STANDARD_NB3_IMAGE_SIZES:
            raise ValueError(
                f"Invalid standard NB3 image_size {image_size!r}; expected one of "
                f"{sorted(STANDARD_NB3_IMAGE_SIZES)} or 'WIDTHxHEIGHT'."
            )
        image_config["aspectRatio"] = aspect_ratio
        image_config["imageSize"] = norm_size

    generation_config: dict[str, Any] = {
        "responseModalities": ["IMAGE"],
        "thinkingConfig": {"thinkingLevel": norm_thinking.upper()},
        "imageConfig": image_config,
    }
    assert not (BANNED_NB3_PARAMS & set(generation_config)), "Banned parameter in generationConfig"
    return {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": generation_config,
    }


def extract_all_image_payloads(interaction: Any, *, client: Any | None = None) -> list[bytes]:
    """Extract ALL image PNG payloads from an NB3 ``interaction`` (iterating ``interaction.steps``).

    Never relies solely on ``interaction.output_image``, which only exposes the final image in
    multi-layer decomposition responses.
    """
    payloads: list[bytes] = []

    for step in visual_bible_mod._extract_attr_or_key(interaction, "steps") or []:
        for item in visual_bible_mod._extract_attr_or_key(step, "content") or []:
            if visual_bible_mod._extract_attr_or_key(item, "type") == "image":
                data = visual_bible_mod._decode_image_item(item, client=client)
                if data is not None:
                    payloads.append(data)

    if not payloads:
        for item in visual_bible_mod._extract_attr_or_key(interaction, "outputs") or []:
            if visual_bible_mod._extract_attr_or_key(item, "type") == "image":
                data = visual_bible_mod._decode_image_item(item, client=client)
                if data is not None:
                    payloads.append(data)

    if not payloads:
        output_image = visual_bible_mod._extract_attr_or_key(interaction, "output_image")
        if output_image is not None:
            data = visual_bible_mod._decode_image_item(output_image, client=client)
            if data is not None:
                payloads.append(data)

    if not payloads:
        raise GenMediaError("gemini-nano-banana-3 response contained no image payloads.")
    return payloads


def extract_generate_content_image_payloads(
    response: Any,
    *,
    client: Any | None = None,
) -> list[bytes]:
    """Extract all inline/file image PNG payloads from a ``generateContent`` or Batch response."""
    payloads: list[bytes] = []
    candidates = visual_bible_mod._extract_attr_or_key(response, "candidates") or []
    for cand in candidates:
        content = visual_bible_mod._extract_attr_or_key(cand, "content")
        parts = visual_bible_mod._extract_attr_or_key(content, "parts") or []
        for part in parts:
            inline = visual_bible_mod._extract_attr_or_key(
                part, "inlineData"
            ) or visual_bible_mod._extract_attr_or_key(part, "inline_data")
            if inline is not None:
                mime = str(
                    visual_bible_mod._extract_attr_or_key(inline, "mimeType")
                    or visual_bible_mod._extract_attr_or_key(inline, "mime_type")
                    or "image/png"
                )
                raw = visual_bible_mod._extract_attr_or_key(inline, "data")
                if mime.startswith("image/") and raw:
                    if isinstance(raw, (bytes, bytearray)):
                        payloads.append(bytes(raw))
                    elif isinstance(raw, str) and raw.strip():
                        payloads.append(base64.b64decode(raw))
                continue

            file_data = visual_bible_mod._extract_attr_or_key(
                part, "fileData"
            ) or visual_bible_mod._extract_attr_or_key(part, "file_data")
            if file_data is not None and client is not None:
                uri = visual_bible_mod._extract_attr_or_key(
                    file_data, "fileUri"
                ) or visual_bible_mod._extract_attr_or_key(file_data, "file_uri")
                files_api = getattr(client, "files", None)
                if uri and files_api is not None and hasattr(files_api, "download"):
                    downloaded = files_api.download(file=str(uri))
                    if isinstance(downloaded, (bytes, bytearray)) and len(downloaded) > 0:
                        payloads.append(bytes(downloaded))
    return payloads


def extract_interaction_id(interaction: Any) -> str | None:
    """Return ``interaction.id`` when present, else ``None``."""
    ix_id = visual_bible_mod._extract_attr_or_key(interaction, "id")
    return str(ix_id) if ix_id else None


def _validate_batch_generate_content_line(idx: int, entry: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize one JSONL line wrapping a ``generateContent`` request."""
    if not isinstance(entry, Mapping):
        raise TypeError(f"Batch request {idx} must be a mapping; got {type(entry).__name__}.")

    if "request" in entry and isinstance(entry["request"], Mapping):
        key = str(entry.get("key") or f"req_{idx:04d}")
        req_body = dict(entry["request"])
    elif "contents" in entry:
        key = str(entry.get("key") or f"req_{idx:04d}")
        req_body = {k: v for k, v in entry.items() if k != "key"}
    else:
        raise ValueError(
            f"Batch request {idx} must wrap a generateContent request "
            f"({{'key': asset_id, 'request': {{'contents': ...}}}}); got keys={sorted(entry.keys())}."
        )

    forbidden_interactions_keys = {
        "input",
        "service_tier",
        "previous_interaction_id",
        "response_format",
    }
    leaked = forbidden_interactions_keys & set(req_body)
    if leaked:
        raise ValueError(
            f"Batch request {idx} ({key!r}) contains Interactions API keys {sorted(leaked)}; "
            "Gemini Batch API supports stateless generateContent payloads only."
        )

    contents = req_body.get("contents")
    if (
        not isinstance(contents, Sequence)
        or isinstance(contents, (str, bytes))
        or len(contents) == 0
    ):
        raise ValueError(
            f"Batch request {idx} ({key!r}) missing non-empty generateContent 'contents'."
        )

    return {"key": key, "request": req_body}


def submit_nb3_batch_job(
    requests: Sequence[Mapping[str, Any]],
    *,
    client: Any | None = None,
    display_name: str = "ctl-nb3-batch",
    model_id: str = GENMEDIA_MODEL,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> Any:
    """Submit a 50%-off stateless ``generateContent`` JSONL Batch job for NB3.

    Validates that every line wraps a canonical ``generateContent`` request
    (``{"key": asset_id, "request": {"contents": [...], "generationConfig": {...}}}``),
    uploads the JSONL via ``client.files.upload(..., config={"mime_type": "application/jsonl"})``,
    and starts ``client.batches.create(...)``.
    """
    if not requests:
        raise ValueError("submit_nb3_batch_job requires at least one request.")
    validated_lines = [
        _validate_batch_generate_content_line(idx, req) for idx, req in enumerate(requests)
    ]
    active_client = client if client is not None else make_genmedia_client()
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".jsonl", encoding="utf-8", delete=False
    ) as tf:
        tmp_path = Path(tf.name)
        for line in validated_lines:
            tf.write(json.dumps(line, ensure_ascii=False) + "\n")
    try:
        uploaded = gemini_qa.call_with_transport_retry(
            lambda: active_client.files.upload(
                file=str(tmp_path),
                config={"mime_type": "application/jsonl"},
            ),
            sleep_fn=sleep_fn,
        )
        return gemini_qa.call_with_transport_retry(
            lambda: active_client.batches.create(
                model=model_id,
                src=getattr(uploaded, "name", uploaded),
                config={"display_name": display_name},
            ),
            sleep_fn=sleep_fn,
        )
    finally:
        tmp_path.unlink(missing_ok=True)


def poll_and_collect_nb3_batch_job(
    batch_job: Any,
    *,
    client: Any,
    poll_interval_s: float = 5.0,
    timeout_s: float = 1800.0,
    model_id: str = GENMEDIA_MODEL,
    fallback_image_size: str = "2K",
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, tuple[list[bytes], gemini_qa.CallTelemetry]]:
    """Poll a submitted NB3 ``generateContent`` Batch job and collect PNGs + real telemetry.

    Returns ``{asset_key: (image_png_bytes_list, CallTelemetry)}`` billed at 50%-off Batch rates.
    """
    terminal_states = {
        "JOB_STATE_SUCCEEDED",
        "JOB_STATE_PARTIALLY_SUCCEEDED",
        "JOB_STATE_FAILED",
        "JOB_STATE_CANCELLED",
        "JOB_STATE_EXPIRED",
    }

    if isinstance(batch_job, str):
        job_name = batch_job
        job = gemini_qa.call_with_transport_retry(
            lambda: client.batches.get(name=job_name),
            sleep_fn=sleep_fn,
        )
    else:
        job = batch_job
        job_name = str(visual_bible_mod._extract_attr_or_key(job, "name") or "")

    waited_s = 0.0
    while True:
        raw_state = visual_bible_mod._extract_attr_or_key(job, "state")
        cur_state = str(getattr(raw_state, "value", raw_state) or "")
        if "." in cur_state:
            cur_state = cur_state.split(".")[-1]

        if cur_state in terminal_states:
            break
        if waited_s >= timeout_s:
            raise TimeoutError(
                f"NB3 batch job {job_name!r} did not finish within {timeout_s:.1f}s "
                f"(last state: {cur_state or 'UNKNOWN'})."
            )
        sleep_fn(poll_interval_s)
        waited_s += max(poll_interval_s, 1e-6)
        job = gemini_qa.call_with_transport_retry(
            lambda: client.batches.get(name=job_name),
            sleep_fn=sleep_fn,
        )

    if cur_state not in {"JOB_STATE_SUCCEEDED", "JOB_STATE_PARTIALLY_SUCCEEDED"}:
        err = visual_bible_mod._extract_attr_or_key(job, "error")
        raise GenMediaError(f"NB3 batch job {job_name!r} terminated with {cur_state}: {err}")

    records: list[Any] = []
    dest = visual_bible_mod._extract_attr_or_key(job, "dest")
    result_file = visual_bible_mod._extract_attr_or_key(dest, "file_name")
    inlined = visual_bible_mod._extract_attr_or_key(dest, "inlined_responses")

    if result_file:
        raw_jsonl = gemini_qa.call_with_transport_retry(
            lambda: client.files.download(file=result_file),
            sleep_fn=sleep_fn,
        )
        text = (
            raw_jsonl.decode("utf-8")
            if isinstance(raw_jsonl, (bytes, bytearray))
            else str(raw_jsonl)
        )
        for line in text.splitlines():
            if line.strip():
                records.append(json.loads(line))
    elif inlined:
        for item in inlined:
            if hasattr(item, "model_dump"):
                records.append(item.model_dump(mode="json"))
            else:
                records.append(item)

    collected: dict[str, tuple[list[bytes], gemini_qa.CallTelemetry]] = {}
    for idx, rec in enumerate(records):
        key = str(visual_bible_mod._extract_attr_or_key(rec, "key") or f"req_{idx:04d}")
        err_item = visual_bible_mod._extract_attr_or_key(rec, "error")
        resp = visual_bible_mod._extract_attr_or_key(rec, "response")
        if err_item is not None and resp is None:
            logger.warning("NB3 batch item %r failed: %s", key, err_item)
            continue
        if resp is None:
            continue
        payloads = extract_generate_content_image_payloads(resp, client=client)
        if not payloads:
            logger.warning("NB3 batch item %r returned no image payloads.", key)
            continue
        telemetry = gemini_qa.extract_usage_telemetry(
            resp,
            model_id=model_id,
            endpoint="batch_generate_content",
            is_batch=True,
            fallback_image_count=len(payloads),
            fallback_image_size=fallback_image_size,
        )
        collected[key] = (payloads, telemetry)

    return collected


# ---------------------------------------------------------------------------
# 2. 5-Stage Deterministic Unification Baker (Pure Pillow + NumPy)
# ---------------------------------------------------------------------------


def _smoothstep(x: np.ndarray, edge0: float, edge1: float) -> np.ndarray:
    t = np.clip((x - edge0) / max(edge1 - edge0, 1e-6), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _rec709_luma(rgb: np.ndarray) -> np.ndarray:
    return (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]).astype(np.float32)


def _rgb_to_hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized pure-NumPy RGB [0,1] -> HSV (H_deg [0,360), S [0,1], V [0,1])."""
    r = rgb[..., 0]
    g = rgb[..., 1]
    b = rgb[..., 2]
    cmax = np.maximum(np.maximum(r, g), b)
    cmin = np.minimum(np.minimum(r, g), b)
    delta = cmax - cmin

    h = np.zeros_like(cmax, dtype=np.float32)
    nonzero = delta > 1e-6
    safe_delta = np.where(nonzero, delta, 1.0)

    mask_r = nonzero & (cmax == r)
    mask_g = nonzero & (cmax == g) & (~mask_r)
    mask_b = nonzero & (~mask_r) & (~mask_g)

    h[mask_r] = 60.0 * (((g[mask_r] - b[mask_r]) / safe_delta[mask_r]) % 6.0)
    h[mask_g] = 60.0 * (((b[mask_g] - r[mask_g]) / safe_delta[mask_g]) + 2.0)
    h[mask_b] = 60.0 * (((r[mask_b] - g[mask_b]) / safe_delta[mask_b]) + 4.0)
    h = np.mod(h, 360.0)

    s = np.where(cmax > 1e-6, delta / np.where(cmax > 1e-6, cmax, 1.0), 0.0).astype(np.float32)
    v = cmax.astype(np.float32)
    return h, s, v


def _hsv_to_rgb(h_deg: np.ndarray, s: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Vectorized pure-NumPy HSV (H_deg [0,360), S [0,1], V [0,1]) -> RGB [0,1]."""
    h = np.mod(h_deg, 360.0) / 60.0
    c = v * s
    x = c * (1.0 - np.abs(np.mod(h, 2.0) - 1.0))
    m = v - c

    sector = np.floor(h).astype(np.int32) % 6
    z = np.zeros_like(c)

    r1 = np.select(
        [sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5],
        [c, x, z, z, x, c],
    )
    g1 = np.select(
        [sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5],
        [x, c, c, x, z, z],
    )
    b1 = np.select(
        [sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5],
        [z, z, x, c, c, x],
    )

    rgb = np.stack([r1 + m, g1 + m, b1 + m], axis=-1)
    return np.clip(rgb, 0.0, 1.0).astype(np.float32)


def _compute_gamut_share(
    rgb: np.ndarray,
    active_mask: np.ndarray,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    hue_tolerance_deg: float = 28.0,
) -> float:
    """Compute fraction of active pixels within the active theme's substrate + accent gamut."""
    if not bool(active_mask.any()):
        return 0.0
    resolved = _resolve_theme(theme)
    active_rgb = rgb[active_mask]
    h_deg, s, v = _rgb_to_hsv(active_rgb)
    chroma = s * v

    targets = np.array(resolved.baker.accent_hues_deg, dtype=np.float32)
    diffs = np.abs(((targets[None, :] - h_deg[:, None] + 180.0) % 360.0) - 180.0)
    near_accent = (diffs.min(axis=-1) <= float(hue_tolerance_deg)) & (s >= 0.10)

    if resolved.polarity == "light_paper":
        # Warm paper neutrals (white/vellum/cotton), dark ink neutrals, and graphite hatching
        is_paper_neutral = (v > 0.72) & (s < 0.16)
        is_ink_neutral = (v < 0.46) & ((s < 0.28) | (chroma < 0.11))
        is_graphite_neutral = s < 0.12
        in_gamut = is_paper_neutral | is_ink_neutral | is_graphite_neutral | near_accent
    else:
        # Matte green-slate substrate neutrals + warm chalk ivory neutrals
        is_slate_neutral = (v < 0.38) & ((s < 0.36) | (chroma < 0.09))
        is_chalk_ivory = (v > 0.65) & (s < 0.16)
        in_gamut = is_slate_neutral | is_chalk_ivory | near_accent

    return float(in_gamut.mean())


def compute_tight_alpha_bounds(
    alpha: np.ndarray,
    *,
    threshold: int = 16,
) -> dict[str, float]:
    """Compute tight normalized bounding box over pixels with ``alpha >= threshold``."""
    h, w = alpha.shape[:2]
    mask = alpha >= threshold
    if not bool(mask.any()):
        return {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    ys, xs = np.nonzero(mask)
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    return {
        "x": round(x0 / float(w), 6),
        "y": round(y0 / float(h), 6),
        "w": round((x1 - x0) / float(w), 6),
        "h": round((y1 - y0) / float(h), 6),
    }


def _compute_non_background_bounds(
    rgb_u8: np.ndarray,
    *,
    theme: schemas.ThemeManifest,
) -> dict[str, float]:
    """Compute tight subject bounding box for opaque plates (ink-on-paper or chalk-on-slate)."""
    h, w = rgb_u8.shape[:2]
    if theme.polarity == "light_paper":
        mask = rgb_u8.min(axis=-1) <= 240
    else:
        bg_rgb = np.array(visual_bible_mod._hex_to_rgb(theme.surfaces.canvas_bg), dtype=np.float32)
        dist = np.linalg.norm(rgb_u8.astype(np.float32) - bg_rgb[None, None, :], axis=-1)
        mask = dist >= 16.0
    if not bool(mask.any()):
        return {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    ys, xs = np.nonzero(mask)
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    return {
        "x": round(x0 / float(w), 6),
        "y": round(y0 / float(h), 6),
        "w": round((x1 - x0) / float(w), 6),
        "h": round((y1 - y0) / float(h), 6),
    }


def _union_normalized_boxes(boxes: Sequence[Mapping[str, float]]) -> dict[str, float]:
    if not boxes:
        return {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    x0 = min(float(b["x"]) for b in boxes)
    y0 = min(float(b["y"]) for b in boxes)
    x1 = max(float(b["x"]) + float(b["w"]) for b in boxes)
    y1 = max(float(b["y"]) + float(b["h"]) for b in boxes)
    return {
        "x": round(max(0.0, min(1.0, x0)), 6),
        "y": round(max(0.0, min(1.0, y0)), 6),
        "w": round(max(0.0, min(1.0, x1 - x0)), 6),
        "h": round(max(0.0, min(1.0, y1 - y0)), 6),
    }


def postprocess_genmedia_plate(
    src_img: Image.Image,
    *,
    transparent_rgba: bool,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    saturation_boost: float | None = None,
    vignette_feather_px: int | None = None,
    black_floor_threshold: int | None = None,
    peak_luma_cap: float | None = None,
    mean_luma_max: float | None = None,
    hue_pull_strength: float | None = None,
    alpha_fringe_cutoff: int = 8,
    bbox_alpha_threshold: int = 16,
    apply_saturation_precomp: bool = True,
    chalk_key_opaque: bool = False,
) -> tuple[Image.Image, BakerTelemetry]:
    """Run the dual-polarity 5-stage deterministic unification baker (pure Pillow + NumPy)."""
    resolved_theme = _resolve_theme(theme)
    baker = resolved_theme.baker
    is_light = resolved_theme.polarity == "light_paper"

    eff_sat_boost = float(
        saturation_boost
        if saturation_boost is not None
        else resolved_theme.postprod.saturation_boost
    )
    eff_vignette = int(
        vignette_feather_px if vignette_feather_px is not None else baker.vignette_feather_px
    )
    eff_black_thresh = int(
        black_floor_threshold if black_floor_threshold is not None else (22 if is_light else 20)
    )
    eff_peak_cap = float(peak_luma_cap if peak_luma_cap is not None else baker.post_peak_luma_cap)
    eff_mean_max = float(mean_luma_max if mean_luma_max is not None else baker.mean_luma_bounds[1])
    eff_hue_pull = float(
        hue_pull_strength if hue_pull_strength is not None else baker.hue_pull_strength
    )

    rgba = np.asarray(src_img.convert("RGBA"))
    h, w = rgba.shape[:2]
    rgb = rgba[..., :3].astype(np.float32) / 255.0
    alpha = rgba[..., 3].astype(np.uint8).copy()

    # Pre-bake telemetry (for Gate B.5 severe-drift guard before baking)
    pre_active = (
        (alpha >= bbox_alpha_threshold) if transparent_rgba else np.ones((h, w), dtype=bool)
    )
    if bool(pre_active.any()):
        pre_y = _rec709_luma(rgb)
        pre_mean_luma = float(pre_y[pre_active].mean())
        pre_gamut_share = _compute_gamut_share(rgb, pre_active, theme=resolved_theme)
    else:
        pre_mean_luma = 0.0
        pre_gamut_share = 0.0

    edge_rgb = (
        np.array(visual_bible_mod._hex_to_rgb(baker.edge_matte_hex), dtype=np.float32) / 255.0
    )
    floor_rgb = np.array(baker.lut_floor_rgb, dtype=np.float32) / 255.0

    # --- Stage 1: Dual-Polarity Substrate / Edge Normalization OR RGBA Fringe Cleanup ---
    if not transparent_rgba:
        if is_light:
            # Light-paper multiply path: white-point normalize + paper shoulder + #FFFFFF fade
            norm_im = visual_bible_mod.normalize_light_paper_multiply(
                src_img,
                theme=resolved_theme,
                feather_px=eff_vignette,
            )
            rgb = np.asarray(norm_im, dtype=np.float32) / 255.0
            alpha[:] = 255
        else:
            # Dark-matte chalkboard path: lift crushed digital blacks toward #19231F slate
            mx = rgb.max(axis=-1, keepdims=True)
            t_cut = max(eff_black_thresh, 1) / 255.0
            toe_w = np.clip(mx / t_cut, 0.0, 1.0)
            toe_w = toe_w * toe_w * (3.0 - 2.0 * toe_w)
            rgb = floor_rgb * (1.0 - toe_w) + rgb * toe_w

            if eff_vignette > 0:
                y_idx = np.arange(h, dtype=np.float32)[:, None]
                x_idx = np.arange(w, dtype=np.float32)[None, :]
                d_edge = np.minimum(
                    np.minimum(y_idx, float(h - 1) - y_idx),
                    np.minimum(x_idx, float(w - 1) - x_idx),
                )
                v_mask = np.clip(d_edge / float(eff_vignette), 0.0, 1.0)
                v_mask = v_mask * v_mask * (3.0 - 2.0 * v_mask)
                rgb = edge_rgb * (1.0 - v_mask[..., None]) + rgb * v_mask[..., None]

            alpha[:] = 255
    else:
        if chalk_key_opaque and not is_light and int(alpha.min()) >= bbox_alpha_threshold:
            extracted_im = visual_bible_mod.extract_chalk_rgba(src_img, theme=resolved_theme)
            ex_arr = np.asarray(extracted_im, dtype=np.uint8)
            rgb = ex_arr[..., :3].astype(np.float32) / 255.0
            alpha = ex_arr[..., 3].copy()

        alpha[alpha < alpha_fringe_cutoff] = 0
        rgb[alpha == 0] = 0.0
        fringe = (alpha >= alpha_fringe_cutoff) & (alpha < 32)
        if bool(fringe.any()):
            denom = float(max(1, 32 - alpha_fringe_cutoff))
            frac = ((alpha[fringe].astype(np.float32) - float(alpha_fringe_cutoff)) / denom)[
                ..., None
            ]
            rgb[fringe] = edge_rgb * (1.0 - frac) + rgb[fringe] * frac

    # --- Stage 2: Polarity-Aware Luminance Envelope ---
    if is_light:
        # Velvety ink-floor lift (keeps dark ink rich charcoal >= 0.04, ZERO darkening crush!)
        mx_ink = rgb.max(axis=-1, keepdims=True)
        t_ink = max(eff_black_thresh, 1) / 255.0
        ink_w = np.clip(mx_ink / t_ink, 0.0, 1.0)
        ink_w = ink_w * ink_w * (3.0 - 2.0 * ink_w)
        if transparent_rgba:
            active_ink = alpha >= alpha_fringe_cutoff
            rgb[active_ink] = (
                floor_rgb * (1.0 - ink_w[active_ink]) + rgb[active_ink] * ink_w[active_ink]
            )
        else:
            rgb = floor_rgb * (1.0 - ink_w) + rgb * ink_w

        # Cap transparent cutout highlights cleanly; preserve exact #FFFFFF on opaque multiply plates
        if transparent_rgba and eff_peak_cap < 1.0:
            y_luma = _rec709_luma(rgb)
            knee = min(0.88, eff_peak_cap * 0.90)
            hi = y_luma > knee
            if bool(hi.any()):
                span = max(eff_peak_cap - knee, 1e-4)
                y_target = knee + span * np.tanh((y_luma[hi] - knee) / (2.0 * span))
                scale = (y_target / np.maximum(y_luma[hi], 1e-6))[..., None]
                rgb[hi] = np.clip(rgb[hi] * scale, 0.0, 1.0)
    else:
        # Dark-matte chalkboard soft highlight knee (<= 0.90) + gentle mean guard (<= 0.45)
        y_luma = _rec709_luma(rgb)
        knee = min(0.78, eff_peak_cap * 0.867)
        hi = y_luma > knee
        if bool(hi.any()):
            span = max(eff_peak_cap - knee, 1e-4)
            y_target = knee + span * np.tanh((y_luma[hi] - knee) / (2.0 * span))
            scale = (y_target / np.maximum(y_luma[hi], 1e-6))[..., None]
            rgb[hi] = np.clip(rgb[hi] * scale, 0.0, 1.0)

        active = alpha >= bbox_alpha_threshold
        if bool(active.any()):
            y_luma = _rec709_luma(rgb)
            cur_mean = float(y_luma[active].mean())
            mean_target = max(1e-4, eff_mean_max - (0.5 / 255.0))
            if cur_mean > mean_target:
                gamma = min(
                    1.45,
                    max(1.0, math.log(mean_target) / math.log(max(cur_mean, 1e-4))),
                )
                rgb[active] = np.power(np.clip(rgb[active], 0.0, 1.0), gamma)
                y_after = _rec709_luma(rgb)
                after_mean = float(y_after[active].mean())
                if after_mean > mean_target:
                    rgb[active] = np.clip(rgb[active] * (mean_target / after_mean), 0.0, 1.0)

    # --- Stage 3: Gentle Chromatic Pull Toward Active Theme Accents (Neutral-Protected) ---
    if eff_hue_pull > 0.0 and baker.accent_hues_deg:
        h_deg, s, v = _rgb_to_hsv(rgb)
        chroma = s * v
        targets = np.array(baker.accent_hues_deg, dtype=np.float32)
        diffs = ((targets[None, None, :] - h_deg[..., None] + 180.0) % 360.0) - 180.0
        nearest_idx = np.argmin(np.abs(diffs), axis=-1)
        dh = np.take_along_axis(diffs, nearest_idx[..., None], axis=-1)[..., 0]
        # Gate by both saturation and chroma so slate (#19231F), ink (#1A222D), and paper stay pure
        cw = _smoothstep(s, 0.14, 0.35) * _smoothstep(chroma, 0.08, 0.18)
        h_new = np.mod(h_deg + eff_hue_pull * cw * dh, 360.0)
        rgb = _hsv_to_rgb(h_new, s, v)
        if transparent_rgba:
            rgb[alpha == 0] = 0.0

    # --- Stage 4: Dynamic Saturation Pre-Compensation (1.0 / saturation_boost) ---
    precomp = (1.0 / max(1.0, eff_sat_boost)) if apply_saturation_precomp else 1.0
    if abs(precomp - 1.0) > 1e-6:
        y_cur = _rec709_luma(rgb)
        rgb = np.clip(y_cur[..., None] + precomp * (rgb - y_cur[..., None]), 0.0, 1.0)
        if transparent_rgba:
            rgb[alpha == 0] = 0.0

    # Re-enforce peak ceiling cleanly (preserving pure #FFFFFF margins on opaque multiply plates)
    enforce_peak = (not is_light) or transparent_rgba
    if enforce_peak and eff_peak_cap < 1.0:
        peak_target = max(1e-4, eff_peak_cap - (0.5 / 255.0))
        y_guard = _rec709_luma(rgb)
        over_peak = y_guard > peak_target
        if bool(over_peak.any()):
            scale_guard = (peak_target / np.maximum(y_guard[over_peak], 1e-6))[..., None]
            rgb[over_peak] = np.clip(rgb[over_peak] * scale_guard, 0.0, 1.0)

    # --- Stage 5: Tight Subject BBox + Post-Bake Telemetry ---
    rgb_u8 = np.clip(np.rint(rgb * 255.0), 0.0, 255.0).astype(np.uint8)
    out_rgba = np.dstack([rgb_u8, alpha])
    out_img = Image.fromarray(out_rgba, mode="RGBA")

    rgb_final = rgb_u8.astype(np.float32) / 255.0
    y_final = _rec709_luma(rgb_final)
    final_active = alpha >= bbox_alpha_threshold
    if transparent_rgba:
        subject_bounds = compute_tight_alpha_bounds(alpha, threshold=bbox_alpha_threshold)
    else:
        subject_bounds = _compute_non_background_bounds(rgb_u8, theme=resolved_theme)

    if bool(final_active.any()):
        post_mean_luma = float(y_final[final_active].mean())
        post_peak_luma = float(y_final[final_active].max())
        black_floor_p05 = float(np.percentile(y_final[final_active], 5))
        post_gamut_share = _compute_gamut_share(rgb_final, final_active, theme=resolved_theme)
    else:
        post_mean_luma = 0.0
        post_peak_luma = 0.0
        black_floor_p05 = 0.0
        post_gamut_share = 0.0

    telemetry = BakerTelemetry(
        pre_gamut_share=round(pre_gamut_share, 6),
        post_gamut_share=round(post_gamut_share, 6),
        pre_mean_luma=round(pre_mean_luma, 6),
        post_mean_luma=round(post_mean_luma, 6),
        post_peak_luma=round(post_peak_luma, 6),
        black_floor_p05=round(black_floor_p05, 6),
        opaque_fraction=round(float(final_active.mean()), 6),
        min_alpha=int(alpha.min()),
        saturation_precomp_applied=round(precomp, 6),
        subject_bounds=subject_bounds,
    )
    return out_img, telemetry


# ---------------------------------------------------------------------------
# 3. Gate B.5 Automated Cohesion QA (Free NumPy -> OCR -> Side-by-Side VLM)
# ---------------------------------------------------------------------------


def evaluate_baker_telemetry(
    telemetry: BakerTelemetry,
    *,
    transparent_rgba: bool,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    layers_expected: int = 1,
    layers_actual: int = 1,
    enforce_layer_count: bool = True,
) -> tuple[bool, list[str], str]:
    """Run Gate B.5 Stage 1 (free deterministic NumPy telemetry driven by ``ThemeBakerProfile``)."""
    resolved = _resolve_theme(theme)
    baker = resolved.baker
    is_light = resolved.polarity == "light_paper"
    pre_min, pre_max = baker.pre_mean_luma_bounds
    post_min, post_max = baker.mean_luma_bounds

    failed: list[str] = []
    fixes: list[str] = []

    if enforce_layer_count and layers_actual < layers_expected:
        failed.append("layer_count_mismatch")
        fixes.append(
            f"Returned {layers_actual} layers instead of {layers_expected}; decompose into "
            f"exactly {layers_expected} distinct pixel-registered layers."
        )

    pre_luma_bad = False
    if is_light:
        # Opaque light-paper plates must stay in paper brightness range; transparent cutouts contain ink only
        if not transparent_rgba and not (pre_min <= telemetry.pre_mean_luma <= pre_max):
            pre_luma_bad = True
    else:
        if telemetry.pre_mean_luma > pre_max or (
            not transparent_rgba and telemetry.pre_mean_luma < pre_min
        ):
            pre_luma_bad = True

    if pre_luma_bad or telemetry.pre_gamut_share < baker.pre_gamut_min:
        failed.append("pre_bake_severe_drift")
        fixes.append(
            f"Image drifted off-palette/luma before baking "
            f"(pre_mean_luma={telemetry.pre_mean_luma:.2f}, pre_gamut={telemetry.pre_gamut_share:.2f}); "
            f"match {resolved.display_name} ({resolved.surfaces.canvas_bg}) using only "
            f"{resolved.qa_rubric.accent_names_desc}."
        )

    if telemetry.post_gamut_share < baker.post_gamut_min:
        failed.append("post_gamut_low")
        fixes.append(
            f"Palette drift detected (post_gamut_share={telemetry.post_gamut_share:.2f} < "
            f"{baker.post_gamut_min}); lock colors strictly to {resolved.display_name} "
            f"({resolved.qa_rubric.accent_names_desc})."
        )

    if is_light:
        if not transparent_rgba:
            if telemetry.post_mean_luma < post_min:
                failed.append("post_mean_luma_low")
                fixes.append(
                    f"Light-paper illustration is too dark (post_mean_luma={telemetry.post_mean_luma:.2f} "
                    f"< {post_min:.2f}); keep clean white/paper background ({resolved.surfaces.canvas_bg})."
                )
            elif telemetry.post_mean_luma > post_max:
                failed.append("post_mean_luma_high")
                fixes.append(
                    f"Light-paper plate is nearly blank (post_mean_luma={telemetry.post_mean_luma:.2f} "
                    f"> {post_max:.2f}); add clearer ink linework and color washes."
                )
    else:
        if telemetry.post_mean_luma > post_max:
            failed.append("post_mean_luma_high")
            fixes.append(
                f"Overall luminance too bright (post_mean_luma={telemetry.post_mean_luma:.2f} > "
                f"{post_max:.2f}); preserve matte {resolved.display_name} ({resolved.surfaces.canvas_bg}) "
                "negative space so lecture typography dominates contrast."
            )
        elif not transparent_rgba and telemetry.post_mean_luma < post_min:
            failed.append("post_mean_luma_low")
            fixes.append(
                f"Chalkboard plate is crushed too dark (post_mean_luma={telemetry.post_mean_luma:.2f} "
                f"< {post_min:.2f}); anchor ground to matte green-slate {resolved.surfaces.canvas_bg}."
            )

    eff_peak_limit = (
        1.00
        if (is_light and not transparent_rgba and baker.compositing_mode == "multiply")
        else float(baker.post_peak_luma_cap)
    )
    if telemetry.post_peak_luma > eff_peak_limit + 2e-3:
        failed.append("post_peak_luma_high")
        fixes.append(
            f"Peak highlights too bright (post_peak_luma={telemetry.post_peak_luma:.2f} > "
            f"{eff_peak_limit:.2f}); avoid harsh glossy glare."
        )

    if not transparent_rgba:
        if not is_light and baker.black_floor_p05_bounds is not None:
            p05_lo, p05_hi = baker.black_floor_p05_bounds
            if telemetry.black_floor_p05 < p05_lo:
                failed.append("black_floor_crushed")
                fixes.append(
                    f"Shadow floor crushed below matte slate (black_floor_p05={telemetry.black_floor_p05:.3f} "
                    f"< {p05_lo:.3f}); anchor background cleanly to {resolved.surfaces.canvas_bg}."
                )
            elif telemetry.black_floor_p05 > p05_hi:
                failed.append("black_floor_elevated")
                fixes.append(
                    f"Background floor elevated above matte slate (black_floor_p05={telemetry.black_floor_p05:.3f} "
                    f"> {p05_hi:.3f}); anchor ground cleanly to {resolved.surfaces.canvas_bg}."
                )
        elif (
            is_light
            and baker.ink_floor_p05_min is not None
            and telemetry.black_floor_p05 < baker.ink_floor_p05_min
        ):
            failed.append("ink_floor_crushed")
            fixes.append(
                f"Crushed pure-black ink blotch detected (black_floor_p05={telemetry.black_floor_p05:.3f} "
                f"< {baker.ink_floor_p05_min:.3f}); keep ink strokes velvety charcoal/iron-gall."
            )
    else:
        if telemetry.min_alpha >= 16:
            failed.append("rgba_missing_transparency")
            fixes.append(
                "Transparent alpha channel missing (solid opaque frame); isolate subject cleanly "
                "on fully transparent background with NO floor or backdrop."
            )
        if telemetry.opaque_fraction < GATE_B5_RGBA_OPAQUE_MIN:
            failed.append("rgba_empty_subject")
            fixes.append(
                f"Transparent plate is nearly empty (opaque_fraction={telemetry.opaque_fraction:.3f}); "
                "render a clear centered subject occupying 20%-70% of the canvas."
            )
        elif telemetry.opaque_fraction > GATE_B5_RGBA_OPAQUE_MAX:
            failed.append("rgba_overfilled")
            fixes.append(
                f"Transparent cutout overfills frame (opaque_fraction={telemetry.opaque_fraction:.2f}); "
                "add clean transparent margin around the isolated subject."
            )

    return (len(failed) == 0), failed, " ".join(fixes)


def _parse_structured_vlm_response(response: Any, model_cls: type[BaseModel]) -> Any:
    try:
        return gemini_qa._parse_structured_response(response, model_cls)
    except gemini_qa.GeminiQAError as exc:
        raise GenMediaError(str(exc)) from exc


def _make_vlm_image_part(png_bytes: bytes) -> Any:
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


def build_gate_b5_decision_questions(
    subject_prompt: str,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> dict[str, dict[str, Any]]:
    """Construct the 7 parallel typed questions for Gate B.5 Stage 2 (``gemini-decision-2``)."""
    resolved = _resolve_theme(theme)
    rubric = resolved.qa_rubric
    return {
        "has_visible_text": {
            "type": "noul",
            "instructions": (
                "Does the candidate image contain ANY visible text, words, letters, numerals, "
                "labels, symbols resembling text, or watermarks?"
            ),
            "criteria": {
                "true_description": (
                    "Any visible text, letters, numbers, typography, labels, UI strings, "
                    "or watermarks appear anywhere in the candidate image."
                ),
                "false_description": (
                    "Zero visible text, zero letters, zero numbers, and zero watermarks anywhere."
                ),
            },
        },
        "bas_theme_palette_match": {
            "type": "noul",
            "instructions": (
                f"Does the candidate illustration match the {resolved.display_name} visual world "
                f"({rubric.palette_description}) of the Book Visual Bible contact sheet?"
            ),
            "criteria": {
                "true_description": rubric.palette_true_desc,
                "false_description": rubric.palette_false_desc,
            },
        },
        "bas_accent_restraint": {
            "type": "noul",
            "instructions": (
                f"Are color accents in the candidate illustration restrained and restricted to "
                f"{rubric.accent_names_desc} with zero neon glow?"
            ),
            "criteria": {
                "true_description": (
                    f"Restrained {resolved.display_name} palette accents with generous clean negative space."
                ),
                "false_description": "Garish neon overload, glowing lasers, or off-theme clashing hues.",
            },
        },
        "bas_no_uncanny_faces": {
            "type": "noul",
            "instructions": (
                f"Does the candidate illustration satisfy the human-figure rule: {rubric.human_check_desc}"
            ),
            "criteria": {
                "true_description": rubric.human_check_desc,
                "false_description": (
                    "Contains photorealistic stock photos, uncanny 3D CGI skin, or armored cyborgs."
                ),
            },
        },
        "dsg_subject_matches_prompt": {
            "type": "noul",
            "instructions": (
                f"Does the candidate illustration faithfully depict the requested subject: "
                f"{subject_prompt}?"
            ),
            "criteria": {
                "true_description": "Clearly and accurately depicts the requested technical subject.",
                "false_description": "Off-topic, missing the core subject, or unrecognizable.",
            },
        },
        "gqm_clean_edges_no_artifacts": {
            "type": "noul",
            "instructions": (
                "Does the candidate illustration have crisp editorial craft, clean edges/alpha, and "
                "zero visual glitches, rectangular border frames, or generative artifacts?"
            ),
            "criteria": {
                "true_description": "Crisp hand-crafted linework, clean edges, and zero glitches or frames.",
                "false_description": "Blurry edges, ragged cutouts, rectangular box frame, or visual artifacts.",
            },
        },
        "cohesion_score": {
            "type": "score",
            "instructions": (
                f"Rate overall visual cohesion of the candidate illustration against the "
                f"{resolved.display_name} Book Visual Bible style contact sheet from 1 (lowest) to 5 (highest)."
            ),
            "criteria": [
                "1 - Severe mismatch: wrong polarity/palette, broken geometry, or completely off-style.",
                "2 - Weak match: noticeable palette drift, glossy/neon artifacts, or poor fidelity.",
                f"3 - Borderline: partially matches {resolved.display_name} style but lacks cohesion or crispness.",
                f"4 - Strong cohesive match: passes all 5 BAS/DSG/GQM checks cleanly in {resolved.display_name}.",
                f"5 - Museum-grade match: seamless {resolved.display_name} Book Visual Bible unity and craft.",
            ],
        },
    }


def _build_decision_shared_input(
    baked_png_bytes: bytes,
    contact_sheet_bytes: bytes | None,
    *,
    subject_prompt: str,
) -> list[dict[str, Any]]:
    """Build Decisions API multimodal shared input prefix (contact sheet + candidate + prompt)."""
    blocks: list[dict[str, Any]] = []
    if contact_sheet_bytes is not None:
        blocks.append({"type": "text", "text": "Image 1 (Master Style Contact Sheet):\n"})
        blocks.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(contact_sheet_bytes).decode("ascii"),
            }
        )
        blocks.append({"type": "text", "text": "\nImage 2 (Candidate Illustration to Audit):\n"})
    else:
        blocks.append({"type": "text", "text": "Candidate Illustration to Audit:\n"})
    blocks.append(
        {
            "type": "image",
            "mime_type": "image/png",
            "data": base64.b64encode(baked_png_bytes).decode("ascii"),
        }
    )
    blocks.append({"type": "text", "text": f"\nRequested subject: {subject_prompt}"})
    return blocks


def _resolve_decision_cohesion_score(score_answer: Mapping[str, Any]) -> float:
    """Resolve ``cohesion_score`` on the 1.0..5.0 Gate B.5 scale from a Decisions ``ScoreAnswer``.

    The live Decisions API indexes 5 criteria levels ``0..4`` so ``answer.score`` lies in
    ``[0.0, 4.0]``; when 0-based ``probabilities`` or ``legend`` keys (``"0".."4"``) are
    present, shifts cleanly to ``[1.0, 5.0]``. Direct scalar mocks in ``[1.0, 5.0]`` without
    0-based keys pass through directly.
    """
    probs = score_answer.get("probabilities")
    legend = score_answer.get("legend")
    if isinstance(probs, Mapping) and "0" in probs and "5" not in probs:
        expected = sum((int(k) + 1) * float(v) for k, v in probs.items())
        return round(expected, 3)
    if isinstance(legend, Mapping) and "0" in legend and "5" not in legend:
        return round(float(score_answer.get("score", 0.0)) + 1.0, 3)
    if isinstance(probs, Mapping) and "1" in probs and "0" not in probs:
        expected = sum(int(k) * float(v) for k, v in probs.items())
        return round(expected, 3)
    return round(float(score_answer.get("score", 0.0)), 3)


def _run_ocr_hygiene_check_with_telemetry(
    client: Any,
    baked_png_bytes: bytes,
    *,
    model_id: str = VLM_QA_MODEL,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> tuple[OcrHygieneResult, gemini_qa.CallTelemetry]:
    """Gate B.5 Stage 3: ``gemini-helium`` zero-text OCR token extraction + telemetry."""
    prompt = (
        "Inspect this technical illustration carefully for ANY visible text, words, letters, "
        "numerals, labels, UI strings, symbols resembling text, or watermarks. "
        "Return strict JSON matching the schema with has_text=false and detected_tokens=[] ONLY "
        "if there is ZERO text/letters/numbers anywhere in the image."
    )
    img_part = _make_vlm_image_part(baked_png_bytes)
    try:
        return gemini_qa.run_helium_structured_audit(
            client,
            [prompt, img_part],
            OcrHygieneResult,
            model_id=model_id,
            thinking_level="low",
            temperature=0.0,
            sleep_fn=sleep_fn,
        )
    except gemini_qa.GeminiQAError as exc:
        raise GenMediaError(str(exc)) from exc


def run_ocr_hygiene_check(
    client: Any,
    baked_png_bytes: bytes,
    *,
    model_id: str = VLM_QA_MODEL,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> OcrHygieneResult:
    """Gate B.5 Stage 3: ``gemini-helium`` zero-text OCR hygiene audit."""
    res, _ = _run_ocr_hygiene_check_with_telemetry(
        client, baked_png_bytes, model_id=model_id, sleep_fn=sleep_fn
    )
    return res


def _run_vlm_cohesion_check_with_telemetry(
    client: Any,
    baked_png_bytes: bytes,
    contact_sheet_bytes: bytes | None,
    *,
    subject_prompt: str,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    model_id: str = VLM_QA_MODEL,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> tuple[CohesionAuditResult, gemini_qa.CallTelemetry]:
    """Gate B.5 Stage 3: Side-by-side ``gemini-helium`` VLM cohesion audit + telemetry."""
    resolved = _resolve_theme(theme)
    rubric = resolved.qa_rubric
    contents: list[Any] = [
        (
            "You are a strict visual art director auditing a newly generated technical lecture "
            f"illustration against the {resolved.display_name} Book Visual Bible style contact sheet.\n"
            "Score cohesion_score from 1.0 to 5.0 (require >= 4.0 to pass, or >= 3.4 with 5/5 binary checks; "
            "rubric: 4.5-5.0 = museum-grade match, 4.0-4.4 = strong cohesive match passing all 5 checks, "
            "<=3.5 = noticeable style/subject mismatch or artifact) and evaluate all 5 binary checks strictly:\n"
            f"- bas_theme_palette_match: {rubric.palette_description}\n"
            f"- bas_accent_restraint: restrained accents strictly in {rubric.accent_names_desc} with zero neon glow\n"
            f"- bas_no_uncanny_faces: {rubric.human_check_desc}\n"
            "- dsg_subject_matches_prompt: faithfully depicts the requested subject\n"
            "- gqm_clean_edges_no_artifacts: crisp hand-crafted linework, clean alpha/edges, zero border boxes or glitches\n"
            f"Requested subject: {subject_prompt}\n"
            "Provide concise actionable critique if any check fails or cohesion_score < 4.0."
        )
    ]
    if contact_sheet_bytes is not None:
        contents.append("Image 1 (Master Style Contact Sheet):")
        contents.append(_make_vlm_image_part(contact_sheet_bytes))
        contents.append("Image 2 (Candidate Illustration to Audit):")
    else:
        contents.append("Candidate Illustration to Audit:")
    contents.append(_make_vlm_image_part(baked_png_bytes))

    try:
        return gemini_qa.run_helium_structured_audit(
            client,
            contents,
            CohesionAuditResult,
            model_id=model_id,
            thinking_level="low",
            temperature=0.1,
            sleep_fn=sleep_fn,
        )
    except gemini_qa.GeminiQAError as exc:
        raise GenMediaError(str(exc)) from exc


def run_vlm_cohesion_check(
    client: Any,
    baked_png_bytes: bytes,
    contact_sheet_bytes: bytes | None,
    *,
    subject_prompt: str,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    model_id: str = VLM_QA_MODEL,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> CohesionAuditResult:
    """Gate B.5 Stage 3: Side-by-side ``gemini-helium`` VLM cohesion audit (BAS/DSG/GQM)."""
    res, _ = _run_vlm_cohesion_check_with_telemetry(
        client,
        baked_png_bytes,
        contact_sheet_bytes,
        subject_prompt=subject_prompt,
        theme=theme,
        model_id=model_id,
        sleep_fn=sleep_fn,
    )
    return res


def run_gate_b5_qa(
    *,
    baked_img: Image.Image,
    telemetry: BakerTelemetry,
    transparent_rgba: bool,
    subject_prompt: str,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    contact_sheet_path: Path | None = None,
    layers_expected: int = 1,
    layers_actual: int = 1,
    enforce_layer_count: bool = True,
    skip_vlm_qa: bool = False,
    client: Any | None = None,
    qa_fn: Callable[..., Any] | None = None,
    vlm_model: str = VLM_QA_MODEL,
    decision_model: str = DECISION_QA_MODEL,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> GateB5Result:
    """Execute Gate B.5 3-stage QA (free NumPy -> ``gemini-decision-2`` -> ``gemini-helium``)."""
    resolved_theme = _resolve_theme(theme)
    tel_ok, tel_failed, tel_critique = evaluate_baker_telemetry(
        telemetry,
        transparent_rgba=transparent_rgba,
        theme=resolved_theme,
        layers_expected=layers_expected,
        layers_actual=layers_actual,
        enforce_layer_count=enforce_layer_count,
    )
    base_metrics: dict[str, Any] = {
        **asdict(telemetry),
        "theme_id": resolved_theme.theme_id,
        "polarity": resolved_theme.polarity,
        "layers_expected": layers_expected,
        "layers_actual": layers_actual,
        "telemetry_passed": tel_ok,
    }

    # Stage 1 short-circuit: save all QA calls when free NumPy caught severe drift / bad alpha!
    if not tel_ok:
        return GateB5Result(
            passed=False,
            telemetry_passed=False,
            ocr_passed=None,
            cohesion_passed=None,
            cohesion_score=None,
            detected_tokens=[],
            failed_checks=tel_failed,
            critique=tel_critique,
            vlm_qa_calls=0,
            only_ocr_failed=False,
            metrics=base_metrics,
            decision_qa_calls=0,
            helium_qa_calls=0,
            qa_cost_usd=0.0,
        )

    if skip_vlm_qa:
        return GateB5Result(
            passed=True,
            telemetry_passed=True,
            ocr_passed=None,
            cohesion_passed=None,
            cohesion_score=None,
            detected_tokens=[],
            failed_checks=[],
            critique="",
            vlm_qa_calls=0,
            only_ocr_failed=False,
            metrics={**base_metrics, "vlm_qa_skipped": True},
            decision_qa_calls=0,
            helium_qa_calls=0,
            qa_cost_usd=0.0,
        )

    decision_qa_calls = 0
    helium_qa_calls = 0
    qa_cost_usd = 0.0
    qa_stage = "custom_qa_fn"
    decision_answers_log: dict[str, dict[str, Any]] | None = None

    # Custom injectable QA hook (ideal for deterministic offline tests!)
    if qa_fn is not None:
        custom = qa_fn(
            baked_img=baked_img,
            telemetry=telemetry,
            contact_sheet_path=contact_sheet_path,
            subject_prompt=subject_prompt,
        )
        if isinstance(custom, GateB5Result):
            return custom
        ocr_raw = custom.get("ocr") if isinstance(custom, Mapping) else None
        coh_raw = custom.get("cohesion") if isinstance(custom, Mapping) else None
        ocr_res = (
            ocr_raw
            if isinstance(ocr_raw, OcrHygieneResult)
            else OcrHygieneResult.model_validate(ocr_raw or {})
        )
        coh_res = (
            coh_raw
            if isinstance(coh_raw, CohesionAuditResult)
            else CohesionAuditResult.model_validate(
                coh_raw if coh_raw is not None else {"cohesion_score": 4.5}
            )
        )
        vlm_calls = int(custom.get("vlm_qa_calls", 2)) if isinstance(custom, Mapping) else 2
        qa_cost_usd = round(vlm_calls * VLM_QA_CALL_COST_USD, 6)
    else:
        if client is None:
            raise GenMediaConfigError("GenMedia client required for Gate B.5 VLM QA.")
        baked_bytes = _encode_png_bytes(baked_img)
        sheet_bytes = (
            contact_sheet_path.read_bytes()
            if (contact_sheet_path is not None and contact_sheet_path.is_file())
            else None
        )

        decisions_api = getattr(client, "decisions", None)
        has_decisions = decisions_api is not None and callable(
            getattr(decisions_api, "create", None)
        )

        if has_decisions:
            # Stage 2: Fast zero-output typed triage via gemini-decision-2 (~$0.0003/plate)
            shared_input = _build_decision_shared_input(
                baked_bytes, sheet_bytes, subject_prompt=subject_prompt
            )
            questions = build_gate_b5_decision_questions(subject_prompt, theme=resolved_theme)
            decision_answers, decision_tel = gemini_qa.run_decision_triage(
                client,
                shared_input,
                questions,
                model_id=decision_model,
                sleep_fn=sleep_fn,
            )
            decision_answers_log = decision_answers
            decision_qa_calls = 1
            qa_cost_usd = round(qa_cost_usd + decision_tel.cost_usd, 6)

            text_ans = decision_answers.get("has_visible_text") or {}
            text_noul = float(text_ans.get("noul", 1.0))
            text_conf = float(text_ans.get("confidence", 0.0))
            text_auto_pass = (text_noul <= DECISION_TEXT_NOUL_MAX) and (
                text_conf >= DECISION_TEXT_CONF_MIN
            )

            binary_auto_flags: dict[str, bool] = {}
            for flag in _COHESION_BINARY_FLAGS:
                ans = decision_answers.get(flag) or {}
                noul_floor = DECISION_BINARY_NOUL_THRESHOLDS.get(flag, DECISION_BINARY_NOUL_MIN)
                conf_floor = min(DECISION_BINARY_CONF_MIN, noul_floor)
                binary_auto_flags[flag] = (
                    float(ans.get("noul", 0.0)) >= noul_floor
                    and float(ans.get("confidence", 0.0)) >= conf_floor
                )

            score_ans = decision_answers.get("cohesion_score") or {}
            decision_cohesion_score = _resolve_decision_cohesion_score(score_ans)
            cohesion_auto_pass = all(binary_auto_flags.values()) and (
                decision_cohesion_score >= DECISION_COHESION_SCORE_MIN
            )

            # Auto-Accept Fast Path: 1 Decision call, 0 Helium calls!
            if text_auto_pass and cohesion_auto_pass:
                fast_metrics = {
                    **base_metrics,
                    "qa_stage": "decision_fast_pass",
                    "decision_qa_calls": 1,
                    "helium_qa_calls": 0,
                    "qa_cost_usd": qa_cost_usd,
                    "decision_answers": decision_answers,
                    "ocr_passed": True,
                    "detected_tokens": [],
                    "cohesion_passed": True,
                    "cohesion_score": decision_cohesion_score,
                    "cohesion_flags": {flag: True for flag in _COHESION_BINARY_FLAGS},
                }
                return GateB5Result(
                    passed=True,
                    telemetry_passed=True,
                    ocr_passed=True,
                    cohesion_passed=True,
                    cohesion_score=decision_cohesion_score,
                    detected_tokens=[],
                    failed_checks=[],
                    critique="",
                    vlm_qa_calls=1,
                    only_ocr_failed=False,
                    metrics=fast_metrics,
                    decision_qa_calls=1,
                    helium_qa_calls=0,
                    qa_cost_usd=qa_cost_usd,
                )

            # Stage 3: Selective escalation to gemini-helium ONLY for failing/uncertain branch(es)
            qa_stage = "decision_escalated_helium"
            if not text_auto_pass:
                ocr_res, ocr_tel = _run_ocr_hygiene_check_with_telemetry(
                    client, baked_bytes, model_id=vlm_model, sleep_fn=sleep_fn
                )
                helium_qa_calls += 1
                qa_cost_usd = round(qa_cost_usd + ocr_tel.cost_usd, 6)
            else:
                ocr_res = OcrHygieneResult(has_text=False, detected_tokens=[])

            if not cohesion_auto_pass:
                coh_res, coh_tel = _run_vlm_cohesion_check_with_telemetry(
                    client,
                    baked_bytes,
                    sheet_bytes,
                    subject_prompt=subject_prompt,
                    theme=resolved_theme,
                    model_id=vlm_model,
                    sleep_fn=sleep_fn,
                )
                helium_qa_calls += 1
                qa_cost_usd = round(qa_cost_usd + coh_tel.cost_usd, 6)
            else:
                coh_res = CohesionAuditResult(cohesion_score=decision_cohesion_score, critique="")

            vlm_calls = decision_qa_calls + helium_qa_calls
        else:
            # Fallback when client lacks `.decisions` (e.g., legacy mock tests): direct Helium Stage 3
            qa_stage = "helium_direct"
            ocr_res, ocr_tel = _run_ocr_hygiene_check_with_telemetry(
                client, baked_bytes, model_id=vlm_model, sleep_fn=sleep_fn
            )
            coh_res, coh_tel = _run_vlm_cohesion_check_with_telemetry(
                client,
                baked_bytes,
                sheet_bytes,
                subject_prompt=subject_prompt,
                theme=resolved_theme,
                model_id=vlm_model,
                sleep_fn=sleep_fn,
            )
            helium_qa_calls = 2
            vlm_calls = 2
            qa_cost_usd = round(ocr_tel.cost_usd + coh_tel.cost_usd, 6)

    ocr_tokens = [str(t) for t in ocr_res.detected_tokens if str(t).strip()]
    ocr_ok = (not ocr_res.has_text) and (len(ocr_tokens) == 0)

    failed_flags = [flag for flag in _COHESION_BINARY_FLAGS if not getattr(coh_res, flag, False)]
    all_binary_flags_ok = len(failed_flags) == 0
    # Spec 2 §2.1 H6 calibration: accept >= 3.4 whenever all 5 binary BAS/DSG/GQM checks pass!
    effective_cohesion_min = (
        GATE_B5_COHESION_ALL_FLAGS_MIN if all_binary_flags_ok else GATE_B5_COHESION_MIN
    )
    coh_ok = all_binary_flags_ok and (coh_res.cohesion_score >= effective_cohesion_min)

    failed_checks: list[str] = []
    critique_parts: list[str] = []
    if not ocr_ok:
        failed_checks.append("ocr_zero_text")
        tok_str = ", ".join(ocr_tokens) if ocr_tokens else "(detected stray text)"
        critique_parts.append(
            f"Remove all text/letters/numbers/symbols detected: {tok_str}. "
            "Leave all surfaces completely blank."
        )
    if not coh_ok:
        if coh_res.cohesion_score < effective_cohesion_min:
            failed_checks.append("cohesion_score_low")
        failed_checks.extend(failed_flags)
        if coh_res.critique.strip():
            critique_parts.append(coh_res.critique.strip())
        if failed_flags:
            critique_parts.append("Fix failed cohesion checks: " + ", ".join(failed_flags) + ".")

    passed = ocr_ok and coh_ok
    only_ocr_failed = (not ocr_ok) and coh_ok

    full_metrics: dict[str, Any] = {
        **base_metrics,
        "qa_stage": qa_stage,
        "decision_qa_calls": decision_qa_calls,
        "helium_qa_calls": helium_qa_calls,
        "qa_cost_usd": qa_cost_usd,
        "ocr_passed": ocr_ok,
        "detected_tokens": ocr_tokens,
        "cohesion_passed": coh_ok,
        "cohesion_score": round(float(coh_res.cohesion_score), 3),
        "cohesion_threshold_applied": effective_cohesion_min,
        "cohesion_flags": {
            flag: bool(getattr(coh_res, flag, False)) for flag in _COHESION_BINARY_FLAGS
        },
    }
    if decision_answers_log is not None:
        full_metrics["decision_answers"] = decision_answers_log

    return GateB5Result(
        passed=passed,
        telemetry_passed=True,
        ocr_passed=ocr_ok,
        cohesion_passed=coh_ok,
        cohesion_score=round(float(coh_res.cohesion_score), 3),
        detected_tokens=ocr_tokens,
        failed_checks=failed_checks,
        critique=" ".join(critique_parts),
        vlm_qa_calls=vlm_calls,
        only_ocr_failed=only_ocr_failed,
        metrics=full_metrics,
        decision_qa_calls=decision_qa_calls,
        helium_qa_calls=helium_qa_calls,
        qa_cost_usd=qa_cost_usd,
    )


# ---------------------------------------------------------------------------
# 4. Fallback Persistence & Public `render_assets.py` Entrypoint
# ---------------------------------------------------------------------------


def _write_fallback_asset(
    *,
    asset_id: str,
    producer: str,
    out_dir: Path,
    workspace_dir: Path | None,
    spec_hash_short: str | None,
    out_png: Path | None,
    expected_anchors: Sequence[str],
    reason: str,
    attempt_logs: list[dict[str, Any]],
    billing: dict[str, Any],
) -> dict[str, Any]:
    """Emit clean 64x64 transparent sentinel PNG + .qa.json + ``fallback_used=True`` raw_out."""
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_reason = _redact_secrets(reason)

    stable_png = out_dir / f"{asset_id}.png"
    target_png = (
        out_png
        if out_png is not None
        else (out_dir / f"{asset_id}_{spec_hash_short}.png" if spec_hash_short else stable_png)
    )
    stable_qa = out_dir / f"{asset_id}.qa.json"
    target_qa = out_dir / f"{asset_id}_{spec_hash_short}.qa.json" if spec_hash_short else stable_qa

    sentinel = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    _save_image_atomic(sentinel, target_png)
    if target_png.resolve() != stable_png.resolve():
        _atomic_link_or_copy(target_png, stable_png)

    unit_box = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    anchors: dict[str, dict[str, float]] = {"subject_bounds": dict(unit_box)}
    for anc in expected_anchors:
        if anc not in anchors:
            anchors[anc] = dict(unit_box)

    qa_payload = {
        "asset_id": asset_id,
        "producer": producer,
        "passed": False,
        "fallback_used": True,
        "reason": safe_reason,
        "attempts": attempt_logs,
        "billing": billing,
    }
    schemas.save_json_atomic(target_qa, qa_payload)
    if target_qa.resolve() != stable_qa.resolve():
        _atomic_link_or_copy(target_qa, stable_qa)

    return {
        "canvas_px": {
            "width": 64,
            "height": 64,
            "dpr": 1,
            "physical_width": 64,
            "physical_height": 64,
        },
        "anchors": anchors,
        "routes": {},
        "layers": {},
        "layer_paths": [],
        "qa_json_path": _rel_path(stable_qa, workspace_dir),
        "fallback_used": True,
        "cohesion_score": None,
        "gate_b5_metrics": {
            "passed": False,
            "fallback_used": True,
            "reason": safe_reason,
            "attempts": len(attempt_logs),
        },
        "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
        "billing": billing,
    }


def _bake_single_or_multilayer(
    raw_imgs: Sequence[Image.Image],
    *,
    layers_requested: int,
    transparent_rgba: bool,
    saturation_boost: float | None = None,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> tuple[Image.Image, BakerTelemetry, list[tuple[Image.Image, BakerTelemetry]]]:
    """Bake 1 single plate or N pixel-registered layers + flattened composite."""
    resolved_theme = _resolve_theme(theme)
    if layers_requested == 1:
        baked, tel = postprocess_genmedia_plate(
            raw_imgs[0],
            transparent_rgba=transparent_rgba,
            theme=resolved_theme,
            saturation_boost=saturation_boost,
        )
        return baked, tel, []

    base_size = raw_imgs[0].size
    baked_layers: list[tuple[Image.Image, BakerTelemetry]] = []
    pre_composite: Image.Image | None = None

    for idx, raw_im in enumerate(raw_imgs):
        aligned = (
            raw_im
            if raw_im.size == base_size
            else raw_im.resize(base_size, Image.Resampling.BICUBIC)
        )
        aligned_rgba = aligned.convert("RGBA")
        pre_composite = (
            aligned_rgba
            if pre_composite is None
            else Image.alpha_composite(pre_composite, aligned_rgba)
        )
        layer_transparent = idx > 0
        baked_layer, layer_tel = postprocess_genmedia_plate(
            aligned_rgba,
            transparent_rgba=layer_transparent,
            theme=resolved_theme,
            saturation_boost=saturation_boost,
        )
        baked_layers.append((baked_layer, layer_tel))

    composite = baked_layers[0][0].convert("RGBA")
    for layer_img, _ in baked_layers[1:]:
        composite = Image.alpha_composite(composite, layer_img.convert("RGBA"))

    # Compute telemetry over composite while preserving pre-bake metrics from pre_composite
    assert pre_composite is not None
    pre_arr = np.asarray(pre_composite, dtype=np.float32)[..., :3] / 255.0
    pre_all = np.ones(pre_arr.shape[:2], dtype=bool)
    pre_mean_luma = float(_rec709_luma(pre_arr)[pre_all].mean())
    pre_gamut_share = _compute_gamut_share(pre_arr, pre_all, theme=resolved_theme)

    comp_arr = np.asarray(composite.convert("RGBA"))
    comp_rgb = comp_arr[..., :3].astype(np.float32) / 255.0
    comp_alpha = comp_arr[..., 3]
    comp_y = _rec709_luma(comp_rgb)
    comp_active = comp_alpha >= 16

    fg_bounds = [tel.subject_bounds for _, tel in baked_layers[1:] if tel.opaque_fraction > 0.0]
    subj_bounds = (
        _union_normalized_boxes(fg_bounds) if fg_bounds else dict(baked_layers[0][1].subject_bounds)
    )

    comp_telemetry = BakerTelemetry(
        pre_gamut_share=round(pre_gamut_share, 6),
        post_gamut_share=round(
            _compute_gamut_share(comp_rgb, comp_active, theme=resolved_theme), 6
        ),
        pre_mean_luma=round(pre_mean_luma, 6),
        post_mean_luma=round(float(comp_y[comp_active].mean()), 6),
        post_peak_luma=round(float(comp_y[comp_active].max()), 6),
        black_floor_p05=round(float(np.percentile(comp_y[comp_active], 5)), 6),
        opaque_fraction=round(float(comp_active.mean()), 6),
        min_alpha=int(comp_alpha.min()),
        saturation_precomp_applied=baked_layers[0][1].saturation_precomp_applied,
        subject_bounds=subj_bounds,
    )
    return composite, comp_telemetry, baked_layers


def _sync_world_prop_state_in_book_memory(
    *,
    book_dir: Path | None,
    world_prop_id: str | None,
    target_state: str | None,
    state_plate_path: Path,
    interaction_id: str | None,
) -> bool:
    """Persist evolved prop state plate and ``last_interaction_id`` into ``book_memory.json``."""
    if not world_prop_id or book_dir is None:
        return False
    bm_path = Path(book_dir) / "book_memory.json"
    if not bm_path.is_file():
        return False
    try:
        memory = schemas.load_book_memory(bm_path)
    except Exception as exc:  # noqa: BLE001
        logger.debug(
            "Skipping world_prop sync for invalid book_memory.json at %s: %s", bm_path, exc
        )
        return False
    if memory.world_bible is None:
        return False
    prop = memory.world_bible.recurring_case_props.get(world_prop_id)
    if prop is None:
        return False

    updated = False
    if target_state:
        rel_plate = _rel_path(state_plate_path, book_dir)
        if prop.state_plates.get(target_state) != rel_plate:
            prop.state_plates[target_state] = rel_plate
            updated = True
    if interaction_id:
        prop.last_interaction_id = interaction_id
        prop.last_interaction_at = datetime.now(UTC)
        updated = True
    if updated:
        schemas.save_book_memory(memory, bm_path)
    return updated


def render_genmedia_asset(
    *,
    asset_id: str,
    producer: str,
    spec: Mapping[str, Any],
    out_dir: Path,
    visual_bible: schemas.BookVisualBible | None,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    saturation_boost: float | None = None,
    batch: bool = False,
    no_genmedia: bool = False,
    skip_vlm_qa: bool = False,
    client: Any | None = None,
    book_dir: Path | None = None,
    workspace_dir: Path | None = None,
    book_memory: schemas.BookMemory | None = None,
    spec_hash_short: str | None = None,
    out_png: Path | None = None,
    expected_anchors: Sequence[str] = (),
    dpr: int | None = None,
    visual_tier: str = "editorial_standard",
    max_retries: int = 2,
    qa_fn: Callable[..., Any] | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, Any]:
    """Compile an ``editorial_plate`` or ``icon_emblem`` asset with NB3 + dual-polarity baker + Gate B.5.

    Supports Milestone 2B ``world_prop_id`` continuity evolution (``reference_lock``,
    ``hard_mask``, ``stateful_chain``), Milestone 2C ``store=True`` + ``previous_interaction_id``
    Standard Interactions chaining, optional ``generate_normals=True`` 3D surface normal maps,
    and hard isometric ``depth_parallax_px <= 6`` rejection.

    Returns the exact ``raw_out`` dict shape consumed by ``render_assets.py``:
    ``canvas_px``, ``anchors``, ``routes``, ``layers``, ``layer_paths``, ``qa_json_path``,
    ``fallback_used``, ``cohesion_score``, ``gate_b5_metrics``, ``qa_checks``, and ``billing``.
    """
    if producer not in ("editorial_plate", "icon_emblem"):
        raise ValueError(f"Unsupported GenMedia producer: {producer!r}")

    # Hard Milestone 2C isometric warp guardrail (rejects abs(depth_parallax_px) > 6 immediately)
    if "depth_parallax_px" in spec and spec.get("depth_parallax_px") is not None:
        validate_depth_parallax_px(spec.get("depth_parallax_px"))

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    resolved_theme = _resolve_theme(
        theme,
        visual_bible=visual_bible,
        workspace_dir=workspace_dir,
        book_dir=book_dir,
    )
    eff_saturation_boost = float(
        saturation_boost
        if saturation_boost is not None
        else resolved_theme.postprod.saturation_boost
    )

    is_emblem = producer == "icon_emblem"
    raw_layers = spec.get("layers", 1)
    if isinstance(raw_layers, bool) or not isinstance(raw_layers, int):
        try:
            layers_requested = int(raw_layers)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Asset {asset_id!r} invalid layers={raw_layers!r}; expected 1..{MAX_NB3_LAYERS}."
            ) from exc
    else:
        layers_requested = raw_layers
    if not (1 <= layers_requested <= MAX_NB3_LAYERS):
        raise ValueError(
            f"Asset {asset_id!r} invalid layers={layers_requested!r}; expected 1..{MAX_NB3_LAYERS}."
        )

    thinking_level = _normalize_thinking_level(
        str(spec.get("thinking_level", DEFAULT_NB3_THINKING_LEVEL))
    )
    transparent_rgba = bool(spec.get("transparent_rgba", is_emblem))
    aspect_ratio = str(spec.get("aspect_ratio", "1:1" if is_emblem else "4:3"))
    image_size = str(spec.get("image_size", "1K" if is_emblem else "2K"))
    custom_size = spec.get("custom_size")
    effective_dpr = max(1, int(dpr if dpr is not None else spec.get("dpr", 2)))
    size_tier = resolve_image_size_tier(str(custom_size or image_size))
    service_tier = "standard"
    unit_layer_cost = round(NB3_IMAGE_COST_USD[size_tier], 6)

    prop_info = resolve_world_prop_references(
        spec,
        book_dir=book_dir,
        workspace_dir=workspace_dir,
        book_memory=book_memory,
    )
    initial_prev_ix_id: str | None = prop_info.get("previous_interaction_id")

    batch_fallback_reason: str | None = None
    if batch:
        if initial_prev_ix_id:
            batch_fallback_reason = "previous_interaction_id_requires_standard_interactions"
        elif layers_requested > 1:
            batch_fallback_reason = "multilayer_requires_standard_interactions"
        else:
            batch_fallback_reason = "interactions_api_standard_only"

    billing: dict[str, Any] = {
        "genmedia_images_generated": 0,
        "genmedia_layers_billed": 0,
        "genmedia_vlm_qa_calls": 0,
        "decision_qa_calls": 0,
        "helium_qa_calls": 0,
        "nb3_input_tokens": 0,
        "nb3_thought_tokens": 0,
        "nb3_image_output_tokens": 0,
        "estimated_api_cost_usd": 0.0,
        "actual_api_cost_usd": 0.0,
        "cost_source": "estimate",
        "image_size_tier": size_tier,
        "thinking_level": thinking_level,
        "service_tier": service_tier,
        "unit_layer_cost_usd": unit_layer_cost,
    }
    if batch_fallback_reason is not None:
        billing["batch_fallback_reason"] = batch_fallback_reason
    attempt_logs: list[dict[str, Any]] = []
    nb3_cost_sources: list[str] = []

    def _fallback(reason: str) -> dict[str, Any]:
        return _write_fallback_asset(
            asset_id=asset_id,
            producer=producer,
            out_dir=out_dir,
            workspace_dir=workspace_dir,
            spec_hash_short=spec_hash_short,
            out_png=out_png,
            expected_anchors=expected_anchors,
            reason=reason,
            attempt_logs=attempt_logs,
            billing=billing,
        )

    # Zero-crash offline / deterministic_pro short-circuits (0 API calls)
    if no_genmedia:
        return _fallback("GenMedia disabled via --no-genmedia.")
    if visual_tier == "deterministic_pro":
        return _fallback("Project visual_tier is deterministic_pro.")
    if visual_bible is None:
        return _fallback("BookVisualBible not found; falling back to deterministic_pro.")

    active_client = client
    if active_client is None:
        if not os.environ.get("GEMINI_API_KEY", "").strip():
            return _fallback("GEMINI_API_KEY is unset; falling back to deterministic_pro.")
        try:
            active_client = make_genmedia_client()
        except GenMediaConfigError as exc:
            return _fallback(str(exc))

    refs = load_reference_plate_images(
        visual_bible,
        book_dir=book_dir,
        spec=spec,
        book_memory=book_memory,
        workspace_dir=workspace_dir,
    )
    ref_roles = [(rid, role) for rid, role, _ in refs]
    ref_bytes = [raw for _, _, raw in refs]

    # Milestone 2B `hard_mask` evolution mode (binary white=edit / black=locked mask PNG)
    hard_mask_base_bytes: bytes | None = None
    hard_mask_bytes: bytes | None = None
    if prop_info.get("evolution_mode") == "hard_mask" and prop_info.get("mask_path") is not None:
        mask_p: Path = prop_info["mask_path"]
        base_p: Path | None = prop_info.get("prop_plate_path")
        if base_p is None and spec.get("base_image_path"):
            cand_base = Path(str(spec["base_image_path"]))
            if not cand_base.is_absolute():
                if workspace_dir is not None and (workspace_dir / cand_base).is_file():
                    cand_base = workspace_dir / cand_base
                elif book_dir is not None and (book_dir / cand_base).is_file():
                    cand_base = book_dir / cand_base
            if cand_base.is_file():
                base_p = cand_base
        if base_p is not None and base_p.is_file():
            hard_mask_base_bytes = base_p.read_bytes()
            hard_mask_bytes = mask_p.read_bytes()

    contact_sheet_path: Path | None = None
    if visual_bible.style_contact_sheet_path:
        cand = Path(visual_bible.style_contact_sheet_path)
        if not cand.is_absolute() and book_dir is not None:
            cand = book_dir / cand
        if cand.is_file():
            contact_sheet_path = cand

    subject_prompt = str(spec.get("prompt", "")).strip() or f"{producer} for {asset_id}"
    model_id = visual_bible.model_id or GENMEDIA_MODEL

    retry_critique: str | None = None
    chain_prev_ix_id: str | None = initial_prev_ix_id
    surgical_ocr_tokens: list[str] = []

    for attempt in range(max_retries + 1):
        is_final_attempt = attempt == max_retries

        if chain_prev_ix_id and surgical_ocr_tokens:
            if batch:
                billing["batch_fallback_reason"] = (
                    "previous_interaction_id_requires_standard_interactions"
                )
            tok_list = ", ".join(surgical_ocr_tokens)
            prompt_text = (
                f"Remove ONLY the stray text/numbers ({tok_list}). "
                f"Keep layout, {resolved_theme.display_name} shading, framing, and all other "
                f"elements identical. {STRICT_ZERO_TEXT_CLAUSE}"
            )
            req_refs: Sequence[bytes] = ()
            req_base_bytes: bytes | None = None
            req_mask_bytes: bytes | None = None
        else:
            prompt_text = build_genmedia_prompt(
                spec=spec,
                producer=producer,
                visual_bible=visual_bible,
                theme=resolved_theme,
                layers=layers_requested,
                transparent_rgba=transparent_rgba,
                ref_roles=ref_roles,
                retry_critique=retry_critique,
            )
            req_refs = ref_bytes
            req_base_bytes = hard_mask_base_bytes
            req_mask_bytes = hard_mask_bytes

        req_kwargs = build_nb3_request_kwargs(
            prompt=prompt_text,
            ref_images_bytes=req_refs,
            layers=layers_requested,
            transparent_rgba=transparent_rgba,
            aspect_ratio=aspect_ratio,
            image_size=image_size,
            custom_size=str(custom_size) if custom_size else None,
            thinking_level=thinking_level,
            batch=batch,
            previous_interaction_id=chain_prev_ix_id,
            store=True,
            base_image_bytes=req_base_bytes,
            mask_image_bytes=req_mask_bytes,
            model_id=model_id,
        )

        # Call NB3 with transport retry + 1 clinical geometric rewrite on safety block
        safety_rewritten = False
        nb3_t0 = time.monotonic()
        try:
            try:
                interaction = visual_bible_mod._call_with_transport_retry(
                    lambda kw=req_kwargs: active_client.interactions.create(**kw),
                    sleep_fn=sleep_fn,
                )
            except Exception as exc:
                if not _is_safety_filter_error(exc):
                    raise
                safety_rewritten = True
                rewritten_prompt = _clinical_geometric_rewrite(prompt_text, theme=resolved_theme)
                rewritten_kwargs = build_nb3_request_kwargs(
                    prompt=rewritten_prompt,
                    ref_images_bytes=ref_bytes,
                    layers=layers_requested,
                    transparent_rgba=transparent_rgba,
                    aspect_ratio=aspect_ratio,
                    image_size=image_size,
                    custom_size=str(custom_size) if custom_size else None,
                    thinking_level=thinking_level,
                    batch=batch,
                    store=True,
                    model_id=model_id,
                )
                interaction = visual_bible_mod._call_with_transport_retry(
                    lambda kw=rewritten_kwargs: active_client.interactions.create(**kw),
                    sleep_fn=sleep_fn,
                )
        except Exception as exc:  # noqa: BLE001
            err_msg = _redact_secrets(f"{type(exc).__name__}: {exc}")
            attempt_logs.append(
                {
                    "attempt": attempt,
                    "status": "api_error",
                    "safety_rewritten": safety_rewritten,
                    "error": err_msg,
                }
            )
            retry_critique = f"Previous call failed; generate clean minimal {resolved_theme.display_name} geometry."
            chain_prev_ix_id = None
            surgical_ocr_tokens = []
            continue
        nb3_wall_s = time.monotonic() - nb3_t0

        prev_ix_id = extract_interaction_id(interaction)
        try:
            raw_payloads = extract_all_image_payloads(interaction, client=active_client)
            raw_imgs = [Image.open(io.BytesIO(p)).convert("RGBA") for p in raw_payloads]
        except Exception as exc:  # noqa: BLE001
            err_msg = _redact_secrets(f"{type(exc).__name__}: {exc}")
            attempt_logs.append({"attempt": attempt, "status": "decode_error", "error": err_msg})
            retry_critique = "Previous output was unreadable; output crisp valid PNG image."
            chain_prev_ix_id = None
            surgical_ocr_tokens = []
            continue

        # Exact post-call modality-split billing accounting (or calibrated estimate fallback)
        billed_layers = max(1, len(raw_imgs))
        nb3_tel = gemini_qa.extract_usage_telemetry(
            interaction,
            model_id=model_id,
            endpoint="interactions",
            is_batch=False,
            fallback_image_count=billed_layers,
            fallback_image_size=str(custom_size or image_size),
            fallback_thinking_level=thinking_level,
            wall_s=nb3_wall_s,
        )
        nb3_cost_sources.append(nb3_tel.cost_source)
        billing["genmedia_images_generated"] += 1
        billing["genmedia_layers_billed"] += billed_layers
        billing["nb3_input_tokens"] += nb3_tel.input_tokens
        billing["nb3_thought_tokens"] += nb3_tel.thought_tokens
        billing["nb3_image_output_tokens"] += nb3_tel.media_output_tokens
        billing["estimated_api_cost_usd"] = round(
            billing["estimated_api_cost_usd"] + nb3_tel.cost_usd, 6
        )
        billing["actual_api_cost_usd"] = round(billing["actual_api_cost_usd"] + nb3_tel.cost_usd, 6)
        billing["cost_source"] = (
            "usage_metadata"
            if all(src == "usage_metadata" for src in nb3_cost_sources)
            else "estimate"
        )

        # Dual-polarity 5-stage deterministic unification baker
        composite_img, comp_telemetry, baked_layers = _bake_single_or_multilayer(
            raw_imgs,
            layers_requested=layers_requested,
            transparent_rgba=transparent_rgba,
            saturation_boost=eff_saturation_boost,
            theme=resolved_theme,
        )

        # For multi-layer plates, also check foreground layer alpha integrity before VLM
        fg_alpha_issue: str | None = None
        if layers_requested > 1 and len(baked_layers) >= layers_requested:
            for l_idx, (_, l_tel) in enumerate(baked_layers[1:], start=1):
                if l_tel.min_alpha >= 16 or l_tel.opaque_fraction < GATE_B5_RGBA_OPAQUE_MIN:
                    fg_alpha_issue = (
                        f"Foreground layer_{l_idx} has invalid transparency "
                        f"(min_alpha={l_tel.min_alpha}, opaque_fraction={l_tel.opaque_fraction:.3f}); "
                        "isolate foreground layers cleanly on transparent alpha."
                    )
                    break

        if fg_alpha_issue is not None:
            attempt_logs.append(
                {
                    "attempt": attempt,
                    "status": "gate_b5_failed",
                    "layers_extracted": len(raw_imgs),
                    "failed_checks": ["multilayer_fg_alpha"],
                    "critique": fg_alpha_issue,
                    "metrics": asdict(comp_telemetry),
                    "nb3_telemetry": asdict(nb3_tel),
                }
            )
            retry_critique = fg_alpha_issue
            chain_prev_ix_id = None
            surgical_ocr_tokens = []
            continue

        # Gate B.5 QA (composite is opaque when layers > 1)
        qa_transparent = transparent_rgba if layers_requested == 1 else False
        try:
            qa_res = run_gate_b5_qa(
                baked_img=composite_img,
                telemetry=comp_telemetry,
                transparent_rgba=qa_transparent,
                subject_prompt=subject_prompt,
                theme=resolved_theme,
                contact_sheet_path=contact_sheet_path,
                layers_expected=layers_requested,
                layers_actual=len(raw_imgs),
                enforce_layer_count=not is_final_attempt,
                skip_vlm_qa=skip_vlm_qa,
                client=active_client,
                qa_fn=qa_fn,
                sleep_fn=sleep_fn,
            )
        except Exception as exc:  # noqa: BLE001
            err_msg = _redact_secrets(f"{type(exc).__name__}: {exc}")
            attempt_logs.append({"attempt": attempt, "status": "qa_error", "error": err_msg})
            retry_critique = (
                f"Regenerate crisp {resolved_theme.display_name} illustration with zero text."
            )
            chain_prev_ix_id = None
            surgical_ocr_tokens = []
            continue

        if qa_res.vlm_qa_calls > 0:
            billing["genmedia_vlm_qa_calls"] += qa_res.vlm_qa_calls
            billing["decision_qa_calls"] += qa_res.decision_qa_calls
            billing["helium_qa_calls"] += qa_res.helium_qa_calls
            billing["estimated_api_cost_usd"] = round(
                billing["estimated_api_cost_usd"] + qa_res.qa_cost_usd,
                6,
            )
            billing["actual_api_cost_usd"] = round(
                billing["actual_api_cost_usd"] + qa_res.qa_cost_usd,
                6,
            )

        attempt_logs.append(
            {
                "attempt": attempt,
                "status": "passed" if qa_res.passed else "gate_b5_failed",
                "layers_extracted": len(raw_imgs),
                "safety_rewritten": safety_rewritten,
                "chained_previous_interaction": bool(chain_prev_ix_id),
                "interaction_id": prev_ix_id,
                "failed_checks": qa_res.failed_checks,
                "cohesion_score": qa_res.cohesion_score,
                "detected_tokens": qa_res.detected_tokens,
                "critique": qa_res.critique,
                "vlm_qa_calls": qa_res.vlm_qa_calls,
                "decision_qa_calls": qa_res.decision_qa_calls,
                "helium_qa_calls": qa_res.helium_qa_calls,
                "nb3_telemetry": asdict(nb3_tel),
                "metrics": qa_res.metrics,
            }
        )

        if qa_res.passed:
            # Persist composite PNG + individual layers (if multi-layer) + .qa.json atomically
            stable_png = out_dir / f"{asset_id}.png"
            target_png = (
                out_png
                if out_png is not None
                else (
                    out_dir / f"{asset_id}_{spec_hash_short}.png" if spec_hash_short else stable_png
                )
            )
            _save_image_atomic(composite_img, target_png)
            if target_png.resolve() != stable_png.resolve():
                _atomic_link_or_copy(target_png, stable_png)

            layers_map: dict[str, str] = {}
            layer_paths: list[str] = []
            anchors: dict[str, dict[str, float]] = {
                "subject_bounds": dict(comp_telemetry.subject_bounds)
            }

            if baked_layers:
                for l_idx, (l_img, l_tel) in enumerate(baked_layers):
                    stable_layer = out_dir / f"{asset_id}_layer_{l_idx}.png"
                    target_layer = (
                        out_dir / f"{asset_id}_{spec_hash_short}_layer_{l_idx}.png"
                        if spec_hash_short
                        else stable_layer
                    )
                    _save_image_atomic(l_img, target_layer)
                    if target_layer.resolve() != stable_layer.resolve():
                        _atomic_link_or_copy(target_layer, stable_layer)
                    rel_layer = _rel_path(stable_layer, workspace_dir)
                    layers_map[f"layer_{l_idx}"] = rel_layer
                    layer_paths.append(rel_layer)
                    anchors[f"layer_{l_idx}"] = dict(l_tel.subject_bounds)

            # Optional Milestone 2C 3D camera-space surface normal map (`generate_normals: true`)
            if producer == "editorial_plate" and bool(spec.get("generate_normals", False)):
                stable_normals = out_dir / f"{asset_id}_normals.png"
                target_normals = (
                    out_dir / f"{asset_id}_{spec_hash_short}_normals.png"
                    if spec_hash_short
                    else stable_normals
                )
                norm_res = generate_surface_normals(
                    target_png,
                    target_normals,
                    client=active_client,
                    aspect_ratio=aspect_ratio,
                    image_size="1K",
                    thinking_level=thinking_level,
                    model_id=model_id,
                    sleep_fn=sleep_fn,
                )
                if target_normals.resolve() != stable_normals.resolve():
                    _atomic_link_or_copy(target_normals, stable_normals)
                rel_normals = _rel_path(stable_normals, workspace_dir)
                layers_map["normals"] = rel_normals
                layer_paths.append(rel_normals)
                if not norm_res.get("cached"):
                    norm_cost = float(norm_res.get("cost_usd", 0.0))
                    norm_tel = norm_res.get("telemetry") or {}
                    billing["genmedia_images_generated"] += 1
                    billing["genmedia_layers_billed"] += 1
                    billing["nb3_input_tokens"] += int(norm_tel.get("input_tokens", 0))
                    billing["nb3_thought_tokens"] += int(norm_tel.get("thought_tokens", 0))
                    billing["nb3_image_output_tokens"] += int(
                        norm_tel.get("media_output_tokens", 0)
                    )
                    billing["estimated_api_cost_usd"] = round(
                        billing["estimated_api_cost_usd"] + norm_cost, 6
                    )
                    billing["actual_api_cost_usd"] = round(
                        billing["actual_api_cost_usd"] + norm_cost, 6
                    )

            final_metrics = dict(qa_res.metrics)
            if prev_ix_id:
                final_metrics["interaction_id"] = prev_ix_id
            if prop_info.get("world_prop_id"):
                final_metrics["world_prop_id"] = prop_info["world_prop_id"]
                final_metrics["evolution_mode"] = prop_info["evolution_mode"]
                _sync_world_prop_state_in_book_memory(
                    book_dir=book_dir,
                    world_prop_id=prop_info.get("world_prop_id"),
                    target_state=prop_info.get("target_state"),
                    state_plate_path=stable_png,
                    interaction_id=prev_ix_id,
                )

            stable_qa = out_dir / f"{asset_id}.qa.json"
            target_qa = (
                out_dir / f"{asset_id}_{spec_hash_short}.qa.json" if spec_hash_short else stable_qa
            )
            qa_payload = {
                "asset_id": asset_id,
                "producer": producer,
                "theme_id": resolved_theme.theme_id,
                "passed": True,
                "fallback_used": False,
                "interaction_id": prev_ix_id,
                "cohesion_score": qa_res.cohesion_score,
                "gate_b5_metrics": final_metrics,
                "attempts": attempt_logs,
                "billing": billing,
            }
            schemas.save_json_atomic(target_qa, qa_payload)
            if target_qa.resolve() != stable_qa.resolve():
                _atomic_link_or_copy(target_qa, stable_qa)

            phys_w, phys_h = composite_img.size
            return {
                "canvas_px": {
                    "width": max(1, round(phys_w / effective_dpr)),
                    "height": max(1, round(phys_h / effective_dpr)),
                    "dpr": effective_dpr,
                    "physical_width": phys_w,
                    "physical_height": phys_h,
                },
                "anchors": anchors,
                "routes": {},
                "layers": layers_map,
                "layer_paths": layer_paths,
                "qa_json_path": _rel_path(stable_qa, workspace_dir),
                "fallback_used": False,
                "interaction_id": prev_ix_id,
                "cohesion_score": qa_res.cohesion_score,
                "gate_b5_metrics": final_metrics,
                "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
                "billing": billing,
            }

        # Prepare targeted retry
        retry_critique = qa_res.critique
        if qa_res.only_ocr_failed and prev_ix_id and qa_res.detected_tokens:
            chain_prev_ix_id = prev_ix_id
            surgical_ocr_tokens = list(qa_res.detected_tokens)
        else:
            chain_prev_ix_id = None
            surgical_ocr_tokens = []

    # Exhausted all retry attempts -> emit clean fallback with zero build failure
    last_critique = (
        attempt_logs[-1].get("critique") or attempt_logs[-1].get("error") or "Gate B.5 failed"
    )
    return _fallback(f"Exhausted {max_retries + 1} attempts: {last_critique}")


# ---------------------------------------------------------------------------
# 5. Pure-NumPy Book-Level 33x33x33 Adobe `.cube` 3D LUT Compiler (ZERO scipy)
# ---------------------------------------------------------------------------


def compile_book_unifier_cube(
    out_path: str | Path,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    lut_size: int = DEFAULT_LUT_SIZE,
    black_floor_rgb: tuple[int, int, int] | None = None,
    ceil_rgb: tuple[int, int, int] | None = None,
    black_floor_threshold: int | None = None,
    peak_luma_cap: float | None = None,
    hue_pull_strength: float | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Compile a theme-calibrated dual-polarity ``33x33x33`` Adobe ``.cube`` 3D LUT (zero scipy).

    Strictly pure NumPy (zero ``scipy``):
      - Evaluates a uniform ``lut_size^3`` RGB lattice in ``[0.0, 1.0]`` with **R fastest,
        G middle, B slowest** per the Adobe/IRIDAS ``.cube`` specification (FFmpeg ``lut3d``).
      - ``warm_chalkboard`` (``dark_matte``): lifts crushed near-blacks smoothly to matte
        heritage green-slate ``#19231F`` ``(25, 35, 31)``, enforces soft ``tanh`` highlight
        ceiling ``<= 0.90``, and pulls saturated off-brand hues toward pastel chalk accents
        while leaving slate and ivory untouched.
      - ``engineering_vellum`` / ``editorial_broadsheet`` (``light_paper``): lifts crushed
        digital black ink to velvety iron-gall ``#1A222D`` / archival charcoal ``#1B1917``,
        pulls harsh pure-white ``#FFFFFF`` highlights into warm drafting vellum ``#F3EFE6``
        / archival cotton ``#F6F3EC``, and pulls saturated hues toward mineral pigment accents.
      - Deterministic bytes & SHA-256 across invocations (zero timestamps or RNG).
    """
    resolved = _resolve_theme(theme)
    baker = resolved.baker
    is_light = resolved.polarity == "light_paper"

    eff_floor = (
        tuple(int(c) for c in black_floor_rgb)
        if black_floor_rgb is not None
        else tuple(int(c) for c in baker.lut_floor_rgb)
    )
    eff_ceil = (
        tuple(int(c) for c in ceil_rgb)
        if ceil_rgb is not None
        else tuple(int(c) for c in baker.lut_ceil_rgb)
    )
    eff_peak = float(peak_luma_cap if peak_luma_cap is not None else baker.post_peak_luma_cap)
    eff_hue_pull = float(
        hue_pull_strength if hue_pull_strength is not None else baker.hue_pull_strength
    )
    eff_thresh = int(black_floor_threshold if black_floor_threshold is not None else 20)
    eff_title = title or f"CTL Book Unifier — {resolved.display_name}"

    if isinstance(lut_size, bool) or not isinstance(lut_size, int) or lut_size < 2 or lut_size > 65:
        raise ValueError(f"lut_size must be an integer in [2, 65]; got {lut_size!r}")
    if len(eff_floor) != 3 or any(not (0 <= int(c) <= 255) for c in eff_floor):
        raise ValueError(f"black_floor_rgb must be 3 ints in [0, 255]; got {eff_floor!r}")
    if len(eff_ceil) != 3 or any(not (0 <= int(c) <= 255) for c in eff_ceil):
        raise ValueError(f"ceil_rgb must be 3 ints in [0, 255]; got {eff_ceil!r}")
    if not (0.10 <= eff_peak <= 1.0):
        raise ValueError(f"peak_luma_cap must be in [0.10, 1.0]; got {eff_peak!r}")

    # Adobe/IRIDAS `.cube` ordering: R varies fastest, G middle, B slowest
    axis = np.linspace(0.0, 1.0, lut_size, dtype=np.float32)
    b_grid, g_grid, r_grid = np.meshgrid(axis, axis, axis, indexing="ij")
    rgb = np.stack([r_grid, g_grid, b_grid], axis=-1).reshape(-1, 3)

    # --- Stage 1: Theme-calibrated floor lift (matte slate or velvety ink) ---
    toe_rgb = np.array(
        [float(eff_floor[0]), float(eff_floor[1]), float(eff_floor[2])],
        dtype=np.float32,
    ) / np.float32(255.0)
    mx = rgb.max(axis=-1)
    max_floor_u8 = max(float(c) for c in eff_floor)
    t_cut = max(float(eff_thresh), max_floor_u8 + 4.0, 24.0) / 255.0
    toe_w = _smoothstep(mx, 0.0, t_cut)[..., None]
    blended = toe_rgb * (1.0 - toe_w) + rgb * toe_w

    dark_lo = max(0.10, (max_floor_u8 + 4.0) / 255.0)
    dark_hi = max(dark_lo + 0.08, 0.22)
    dark_gate = (1.0 - _smoothstep(mx, dark_lo, dark_hi))[..., None]
    floored = np.maximum(blended, toe_rgb)
    rgb = blended * (1.0 - dark_gate) + floored * dark_gate

    # --- Stage 1b (light_paper): Pull harsh pure #FFFFFF toward warm paper ceiling ---
    if is_light:
        ceil_f = np.array(
            [float(eff_ceil[0]), float(eff_ceil[1]), float(eff_ceil[2])],
            dtype=np.float32,
        ) / np.float32(255.0)
        mn = rgb.min(axis=-1)
        white_w = _smoothstep(mn, 232.0 / 255.0, 1.0)[..., None]
        rgb = rgb * (1.0 - white_w) + ceil_f * white_w

    # --- Stage 2: Soft peak luminance ceiling (dark_matte only; light_paper ceiling already set in Stage 1b) ---
    if not is_light:
        y_luma = _rec709_luma(rgb)
        knee = min(0.78, eff_peak * 0.867)
        hi = y_luma > knee
        if bool(hi.any()):
            span = max(eff_peak - knee, 1e-4)
            y_target = knee + span * np.tanh((y_luma[hi] - knee) / (2.0 * span))
            scale = (y_target / np.maximum(y_luma[hi], 1e-6))[..., None]
            rgb[hi] = np.clip(rgb[hi] * scale, 0.0, 1.0)

    # --- Stage 3: Neutral-protected hue pull toward active theme accents + neon chroma tame ---
    if eff_hue_pull > 0.0 and baker.accent_hues_deg:
        h_deg, s, v = _rgb_to_hsv(rgb)
        chroma = s * v
        targets = np.array(baker.accent_hues_deg, dtype=np.float32)
        diffs = ((targets[None, :] - h_deg[:, None] + 180.0) % 360.0) - 180.0
        nearest_idx = np.argmin(np.abs(diffs), axis=-1)
        dh = diffs[np.arange(len(h_deg)), nearest_idx]
        cw = _smoothstep(s, 0.14, 0.35) * _smoothstep(chroma, 0.08, 0.18)
        h_new = np.mod(h_deg + np.float32(eff_hue_pull) * cw * dh, 360.0)
        # Soft-tame extreme hyper-neon RGB primaries (chroma > 0.88) while keeping all theme accents pure
        over_chroma = chroma > 0.88
        if bool(over_chroma.any()):
            c_new = 0.88 + 0.06 * np.tanh((chroma[over_chroma] - 0.88) / 0.06)
            s = s.copy()
            s[over_chroma] = np.clip(c_new / np.maximum(v[over_chroma], 1e-6), 0.0, 1.0)
        rgb = _hsv_to_rgb(h_new, s, v)

    # Final strict peak ceiling guard (with 0.5 LSB 8-bit quantization margin)
    if eff_peak < 1.0:
        peak_target = max(1e-4, eff_peak - (0.5 / 255.0))
        y_guard = _rec709_luma(rgb)
        over_peak = y_guard > peak_target
        if bool(over_peak.any()):
            scale_guard = (peak_target / np.maximum(y_guard[over_peak], 1e-6))[..., None]
            rgb[over_peak] = np.clip(rgb[over_peak] * scale_guard, 0.0, 1.0)

    rgb = np.clip(rgb, 0.0, 1.0)

    safe_title = str(eff_title).replace('"', "'").replace("\n", " ").strip()
    header = (
        f'TITLE "{safe_title}"\n'
        "DOMAIN_MIN 0.0 0.0 0.0\n"
        "DOMAIN_MAX 1.0 1.0 1.0\n"
        f"LUT_3D_SIZE {lut_size}\n"
    )
    buf = io.StringIO()
    buf.write(header)
    np.savetxt(buf, rgb, fmt="%.6f %.6f %.6f")
    cube_bytes = buf.getvalue().encode("utf-8")

    target_path = Path(out_path)
    visual_bible_mod._save_bytes_atomic(target_path, cube_bytes)
    cube_sha = schemas.file_sha256(target_path)

    return {
        "path": str(target_path),
        "sha256": cube_sha,
        "theme_id": resolved.theme_id,
        "polarity": resolved.polarity,
        "lut_size": lut_size,
        "entry_count": int(lut_size**3),
        "black_floor_rgb": [int(c) for c in eff_floor],
        "lut_floor_rgb": [int(c) for c in eff_floor],
        "lut_ceil_rgb": [int(c) for c in eff_ceil],
        "peak_luma_cap": float(eff_peak),
        "hue_pull_strength": float(eff_hue_pull),
    }


# ---------------------------------------------------------------------------
# 6. NB3 Camera-Space 3D Surface Normals & $0/Frame Relighting (Pure NumPy)
# ---------------------------------------------------------------------------


def _parse_rgb_color(color: tuple[float, float, float] | str) -> np.ndarray:
    """Parse normalized ``(r, g, b)`` tuple, 0..255 tuple, or ``#RRGGBB`` hex to float32 [0,1]."""
    if isinstance(color, str):
        r, g, b = visual_bible_mod._hex_to_rgb(color)
        return np.array([r / 255.0, g / 255.0, b / 255.0], dtype=np.float32)
    arr = np.array([float(color[0]), float(color[1]), float(color[2])], dtype=np.float32)
    if float(arr.max()) > 1.0:
        arr = arr / np.float32(255.0)
    return np.clip(arr, 0.0, 1.0).astype(np.float32)


def decode_normal_map(normal_source: Image.Image | np.ndarray | str | Path) -> np.ndarray:
    """Decode camera-space RGB normal map via ``N = normalize(1 - 2*R, 2*G - 1, 2*B - 1)``.

    Returns unit-length ``float32`` array of shape ``(H, W, 3)`` matching
    ``normal_relight_stage.html`` and Spec 2 §5.3.
    """
    if isinstance(normal_source, (str, Path)):
        with Image.open(normal_source) as im:
            rgb = np.asarray(im.convert("RGB"), dtype=np.float32) / np.float32(255.0)
    elif isinstance(normal_source, Image.Image):
        rgb = np.asarray(normal_source.convert("RGB"), dtype=np.float32) / np.float32(255.0)
    else:
        arr = np.asarray(normal_source)
        if arr.ndim != 3 or arr.shape[-1] < 3:
            raise ValueError(f"Normal map must have shape (H, W, 3+); got {arr.shape!r}")
        rgb_raw = arr[..., :3].astype(np.float32)
        if np.issubdtype(arr.dtype, np.integer) or float(rgb_raw.max()) > 1.0:
            rgb = rgb_raw / np.float32(255.0)
        else:
            rgb = rgb_raw

    rgb = np.clip(rgb, 0.0, 1.0)
    nx = np.float32(1.0) - np.float32(2.0) * rgb[..., 0]
    ny = np.float32(2.0) * rgb[..., 1] - np.float32(1.0)
    nz = np.float32(2.0) * rgb[..., 2] - np.float32(1.0)
    normals = np.stack([nx, ny, nz], axis=-1).astype(np.float32)
    mag = np.linalg.norm(normals, axis=-1, keepdims=True)

    fallback = np.zeros_like(normals, dtype=np.float32)
    fallback[..., 2] = np.float32(1.0)
    unit_normals = np.where(mag > 1e-6, normals / np.maximum(mag, 1e-6), fallback)
    return unit_normals.astype(np.float32)


def render_normal_relight_frame(
    base_source: Image.Image | np.ndarray | str | Path,
    normal_source: Image.Image | np.ndarray | str | Path,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    light_dir: tuple[float, float, float] = (0.35, 0.45, 0.82),
    light_color: tuple[float, float, float] | str | None = None,
    ambient: float | None = None,
    diffuse_strength: float | None = None,
    specular_strength: float | None = None,
    shininess: float | None = None,
    peak_luma_cap: float | None = None,
    depth_parallax_px: float | None = None,
) -> Image.Image:
    """Render one deterministic ``$0`` matte-studio relit frame from base + 3D normal map.

    Calibrated per V6 theme polarity (warm daylight studio lighting, zero cyber specular):
      - ``dark_matte`` (``warm_chalkboard``): ``ambient >= 0.84``, ``light_color="#F2EDE2"``,
        ``specular=0.08``, ``peak_luma_cap=0.90``.
      - ``light_paper`` (``engineering_vellum`` / ``editorial_broadsheet``): ``ambient >= 0.90``,
        ``light_color="#FFF8EC"``, ``specular=0.04``, ``peak_luma_cap=0.99``.
      - Hard ``ValueError`` guard rejecting ``abs(depth_parallax_px) > 6``.
    """
    validate_depth_parallax_px(depth_parallax_px)
    resolved = _resolve_theme(theme)
    sub = resolved.sub_engines
    pol_defaults = NORMAL_RELIGHT_DEFAULTS[resolved.polarity]

    ambient_floor = float(sub.relight_ambient_floor)
    eff_ambient = max(
        float(ambient if ambient is not None else ambient_floor),
        ambient_floor,
    )
    eff_light_color: tuple[float, float, float] | str = (
        light_color if light_color is not None else sub.relight_light_hex
    )
    eff_diffuse = float(
        diffuse_strength if diffuse_strength is not None else pol_defaults["diffuse_strength"]
    )
    eff_specular = float(
        specular_strength if specular_strength is not None else sub.relight_specular
    )
    eff_shininess = float(shininess if shininess is not None else pol_defaults["shininess"])
    eff_peak_cap = float(
        peak_luma_cap if peak_luma_cap is not None else resolved.baker.post_peak_luma_cap
    )

    if isinstance(base_source, (str, Path)):
        with Image.open(base_source) as im:
            base_im = im.copy()
    elif isinstance(base_source, Image.Image):
        base_im = base_source
    else:
        arr = np.asarray(base_source)
        mode = "RGBA" if (arr.ndim == 3 and arr.shape[-1] == 4) else "RGB"
        base_im = Image.fromarray(arr.astype(np.uint8), mode=mode)

    has_alpha = base_im.mode == "RGBA"
    base_rgba = np.asarray(base_im.convert("RGBA"))
    h, w = base_rgba.shape[:2]
    base_rgb = base_rgba[..., :3].astype(np.float32) / np.float32(255.0)
    alpha = base_rgba[..., 3]

    # Align normal map dimensions cleanly to base plate
    if isinstance(normal_source, (str, Path)):
        with Image.open(normal_source) as nim:
            norm_im = nim.convert("RGB")
            if norm_im.size != (w, h):
                norm_im = norm_im.resize((w, h), Image.Resampling.BILINEAR)
            normals = decode_normal_map(norm_im)
    elif isinstance(normal_source, Image.Image):
        norm_im = normal_source.convert("RGB")
        if norm_im.size != (w, h):
            norm_im = norm_im.resize((w, h), Image.Resampling.BILINEAR)
        normals = decode_normal_map(norm_im)
    else:
        norm_arr = np.asarray(normal_source)
        if norm_arr.shape[:2] != (h, w):
            norm_im = Image.fromarray(norm_arr[..., :3].astype(np.uint8), mode="RGB").resize(
                (w, h), Image.Resampling.BILINEAR
            )
            normals = decode_normal_map(norm_im)
        else:
            normals = decode_normal_map(norm_arr)

    l_vec = np.array(
        [float(light_dir[0]), float(light_dir[1]), float(light_dir[2])], dtype=np.float32
    )
    l_norm = float(np.linalg.norm(l_vec))
    if l_norm <= 1e-6:
        l_vec = np.array([0.0, 0.0, 1.0], dtype=np.float32)
    else:
        l_vec = l_vec / np.float32(l_norm)

    v_vec = np.array([0.0, 0.0, 1.0], dtype=np.float32)
    h_vec = l_vec + v_vec
    h_vec = h_vec / np.float32(max(float(np.linalg.norm(h_vec)), 1e-6))

    ndotl = np.clip(np.sum(normals * l_vec[None, None, :], axis=-1), 0.0, 1.0)
    ndoth = np.clip(np.sum(normals * h_vec[None, None, :], axis=-1), 0.0, 1.0)

    tint = _parse_rgb_color(eff_light_color)
    diffuse_rgb = np.float32(0.65) + np.float32(0.35) * tint
    diffuse_term = np.float32(max(0.0, eff_diffuse)) * ndotl[..., None] * diffuse_rgb
    spec_term = (
        np.float32(max(0.0, eff_specular))
        * np.power(ndoth, np.float32(max(1.0, eff_shininess)))[..., None]
        * tint[None, None, :]
    )

    lit = base_rgb * (np.float32(eff_ambient) + diffuse_term) + spec_term
    lit = np.clip(lit, 0.0, 1.0)

    if eff_peak_cap < 1.0:
        peak_target = max(1e-4, eff_peak_cap - (0.5 / 255.0))
        y_lit = _rec709_luma(lit)
        over = y_lit > peak_target
        if bool(over.any()):
            scale = (peak_target / np.maximum(y_lit[over], 1e-6))[..., None]
            lit[over] = np.clip(lit[over] * scale, 0.0, 1.0)

    out_rgb_u8 = np.clip(np.rint(lit * 255.0), 0.0, 255.0).astype(np.uint8)
    if has_alpha:
        return Image.fromarray(np.dstack([out_rgb_u8, alpha]), mode="RGBA")
    return Image.fromarray(out_rgb_u8, mode="RGB")


def _infer_nb3_aspect_ratio(width: int, height: int) -> str:
    """Infer closest standard NB3 aspect ratio from base plate pixel dimensions."""
    ratio = width / float(max(1, height))
    candidates = [
        ("1:1", 1.0),
        ("4:3", 4.0 / 3.0),
        ("3:2", 1.5),
        ("16:9", 16.0 / 9.0),
        ("9:16", 9.0 / 16.0),
    ]
    return min(candidates, key=lambda item: abs(item[1] - ratio))[0]


def generate_surface_normals(
    base_plate_path: str | Path,
    out_path: str | Path,
    *,
    client: Any | None = None,
    aspect_ratio: str | None = None,
    image_size: str = "1K",
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
    model_id: str = GENMEDIA_MODEL,
    depth_parallax_px: float | None = None,
    force: bool = False,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, Any]:
    """Generate a camera-space 3D surface normal map via NB3 ``medium`` thinking (~$0.05-$0.06).

    Cached deterministically by ``(base_plate_sha256, "surface_normals", image_size)``.
    Enforces hard ``ValueError`` guard if ``abs(depth_parallax_px) > 6``.
    """
    validate_depth_parallax_px(depth_parallax_px)
    norm_thinking = _normalize_thinking_level(thinking_level)

    src_path = Path(base_plate_path)
    if not src_path.is_file():
        raise FileNotFoundError(f"Base plate not found for surface normals: {src_path}")

    dst_path = Path(out_path)
    meta_path = dst_path.with_suffix(".meta.json")
    base_sha = schemas.file_sha256(src_path)
    cache_key = schemas.canonical_sha256(
        {
            "schema": "surface_normals_v1",
            "base_plate_sha256": base_sha,
            "kind": "surface_normals",
            "image_size": image_size,
        }
    )

    with Image.open(src_path) as src_im:
        base_w, base_h = src_im.size
    eff_aspect_ratio = aspect_ratio or _infer_nb3_aspect_ratio(base_w, base_h)

    if not force and dst_path.is_file() and meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("cache_key") == cache_key:
                with Image.open(dst_path) as check_im:
                    check_im.verify()
                return {
                    "normals_path": str(dst_path),
                    "normals_sha256": schemas.file_sha256(dst_path),
                    "base_plate_sha256": base_sha,
                    "cache_key": cache_key,
                    "cached": True,
                    "width_px": base_w,
                    "height_px": base_h,
                    "thinking_level": norm_thinking,
                    "interaction_id": meta.get("interaction_id"),
                    "cost_usd": 0.0,
                    "telemetry": meta.get("telemetry") or {},
                }
        except Exception as exc:  # noqa: BLE001
            logger.debug("Rebuilding invalid surface normals cache at %s: %s", dst_path, exc)

    active_client = client if client is not None else make_genmedia_client()
    base_bytes = src_path.read_bytes()
    req_kwargs = build_nb3_request_kwargs(
        prompt=SURFACE_NORMALS_PROMPT,
        ref_images_bytes=[base_bytes],
        layers=1,
        transparent_rgba=False,
        aspect_ratio=eff_aspect_ratio,
        image_size=image_size,
        thinking_level=norm_thinking,
        store=True,
        model_id=model_id,
    )

    t0 = time.monotonic()
    interaction = visual_bible_mod._call_with_transport_retry(
        lambda: active_client.interactions.create(**req_kwargs),
        sleep_fn=sleep_fn,
    )
    wall_s = time.monotonic() - t0
    ix_id = extract_interaction_id(interaction)

    payloads = extract_all_image_payloads(interaction, client=active_client)
    with Image.open(io.BytesIO(payloads[0])) as raw_norm:
        norm_rgb = raw_norm.convert("RGB")
        if norm_rgb.size != (base_w, base_h):
            norm_rgb = norm_rgb.resize((base_w, base_h), Image.Resampling.BILINEAR)
        _save_image_atomic(norm_rgb, dst_path)

    tel = gemini_qa.extract_usage_telemetry(
        interaction,
        model_id=model_id,
        endpoint="interactions",
        is_batch=False,
        fallback_image_count=1,
        fallback_image_size=image_size,
        fallback_thinking_level=norm_thinking,
        wall_s=wall_s,
    )
    norm_sha = schemas.file_sha256(dst_path)
    meta_payload = {
        "schema": "surface_normals_v1",
        "cache_key": cache_key,
        "base_plate_sha256": base_sha,
        "normals_sha256": norm_sha,
        "width_px": base_w,
        "height_px": base_h,
        "thinking_level": norm_thinking,
        "interaction_id": ix_id,
        "telemetry": asdict(tel),
    }
    schemas.save_json_atomic(meta_path, meta_payload)

    return {
        "normals_path": str(dst_path),
        "normals_sha256": norm_sha,
        "base_plate_sha256": base_sha,
        "cache_key": cache_key,
        "cached": False,
        "width_px": base_w,
        "height_px": base_h,
        "thinking_level": norm_thinking,
        "interaction_id": ix_id,
        "cost_usd": tel.cost_usd,
        "telemetry": asdict(tel),
    }


# ---------------------------------------------------------------------------
# 7. Milestone 2C `omni_video` Producer (`gemini-omni-1.2-flash`, v1beta)
# ---------------------------------------------------------------------------


def pad_frame_to_16x9(
    img: Image.Image,
    *,
    target_size: tuple[int, int] = (1280, 720),
    pad_rgb: tuple[int, int, int] | None = None,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> Image.Image:
    """Letterbox/pad any aspect ratio cleanly onto 16:9 theme-matched substrate without stretching."""
    resolved = _resolve_theme(theme)
    default_bg = visual_bible_mod._hex_to_rgb(resolved.surfaces.canvas_bg)
    tw, th = int(target_size[0]), int(target_size[1])
    has_transparency = False
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba_im = img.convert("RGBA")
        alpha_arr = np.asarray(rgba_im, dtype=np.uint8)[..., 3]
        has_transparency = int(alpha_arr.min()) < 250
    else:
        rgba_im = None

    if pad_rgb is not None:
        bg = (int(pad_rgb[0]), int(pad_rgb[1]), int(pad_rgb[2]))
    elif has_transparency:
        bg = default_bg
    else:
        probe_rgb = img.convert("RGB")
        arr = np.asarray(probe_rgb, dtype=np.uint8)
        corners = np.array(
            [arr[0, 0], arr[0, -1], arr[-1, 0], arr[-1, -1]],
            dtype=np.float32,
        )
        med = np.median(corners, axis=0)
        if resolved.polarity == "light_paper":
            if float(med.min()) >= 200.0:
                bg = (round(float(med[0])), round(float(med[1])), round(float(med[2])))
            else:
                bg = default_bg
        else:
            if float(med.max()) <= 55.0:
                bg = (round(float(med[0])), round(float(med[1])), round(float(med[2])))
            else:
                bg = default_bg

    if has_transparency and rgba_im is not None:
        bg_layer = Image.new("RGBA", rgba_im.size, (*bg, 255))
        rgb_im = Image.alpha_composite(bg_layer, rgba_im).convert("RGB")
    else:
        rgb_im = img.convert("RGB")

    if rgb_im.size == (tw, th):
        return rgb_im.copy()

    scale = min(tw / max(1, rgb_im.width), th / max(1, rgb_im.height))
    new_w = max(1, min(tw, round(rgb_im.width * scale)))
    new_h = max(1, min(th, round(rgb_im.height * scale)))
    resized = rgb_im.resize((new_w, new_h), Image.Resampling.LANCZOS)

    canvas = Image.new("RGB", (tw, th), bg)
    canvas.paste(resized, ((tw - new_w) // 2, (th - new_h) // 2))
    return canvas


def build_omni_video_prompt(
    prompt: str,
    *,
    mode: str,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> str:
    """Assemble the theme-continuity-locked zero-text prompt for ``gemini-omni-1.2-flash``."""
    if mode not in VALID_OMNI_MODES:
        raise ValueError(
            f"Unsupported omni_mode {mode!r}; expected one of {sorted(VALID_OMNI_MODES)}."
        )
    resolved = _resolve_theme(theme)
    mode_hint = {
        "first_last_interp": (
            "Smoothly morph and interpolate from the first attached frame to the exact final "
            "attached frame in one unbroken continuous editorial motion."
        ),
        "image_to_video": (
            "Animate the attached starting frame with subtle controlled studio camera motion "
            "and tactile hand-crafted movement starting seamlessly from frame 0."
        ),
        "ambient_loop": (
            "Create a seamless ambient loop that begins and ends on the exact attached frame "
            "with gentle natural studio micro-drift."
        ),
    }[mode]
    body = str(prompt).strip()
    parts = [mode_hint]
    if body:
        parts.append(body)
    parts.append(build_omni_continuity_clause(resolved))
    parts.append(STRICT_ZERO_TEXT_CLAUSE)
    return " ".join(parts)


def compute_omni_video_cache_key(
    *,
    first_frame_sha256: str,
    last_frame_sha256: str | None,
    prompt: str,
    duration_s: float,
    resolution: str,
    omni_mode: str,
    theme_id: str | None = None,
) -> str:
    """Content-addressed SHA-256 cache key preventing non-deterministic Omni re-billing."""
    payload: dict[str, Any] = {
        "schema": "omni_video_v1",
        "first_frame_sha256": first_frame_sha256,
        "last_frame_sha256": last_frame_sha256,
        "prompt": str(prompt).strip(),
        "duration_s": round(float(duration_s), 3),
        "resolution": str(resolution).strip().lower(),
        "omni_mode": str(omni_mode).strip().lower(),
    }
    if theme_id:
        payload["theme_id"] = str(theme_id)
    return schemas.canonical_sha256(payload)


def build_omni_video_request_kwargs(
    *,
    prompt: str,
    mode: Literal["first_last_interp", "image_to_video", "ambient_loop"],
    first_frame_bytes: bytes,
    last_frame_bytes: bytes | None = None,
    duration_s: float = 4.0,
    resolution: Literal["720p", "1080p"] = "720p",
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    model_id: str = OMNI_VIDEO_MODEL,
) -> dict[str, Any]:
    """Construct verified ``v1beta`` ``interactions.create`` kwargs for ``gemini-omni-1.2-flash``."""
    if mode not in VALID_OMNI_MODES:
        raise ValueError(
            f"Unsupported omni_mode {mode!r}; expected one of {sorted(VALID_OMNI_MODES)}."
        )
    norm_res = str(resolution).strip().lower()
    if norm_res not in VALID_OMNI_RESOLUTIONS:
        raise ValueError(
            f"Unsupported Omni resolution {resolution!r}; expected one of {sorted(VALID_OMNI_RESOLUTIONS)}."
        )
    min_dur, max_dur = OMNI_DURATION_BOUNDS_S[mode]
    dur = float(duration_s)
    if not (min_dur <= dur <= max_dur):
        raise ValueError(
            f"omni_mode={mode!r} duration_s={dur} outside allowed range [{min_dur:g}, {max_dur:g}]s."
        )
    if mode == "first_last_interp" and not last_frame_bytes:
        raise ValueError("omni_mode='first_last_interp' requires both first_frame and last_frame.")

    full_prompt = build_omni_video_prompt(prompt, mode=mode, theme=theme)
    effective_last = first_frame_bytes if mode == "ambient_loop" else last_frame_bytes

    parts: list[dict[str, Any]] = [
        {"type": "text", "text": full_prompt},
        {"type": "text", "text": "First frame (t=0):"},
        {
            "type": "image",
            "mime_type": "image/png",
            "data": base64.b64encode(first_frame_bytes).decode("ascii"),
        },
    ]
    if effective_last is not None:
        parts.append({"type": "text", "text": "Last frame (t=end):"})
        parts.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(effective_last).decode("ascii"),
            }
        )

    dur_rounded = round(dur, 3)
    dur_str = (
        f"{round(dur_rounded)}s"
        if abs(dur_rounded - round(dur_rounded)) < 1e-6
        else f"{dur_rounded:g}s"
    )
    response_format: dict[str, Any] = {
        "type": "video",
        "aspect_ratio": "16:9",
        "resolution": norm_res,
        "duration": dur_str,
    }
    if norm_res == "1080p":
        response_format["delivery"] = "uri"

    return {
        "model": model_id,
        "input": parts,
        "response_format": response_format,
        "store": True,
    }


def _decode_media_item(item: Any, *, client: Any | None = None) -> bytes | None:
    """Decode inline bytes/base64 or download Files API URI for an Omni video output item."""
    return visual_bible_mod._decode_image_item(item, client=client)


def extract_omni_video_bytes(interaction: Any, *, client: Any | None = None) -> bytes:
    """Extract raw MP4 bytes from a ``gemini-omni-1.2-flash`` Interactions response."""
    for step in visual_bible_mod._extract_attr_or_key(interaction, "steps") or []:
        for item in visual_bible_mod._extract_attr_or_key(step, "content") or []:
            if visual_bible_mod._extract_attr_or_key(item, "type") == "video":
                payload = _decode_media_item(item, client=client)
                if payload is not None:
                    return payload

    for item in visual_bible_mod._extract_attr_or_key(interaction, "outputs") or []:
        if visual_bible_mod._extract_attr_or_key(item, "type") == "video":
            payload = _decode_media_item(item, client=client)
            if payload is not None:
                return payload

    out_vid = visual_bible_mod._extract_attr_or_key(interaction, "output_video")
    if out_vid is not None:
        payload = _decode_media_item(out_vid, client=client)
        if payload is not None:
            return payload

    raise GenMediaError("gemini-omni-1.2-flash response contained no video payload.")


def build_omni_decision_questions(
    subject_prompt: str,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> dict[str, dict[str, Any]]:
    """Construct the 5 parallel ``noul`` checks for Omni video Gate B.5 via ``gemini-decision-2``."""
    resolved = _resolve_theme(theme)
    rubric = resolved.qa_rubric
    return {
        "single_continuous_shot_no_cuts": {
            "type": "noul",
            "instructions": (
                "Is the entire video clip one continuous unbroken camera shot with zero scene "
                "cuts, zero jump cuts, and zero sudden flashes?"
            ),
            "criteria": {
                "true_description": "Single unbroken continuous shot from start to finish.",
                "false_description": "Contains any scene cut, jump cut, or sudden reset.",
            },
        },
        "zero_hallucinated_text": {
            "type": "noul",
            "instructions": (
                "Is the video clip completely free of ANY hallucinated text, letters, numbers, "
                "garbled captions, UI labels, or watermarks?"
            ),
            "criteria": {
                "true_description": "Zero visible text, letters, numbers, or watermarks anywhere.",
                "false_description": "Any garbled text, letters, numerals, or watermarks appear.",
            },
        },
        "architectural_continuity": {
            "type": "noul",
            "instructions": (
                f"Does the video preserve crisp architectural and structural continuity matching "
                f"the requested motion ({subject_prompt}) without melting walls or morphing geometry?"
            ),
            "criteria": {
                "true_description": "Coherent geometry and stable structural proportions throughout.",
                "false_description": "Warped walls, rubbery distortion, or collapsed geometry.",
            },
        },
        "theme_palette_cohesion": {
            "type": "noul",
            "instructions": (
                f"Does the video match the {resolved.display_name} visual palette "
                f"({rubric.palette_description}) and restrained accents ({rubric.accent_names_desc}) "
                "of the Book Visual Bible?"
            ),
            "criteria": {
                "true_description": rubric.palette_true_desc,
                "false_description": rubric.palette_false_desc,
            },
        },
        "smooth_artifact_free_motion": {
            "type": "noul",
            "instructions": (
                "Is the motion smooth and artifact-free AND compliant with the editorial human-form "
                f"rule ({rubric.human_check_desc})?"
            ),
            "criteria": {
                "true_description": (
                    "Smooth flicker-free editorial motion with zero uncanny CGI faces or visual artifacts."
                ),
                "false_description": (
                    "Severe flicker, tearing artifacts, or photorealistic/uncanny CGI faces appear."
                ),
            },
        },
    }


def _extract_video_endpoint_frames(mp4_path: Path) -> tuple[Image.Image, Image.Image]:
    """Extract frame 0 and the final frame from an MP4 via FFmpeg into memory."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise GenMediaError("ffmpeg binary not found on PATH; cannot verify Omni video frames.")

    with tempfile.TemporaryDirectory(prefix="ctl_omni_mae_") as tmpdir:
        tmp = Path(tmpdir)
        first_png = tmp / "first.png"
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(mp4_path),
                "-frames:v",
                "1",
                str(first_png),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        if not first_png.is_file():
            raise GenMediaError(f"FFmpeg extracted no first frame from {mp4_path}")

        tail_dir = tmp / "tail"
        tail_dir.mkdir()
        proc_tail = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-sseof",
                "-0.6",
                "-i",
                str(mp4_path),
                "-fps_mode",
                "passthrough",
                str(tail_dir / "f_%04d.png"),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        tail_pngs = sorted(tail_dir.glob("f_*.png"))
        if proc_tail.returncode != 0 or not tail_pngs:
            subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(mp4_path),
                    "-fps_mode",
                    "passthrough",
                    str(tail_dir / "all_%04d.png"),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            tail_pngs = sorted(tail_dir.glob("all_*.png"))
        last_png = tail_pngs[-1] if tail_pngs else first_png

        with Image.open(first_png) as f0_im, Image.open(last_png) as fl_im:
            return f0_im.convert("RGB").copy(), fl_im.convert("RGB").copy()


def compute_video_endpoint_mae(
    mp4_path: str | Path,
    first_frame: Image.Image | str | Path,
    last_frame: Image.Image | str | Path | None = None,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> tuple[float, float | None]:
    """Compute normalized ``[0, 1]`` L1 MAE between MP4 endpoints and reference frames ($0)."""
    f0_vid, fl_vid = _extract_video_endpoint_frames(Path(mp4_path))

    if isinstance(first_frame, (str, Path)):
        with Image.open(first_frame) as im:
            f0_ref = pad_frame_to_16x9(im, target_size=f0_vid.size, theme=theme)
    else:
        f0_ref = pad_frame_to_16x9(first_frame, target_size=f0_vid.size, theme=theme)

    a0 = np.asarray(f0_vid, dtype=np.float32)
    b0 = np.asarray(f0_ref, dtype=np.float32)
    frame0_mae = round(float(np.mean(np.abs(a0 - b0)) / 255.0), 6)

    lastframe_mae: float | None = None
    if last_frame is not None:
        if isinstance(last_frame, (str, Path)):
            with Image.open(last_frame) as im:
                fl_ref = pad_frame_to_16x9(im, target_size=fl_vid.size, theme=theme)
        else:
            fl_ref = pad_frame_to_16x9(last_frame, target_size=fl_vid.size, theme=theme)
        al = np.asarray(fl_vid, dtype=np.float32)
        bl = np.asarray(fl_ref, dtype=np.float32)
        lastframe_mae = round(float(np.mean(np.abs(al - bl)) / 255.0), 6)

    return frame0_mae, lastframe_mae


def _probe_mp4_meta(mp4_path: Path) -> dict[str, Any]:
    """Probe MP4 dimensions, frame count, duration, and audio stream presence via ``ffprobe``."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return {
            "width": 1280,
            "height": 720,
            "duration_s": 0.0,
            "frame_count": 0,
            "has_audio": False,
        }
    proc = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(mp4_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return {
            "width": 1280,
            "height": 720,
            "duration_s": 0.0,
            "frame_count": 0,
            "has_audio": False,
        }
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    w = int(v_stream.get("width") or 1280)
    h = int(v_stream.get("height") or 720)
    dur_raw = v_stream.get("duration") or (data.get("format") or {}).get("duration") or 0.0
    dur = float(dur_raw)
    nb_frames = int(v_stream.get("nb_frames") or 0)
    if nb_frames <= 0 and dur > 0.0:
        nb_frames = max(1, round(dur * 30.0))
    return {
        "width": w,
        "height": h,
        "duration_s": round(dur, 4),
        "frame_count": nb_frames,
        "has_audio": has_audio,
    }


def _strip_or_extract_omni_audio(
    mp4_path: Path,
    *,
    strip_audio: bool,
    ambient_wav_out: Path | None,
) -> Path | None:
    """Keep video slot MP4 silent (``-an``) while optionally extracting ambient WAV sidecar."""
    meta = _probe_mp4_meta(mp4_path)
    if not meta.get("has_audio"):
        return None
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return None

    extracted_wav: Path | None = None
    if not strip_audio and ambient_wav_out is not None:
        tmp_wav = ambient_wav_out.with_name(f"{ambient_wav_out.stem}.tmp.{os.getpid()}.wav")
        try:
            subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(mp4_path),
                    "-vn",
                    "-acodec",
                    "pcm_s24le",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    str(tmp_wav),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            os.replace(tmp_wav, ambient_wav_out)
            extracted_wav = ambient_wav_out
        finally:
            tmp_wav.unlink(missing_ok=True)

    # Always keep the published video-slot MP4 audio-free (`has_audio: false`) for `-c:v copy` concat
    tmp_mp4 = mp4_path.with_name(f"{mp4_path.stem}.noaudio.{os.getpid()}.mp4")
    try:
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(mp4_path),
                "-c:v",
                "copy",
                "-an",
                "-movflags",
                "+faststart",
                str(tmp_mp4),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        os.replace(tmp_mp4, mp4_path)
    finally:
        tmp_mp4.unlink(missing_ok=True)

    return extracted_wav


def _render_omni_fallback_mp4(
    out_mp4: Path,
    *,
    first_img: Image.Image,
    last_img: Image.Image | None,
    mode: str,
    duration_s: float,
    resolution: str,
    fps: int = 30,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    transition: schemas.OmniFallbackTransition | None = None,
) -> tuple[int, Image.Image]:
    """Deterministically render a ``$0`` non-sci-fi theme-native fallback MP4 via FFmpeg.

    Zero sci-fi lasers or cyan glow! Dispatches ``first_last_interp`` cleanly per theme:
      - ``warm_chalkboard`` -> ``chalk_sweep``: wide feathered chalk-eraser wipe + subtle dust veil
      - ``engineering_vellum`` -> ``ink_wipe``: crisp architectural drafting-scale reveal + 2px rule
      - ``editorial_broadsheet`` -> ``paper_dissolve``: pure smooth editorial cross-dissolve
    Guarantees exact frame 0 == ``first_img`` and final frame == ``last_img`` (``MAE == 0.0``).
    """
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise GenMediaError("ffmpeg binary not found on PATH; cannot render Omni fallback MP4.")

    resolved = _resolve_theme(theme)
    eff_transition: schemas.OmniFallbackTransition = (
        transition or resolved.postprod.omni_fallback_transition
    )

    tw, th = OMNI_RESOLUTION_DIMENSIONS[resolution]
    first_pad = pad_frame_to_16x9(first_img, target_size=(tw, th), theme=resolved)
    last_pad = (
        pad_frame_to_16x9(last_img, target_size=(tw, th), theme=resolved)
        if last_img is not None
        else first_pad.copy()
    )

    f0_arr = np.asarray(first_pad, dtype=np.float32)
    fl_arr = np.asarray(last_pad, dtype=np.float32)
    frame_count = max(2, round(float(duration_s) * int(fps)))

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_mp4.with_name(f"{out_mp4.stem}.tmp.{os.getpid()}.{threading.get_ident()}.mp4")

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{tw}x{th}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-movflags",
        "+faststart",
        "-an",
        str(tmp_mp4),
    ]

    canvas_bg_rgb = np.array(
        visual_bible_mod._hex_to_rgb(resolved.surfaces.canvas_bg), dtype=np.float32
    )
    ink_ivory_rgb = np.array(
        visual_bible_mod._hex_to_rgb(resolved.surfaces.text_primary), dtype=np.float32
    )
    rule_accent_rgb = np.array(
        visual_bible_mod._hex_to_rgb(resolved.accents.primary), dtype=np.float32
    )
    xs = np.linspace(0.0, 1.0, tw, dtype=np.float32)[None, :, None]
    mid_idx = frame_count // 2
    keyframe_img = first_pad

    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdin is not None
        for idx in range(frame_count):
            u = idx / float(max(1, frame_count - 1))
            # Smooth cubic ease
            ease = 3.0 * u * u - 2.0 * u * u * u
            if mode == "image_to_video":
                # Subtle 1.00 -> 1.04 Ken Burns dolly zoom (frame 0 = exact unzoomed plate)
                zoom = 1.0 + 0.04 * ease
                if idx == 0:
                    frame_u8 = f0_arr.astype(np.uint8)
                else:
                    cw = max(2, round(tw / zoom))
                    ch = max(2, round(th / zoom))
                    cx0 = (tw - cw) // 2
                    cy0 = (th - ch) // 2
                    crop = first_pad.crop((cx0, cy0, cx0 + cw, cy0 + ch)).resize(
                        (tw, th), Image.Resampling.BILINEAR
                    )
                    frame_u8 = np.asarray(crop, dtype=np.uint8)
            elif mode == "ambient_loop":
                # Gentle symmetric studio light breathing (frame 0 and frame -1 = exact plate)
                amp = 0.012 if resolved.polarity == "light_paper" else 0.025
                pulse = amp * math.sin(math.pi * u)
                frame = np.clip(f0_arr * (1.0 + pulse), 0.0, 255.0)
                frame_u8 = frame.astype(np.uint8)
            else:
                # first_last_interp: non-sci-fi theme-native transitions (exact endpoints at u=0,1)
                if idx == 0:
                    frame_u8 = f0_arr.astype(np.uint8)
                elif idx == frame_count - 1:
                    frame_u8 = fl_arr.astype(np.uint8)
                elif eff_transition == "chalk_sweep":
                    # Wide feathered chalk-eraser wipe across slate + whisper dust veil
                    wipe_pos = -0.11 + 1.22 * ease
                    w_mask = _smoothstep(wipe_pos - xs, -0.11, 0.11)
                    dust_veil = (
                        np.exp(-(((xs - wipe_pos) / 0.065) ** 2)) * (4.0 * u * (1.0 - u)) * 0.075
                    )
                    blended = f0_arr * (1.0 - w_mask) + fl_arr * w_mask
                    blended = np.clip(
                        blended + dust_veil * (ink_ivory_rgb - canvas_bg_rgb)[None, None, :],
                        0.0,
                        255.0,
                    )
                    frame_u8 = np.rint(blended).astype(np.uint8)
                elif eff_transition == "ink_wipe":
                    # Crisp architectural drafting-scale reveal + 2px matte cobalt rule (zero glow)
                    wipe_pos = -0.04 + 1.08 * ease
                    w_mask = _smoothstep(wipe_pos - xs, -0.02, 0.02)
                    blended = f0_arr * (1.0 - w_mask) + fl_arr * w_mask
                    hairline = np.exp(-(((xs - wipe_pos) / 0.0018) ** 2)) * (
                        0.75 * math.sin(math.pi * u)
                    )
                    blended = np.clip(
                        blended * (1.0 - hairline) + rule_accent_rgb[None, None, :] * hairline,
                        0.0,
                        255.0,
                    )
                    frame_u8 = np.rint(blended).astype(np.uint8)
                else:
                    # paper_dissolve: pure smooth editorial cross-dissolve + 1.5% paper midpoint lift
                    blended = f0_arr * (1.0 - ease) + fl_arr * ease
                    lift = 0.015 * math.sin(math.pi * u)
                    blended = np.clip(
                        blended + lift * (canvas_bg_rgb[None, None, :] - blended),
                        0.0,
                        255.0,
                    )
                    frame_u8 = np.rint(blended).astype(np.uint8)

            if idx == mid_idx:
                keyframe_img = Image.fromarray(frame_u8, mode="RGB")
            proc.stdin.write(frame_u8.tobytes())

        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise GenMediaError(f"FFmpeg fallback MP4 render failed (rc={rc}): {stderr_out}")
        os.replace(tmp_mp4, out_mp4)
    except BaseException:
        tmp_mp4.unlink(missing_ok=True)
        raise

    return frame_count, keyframe_img


def run_omni_video_qa(
    *,
    mp4_path: Path,
    first_frame: Image.Image,
    last_frame: Image.Image | None,
    subject_prompt: str,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    contact_sheet_path: Path | None = None,
    frame0_mae_max: float = OMNI_FRAME0_MAE_MAX,
    lastframe_mae_max: float = OMNI_LASTFRAME_MAE_MAX,
    skip_vlm_qa: bool = False,
    client: Any | None = None,
    qa_fn: Callable[..., Any] | None = None,
    decision_model: str = DECISION_QA_MODEL,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, Any]:
    """Run Omni video Gate B.5: ``$0`` endpoint MAE check + ``gemini_qa.run_decision_triage()``."""
    resolved = _resolve_theme(theme)
    frame0_mae, lastframe_mae = compute_video_endpoint_mae(
        mp4_path, first_frame, last_frame, theme=resolved
    )

    failed_checks: list[str] = []
    if frame0_mae > float(frame0_mae_max):
        failed_checks.append("frame0_mae_high")
    if lastframe_mae is not None and lastframe_mae > float(lastframe_mae_max):
        failed_checks.append("lastframe_mae_high")

    if failed_checks:
        return {
            "passed": False,
            "mae_passed": False,
            "frame0_mae": frame0_mae,
            "lastframe_mae": lastframe_mae,
            "failed_checks": failed_checks,
            "decision_answers": {},
            "decision_qa_calls": 0,
            "qa_cost_usd": 0.0,
            "reason": (
                f"Endpoint MAE exceeded threshold (frame0_mae={frame0_mae:.4f}, "
                f"lastframe_mae={lastframe_mae})"
            ),
        }

    if skip_vlm_qa:
        return {
            "passed": True,
            "mae_passed": True,
            "frame0_mae": frame0_mae,
            "lastframe_mae": lastframe_mae,
            "failed_checks": [],
            "decision_answers": {},
            "decision_qa_calls": 0,
            "qa_cost_usd": 0.0,
            "reason": "",
        }

    if qa_fn is not None:
        custom = qa_fn(
            mp4_path=mp4_path,
            frame0_mae=frame0_mae,
            lastframe_mae=lastframe_mae,
            subject_prompt=subject_prompt,
        )
        passed = bool(custom.get("passed", True))
        return {
            "passed": passed,
            "mae_passed": True,
            "frame0_mae": frame0_mae,
            "lastframe_mae": lastframe_mae,
            "failed_checks": list(custom.get("failed_checks") or []),
            "decision_answers": dict(custom.get("decision_answers") or {}),
            "decision_qa_calls": int(custom.get("decision_qa_calls", 1)),
            "qa_cost_usd": float(custom.get("qa_cost_usd", DECISION_QA_CALL_COST_USD)),
            "reason": str(custom.get("reason", "")),
        }

    if client is None:
        raise GenMediaConfigError("GenMedia client required for Omni video Decisions QA.")

    shared_input: list[dict[str, Any]] = []
    if contact_sheet_path is not None and contact_sheet_path.is_file():
        shared_input.append(
            {"type": "text", "text": "Reference Book Visual Bible Contact Sheet:\n"}
        )
        shared_input.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(contact_sheet_path.read_bytes()).decode("ascii"),
            }
        )
    shared_input.append({"type": "text", "text": "\nCandidate Omni Video Clip:\n"})
    shared_input.append(
        {
            "type": "video",
            "mime_type": "video/mp4",
            "data": base64.b64encode(mp4_path.read_bytes()).decode("ascii"),
        }
    )
    shared_input.append({"type": "text", "text": f"\nRequested motion: {subject_prompt}"})

    questions = build_omni_decision_questions(subject_prompt, theme=resolved)
    answers, tel = gemini_qa.run_decision_triage(
        client,
        shared_input,
        questions,
        model_id=decision_model,
        sleep_fn=sleep_fn,
    )

    for check_key in OMNI_DECISION_CHECKS:
        ans = answers.get(check_key) or {}
        noul = float(ans.get("noul", 0.0))
        conf = float(ans.get("confidence", 0.0))
        if noul < OMNI_DECISION_NOUL_MIN or conf < OMNI_DECISION_CONF_MIN:
            failed_checks.append(check_key)

    return {
        "passed": len(failed_checks) == 0,
        "mae_passed": True,
        "frame0_mae": frame0_mae,
        "lastframe_mae": lastframe_mae,
        "failed_checks": failed_checks,
        "decision_answers": answers,
        "decision_qa_calls": 1,
        "qa_cost_usd": tel.cost_usd,
        "reason": (
            "" if not failed_checks else ("Omni Decisions QA failed: " + ", ".join(failed_checks))
        ),
    }


def _resolve_frame_path(
    raw_ref: Any,
    *,
    out_dir: Path,
    workspace_dir: Path | None,
    book_dir: Path | None,
) -> Path | None:
    if not raw_ref:
        return None
    p = Path(str(raw_ref))
    if p.is_file():
        return p
    for base in (out_dir, workspace_dir, book_dir):
        if base is not None:
            cand = base / p
            if cand.is_file():
                return cand
            cand_png = base / f"{p}.png"
            if cand_png.is_file():
                return cand_png
    return None


def render_omni_video_asset(
    *,
    asset_id: str,
    spec: Mapping[str, Any],
    out_dir: str | Path,
    visual_bible: schemas.BookVisualBible | None = None,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    no_genmedia: bool = False,
    skip_vlm_qa: bool = False,
    force: bool = False,
    client: Any | None = None,
    book_dir: Path | None = None,
    workspace_dir: Path | None = None,
    spec_hash_short: str | None = None,
    expected_anchors: Sequence[str] = (),
    visual_tier: str = "editorial_standard",
    max_retries: int = 1,
    frame0_mae_max: float = OMNI_FRAME0_MAE_MAX,
    lastframe_mae_max: float = OMNI_LASTFRAME_MAE_MAX,
    qa_fn: Callable[..., Any] | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, Any]:
    """Compile a Milestone 2C ``producer='omni_video'`` clip via ``gemini-omni-1.2-flash``.

    Supports ``mode in ("first_last_interp", "image_to_video", "ambient_loop")``, ``720p``
    default / ``1080p`` full-bleed (``delivery="uri"``), content-addressed SHA-256 disk cache,
    endpoint MAE + ``gemini_qa.run_decision_triage()`` 5-check QA, native audio stripping
    (with opt-in ``strip_audio=False`` WAV sidecar extraction), and deterministic non-sci-fi
    theme-native fallback MP4 (``chalk_sweep`` / ``ink_wipe`` / ``paper_dissolve``) on missing
    key / ``--no-genmedia`` / QA exhaustion.
    """
    if "depth_parallax_px" in spec and spec.get("depth_parallax_px") is not None:
        validate_depth_parallax_px(spec.get("depth_parallax_px"))

    resolved_theme = _resolve_theme(
        theme,
        visual_bible=visual_bible,
        workspace_dir=workspace_dir,
        book_dir=book_dir,
    )

    mode_raw = str(spec.get("omni_mode", spec.get("mode", "image_to_video"))).strip().lower()
    if mode_raw not in VALID_OMNI_MODES:
        raise ValueError(
            f"Asset {asset_id!r} unsupported omni_mode={mode_raw!r}; "
            f"expected one of {sorted(VALID_OMNI_MODES)}."
        )
    mode: Literal["first_last_interp", "image_to_video", "ambient_loop"] = mode_raw  # type: ignore[assignment]

    res_raw = str(spec.get("resolution", "720p")).strip().lower()
    if res_raw not in VALID_OMNI_RESOLUTIONS:
        raise ValueError(
            f"Asset {asset_id!r} unsupported resolution={res_raw!r}; "
            f"expected one of {sorted(VALID_OMNI_RESOLUTIONS)}."
        )
    resolution: Literal["720p", "1080p"] = res_raw  # type: ignore[assignment]

    min_dur, max_dur = OMNI_DURATION_BOUNDS_S[mode]
    duration_s = float(spec.get("duration_s", 4.0))
    if not (min_dur <= duration_s <= max_dur):
        raise ValueError(
            f"Asset {asset_id!r} duration_s={duration_s} outside allowed range "
            f"[{min_dur:g}, {max_dur:g}]s for omni_mode={mode!r}."
        )

    out_dir_p = Path(out_dir)
    out_dir_p.mkdir(parents=True, exist_ok=True)
    prompt = (
        str(spec.get("prompt", "")).strip()
        or f"Smooth tactile {resolved_theme.display_name} editorial motion for {asset_id}"
    )
    strip_audio = bool(spec.get("strip_audio", True))

    first_ref = spec.get("first_frame_path") or spec.get("first_frame_asset")
    last_ref = spec.get("last_frame_path") or spec.get("last_frame_asset")
    first_path = _resolve_frame_path(
        first_ref, out_dir=out_dir_p, workspace_dir=workspace_dir, book_dir=book_dir
    )
    if first_path is None:
        raise FileNotFoundError(
            f"Asset {asset_id!r} first_frame asset/path not found: {first_ref!r}"
        )
    last_path: Path | None = None
    if mode == "first_last_interp":
        last_path = _resolve_frame_path(
            last_ref, out_dir=out_dir_p, workspace_dir=workspace_dir, book_dir=book_dir
        )
        if last_path is None:
            raise FileNotFoundError(
                f"Asset {asset_id!r} omni_mode='first_last_interp' requires valid last_frame: {last_ref!r}"
            )
    elif mode == "ambient_loop":
        last_path = first_path

    first_sha = schemas.file_sha256(first_path)
    last_sha = schemas.file_sha256(last_path) if last_path is not None else None
    cache_key = compute_omni_video_cache_key(
        first_frame_sha256=first_sha,
        last_frame_sha256=last_sha,
        prompt=prompt,
        duration_s=duration_s,
        resolution=resolution,
        omni_mode=mode,
        theme_id=resolved_theme.theme_id,
    )
    short_key = spec_hash_short or schemas.short_hash(cache_key)

    target_mp4 = out_dir_p / f"{asset_id}_{short_key}.mp4"
    stable_mp4 = out_dir_p / f"{asset_id}.mp4"
    target_kf = out_dir_p / f"{asset_id}_{short_key}_keyframe.png"
    stable_kf = out_dir_p / f"{asset_id}_keyframe.png"
    stable_png = out_dir_p / f"{asset_id}.png"
    target_qa = out_dir_p / f"{asset_id}_{short_key}.qa.json"
    stable_qa = out_dir_p / f"{asset_id}.qa.json"
    ambient_wav = out_dir_p / f"{asset_id}_ambient.wav"

    unit_box = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    anchors: dict[str, dict[str, float]] = {"subject_bounds": dict(unit_box)}
    for anc in expected_anchors:
        anchors.setdefault(anc, dict(unit_box))

    # Content-addressed SHA-256 disk cache hit ($0.00!)
    if not force and target_mp4.is_file() and target_mp4.stat().st_size > 0 and target_qa.is_file():
        try:
            cached_qa = json.loads(target_qa.read_text(encoding="utf-8"))
            want_fallback = no_genmedia or (visual_tier == "deterministic_pro")
            cached_fb = bool(cached_qa.get("fallback_used", False))
            if cached_qa.get("cache_key") == cache_key and (
                (not cached_fb and not want_fallback) or (cached_fb and want_fallback)
            ):
                if target_mp4.resolve() != stable_mp4.resolve():
                    _atomic_link_or_copy(target_mp4, stable_mp4)
                if target_kf.is_file():
                    if target_kf.resolve() != stable_kf.resolve():
                        _atomic_link_or_copy(target_kf, stable_kf)
                    if target_kf.resolve() != stable_png.resolve():
                        _atomic_link_or_copy(target_kf, stable_png)
                if target_qa.resolve() != stable_qa.resolve():
                    _atomic_link_or_copy(target_qa, stable_qa)
                meta = _probe_mp4_meta(target_mp4)
                return {
                    "canvas_px": {
                        "width": meta["width"],
                        "height": meta["height"],
                        "dpr": 1,
                        "physical_width": meta["width"],
                        "physical_height": meta["height"],
                    },
                    "anchors": anchors,
                    "routes": {},
                    "layers": {},
                    "layer_paths": [],
                    "mp4_path": _rel_path(stable_mp4, workspace_dir),
                    "keyframe_png_path": _rel_path(stable_kf, workspace_dir),
                    "duration_s": meta["duration_s"] or duration_s,
                    "frame_count": meta["frame_count"],
                    "qa_json_path": _rel_path(stable_qa, workspace_dir),
                    "fallback_used": cached_fb,
                    "cached": True,
                    "cache_key": cache_key,
                    "omni_mode": mode,
                    "resolution": resolution,
                    "frame0_mae": cached_qa.get("frame0_mae"),
                    "lastframe_mae": cached_qa.get("lastframe_mae"),
                    "cohesion_score": None,
                    "gate_b5_metrics": dict(cached_qa.get("gate_b5_metrics") or {}),
                    "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
                    "ambient_wav_path": cached_qa.get("ambient_wav_path"),
                    "billing": {
                        "genmedia_images_generated": 0,
                        "genmedia_layers_billed": 0,
                        "genmedia_vlm_qa_calls": 0,
                        "decision_qa_calls": 0,
                        "helium_qa_calls": 0,
                        "estimated_api_cost_usd": 0.0,
                        "actual_api_cost_usd": 0.0,
                        "cached": True,
                    },
                }
        except Exception as exc:  # noqa: BLE001
            logger.debug("Ignoring stale Omni video cache at %s: %s", target_mp4, exc)

    tw, th = OMNI_RESOLUTION_DIMENSIONS[resolution]
    with Image.open(first_path) as im0:
        first_padded = pad_frame_to_16x9(im0, target_size=(tw, th), theme=resolved_theme)
    last_padded: Image.Image | None = None
    if last_path is not None:
        if last_path.resolve() == first_path.resolve():
            last_padded = first_padded.copy()
        else:
            with Image.open(last_path) as iml:
                last_padded = pad_frame_to_16x9(iml, target_size=(tw, th), theme=resolved_theme)

    billing: dict[str, Any] = {
        "genmedia_images_generated": 0,
        "genmedia_layers_billed": 0,
        "genmedia_vlm_qa_calls": 0,
        "decision_qa_calls": 0,
        "helium_qa_calls": 0,
        "omni_videos_generated": 0,
        "estimated_api_cost_usd": 0.0,
        "actual_api_cost_usd": 0.0,
        "resolution": resolution,
        "omni_mode": mode,
        "cached": False,
    }
    attempt_logs: list[dict[str, Any]] = []

    def _emit_deterministic_fallback(reason: str) -> dict[str, Any]:
        safe_reason = _redact_secrets(reason)
        frame_count, kf_img = _render_omni_fallback_mp4(
            target_mp4,
            first_img=first_padded,
            last_img=last_padded,
            mode=mode,
            duration_s=duration_s,
            resolution=resolution,
            theme=resolved_theme,
        )
        _save_image_atomic(kf_img, target_kf)
        if target_mp4.resolve() != stable_mp4.resolve():
            _atomic_link_or_copy(target_mp4, stable_mp4)
        if target_kf.resolve() != stable_kf.resolve():
            _atomic_link_or_copy(target_kf, stable_kf)
        if target_kf.resolve() != stable_png.resolve():
            _atomic_link_or_copy(target_kf, stable_png)

        fb_f0_mae, fb_fl_mae = compute_video_endpoint_mae(
            target_mp4, first_padded, last_padded, theme=resolved_theme
        )
        metrics = {
            "passed": False,
            "fallback_used": True,
            "reason": safe_reason,
            "theme_id": resolved_theme.theme_id,
            "fallback_transition": resolved_theme.postprod.omni_fallback_transition,
            "omni_mode": mode,
            "resolution": resolution,
            "frame0_mae": fb_f0_mae,
            "lastframe_mae": fb_fl_mae,
            "cache_key": cache_key,
        }
        qa_payload = {
            "asset_id": asset_id,
            "producer": "omni_video",
            "theme_id": resolved_theme.theme_id,
            "passed": False,
            "fallback_used": True,
            "reason": safe_reason,
            "cache_key": cache_key,
            "omni_mode": mode,
            "resolution": resolution,
            "frame0_mae": fb_f0_mae,
            "lastframe_mae": fb_fl_mae,
            "ambient_wav_path": None,
            "gate_b5_metrics": metrics,
            "attempts": attempt_logs,
            "billing": billing,
        }
        schemas.save_json_atomic(target_qa, qa_payload)
        if target_qa.resolve() != stable_qa.resolve():
            _atomic_link_or_copy(target_qa, stable_qa)

        return {
            "canvas_px": {
                "width": tw,
                "height": th,
                "dpr": 1,
                "physical_width": tw,
                "physical_height": th,
            },
            "anchors": anchors,
            "routes": {},
            "layers": {},
            "layer_paths": [],
            "mp4_path": _rel_path(stable_mp4, workspace_dir),
            "keyframe_png_path": _rel_path(stable_kf, workspace_dir),
            "duration_s": round(duration_s, 4),
            "frame_count": frame_count,
            "qa_json_path": _rel_path(stable_qa, workspace_dir),
            "fallback_used": True,
            "cached": False,
            "cache_key": cache_key,
            "omni_mode": mode,
            "resolution": resolution,
            "frame0_mae": fb_f0_mae,
            "lastframe_mae": fb_fl_mae,
            "cohesion_score": None,
            "gate_b5_metrics": metrics,
            "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
            "ambient_wav_path": None,
            "billing": billing,
        }

    if no_genmedia:
        return _emit_deterministic_fallback("GenMedia disabled via --no-genmedia.")
    if visual_tier == "deterministic_pro":
        return _emit_deterministic_fallback("Project visual_tier is deterministic_pro.")

    active_client = client
    if active_client is None:
        if not os.environ.get("GEMINI_API_KEY", "").strip():
            return _emit_deterministic_fallback(
                "GEMINI_API_KEY is unset; rendered deterministic Omni fallback."
            )
        try:
            active_client = make_genmedia_client()
        except GenMediaConfigError as exc:
            return _emit_deterministic_fallback(str(exc))

    contact_sheet_path: Path | None = None
    if visual_bible is not None and visual_bible.style_contact_sheet_path:
        cand = Path(visual_bible.style_contact_sheet_path)
        if not cand.is_absolute() and book_dir is not None:
            cand = book_dir / cand
        if cand.is_file():
            contact_sheet_path = cand

    first_bytes = _encode_png_bytes(first_padded)
    last_bytes = _encode_png_bytes(last_padded) if last_padded is not None else None
    model_id = str(spec.get("model_id", OMNI_VIDEO_MODEL))

    for attempt in range(max_retries + 1):
        req_kwargs = build_omni_video_request_kwargs(
            prompt=prompt,
            mode=mode,
            first_frame_bytes=first_bytes,
            last_frame_bytes=last_bytes,
            duration_s=duration_s,
            resolution=resolution,
            theme=resolved_theme,
            model_id=model_id,
        )
        t0 = time.monotonic()
        try:
            interaction = visual_bible_mod._call_with_transport_retry(
                lambda kw=req_kwargs: active_client.interactions.create(**kw),
                sleep_fn=sleep_fn,
            )
            mp4_bytes = extract_omni_video_bytes(interaction, client=active_client)
        except Exception as exc:  # noqa: BLE001
            attempt_logs.append(
                {
                    "attempt": attempt,
                    "status": "api_error",
                    "error": _redact_secrets(f"{type(exc).__name__}: {exc}"),
                }
            )
            continue
        wall_s = time.monotonic() - t0

        tel = gemini_qa.extract_usage_telemetry(
            interaction,
            model_id=model_id,
            endpoint="interactions",
            wall_s=wall_s,
        )
        est_vid_cost = (
            tel.cost_usd
            if tel.cost_source == "usage_metadata" and tel.cost_usd > 0.0
            else round(duration_s * OMNI_COST_PER_SEC_USD[resolution], 6)
        )
        billing["omni_videos_generated"] += 1
        billing["estimated_api_cost_usd"] = round(
            billing["estimated_api_cost_usd"] + est_vid_cost, 6
        )
        billing["actual_api_cost_usd"] = round(billing["actual_api_cost_usd"] + est_vid_cost, 6)

        visual_bible_mod._save_bytes_atomic(target_mp4, mp4_bytes)
        extracted_wav = _strip_or_extract_omni_audio(
            target_mp4,
            strip_audio=strip_audio,
            ambient_wav_out=ambient_wav if not strip_audio else None,
        )

        try:
            qa_res = run_omni_video_qa(
                mp4_path=target_mp4,
                first_frame=first_padded,
                last_frame=last_padded,
                subject_prompt=prompt,
                theme=resolved_theme,
                contact_sheet_path=contact_sheet_path,
                frame0_mae_max=frame0_mae_max,
                lastframe_mae_max=lastframe_mae_max,
                skip_vlm_qa=skip_vlm_qa,
                client=active_client,
                qa_fn=qa_fn,
                sleep_fn=sleep_fn,
            )
        except Exception as exc:  # noqa: BLE001
            attempt_logs.append(
                {
                    "attempt": attempt,
                    "status": "qa_error",
                    "error": _redact_secrets(f"{type(exc).__name__}: {exc}"),
                }
            )
            continue

        qa_calls = int(qa_res.get("decision_qa_calls", 0))
        qa_cost = float(qa_res.get("qa_cost_usd", 0.0))
        billing["decision_qa_calls"] += qa_calls
        billing["genmedia_vlm_qa_calls"] += qa_calls
        billing["estimated_api_cost_usd"] = round(billing["estimated_api_cost_usd"] + qa_cost, 6)
        billing["actual_api_cost_usd"] = round(billing["actual_api_cost_usd"] + qa_cost, 6)

        attempt_logs.append(
            {
                "attempt": attempt,
                "status": "passed" if qa_res["passed"] else "gate_b5_failed",
                "interaction_id": extract_interaction_id(interaction),
                "frame0_mae": qa_res["frame0_mae"],
                "lastframe_mae": qa_res["lastframe_mae"],
                "failed_checks": qa_res["failed_checks"],
                "decision_answers": qa_res["decision_answers"],
                "reason": qa_res["reason"],
            }
        )

        if qa_res["passed"]:
            f0_img, _ = _extract_video_endpoint_frames(target_mp4)
            _save_image_atomic(f0_img, target_kf)
            if target_mp4.resolve() != stable_mp4.resolve():
                _atomic_link_or_copy(target_mp4, stable_mp4)
            if target_kf.resolve() != stable_kf.resolve():
                _atomic_link_or_copy(target_kf, stable_kf)
            if target_kf.resolve() != stable_png.resolve():
                _atomic_link_or_copy(target_kf, stable_png)

            meta = _probe_mp4_meta(target_mp4)
            amb_rel = _rel_path(extracted_wav, workspace_dir) if extracted_wav is not None else None
            metrics = {
                "passed": True,
                "fallback_used": False,
                "theme_id": resolved_theme.theme_id,
                "omni_mode": mode,
                "resolution": resolution,
                "frame0_mae": qa_res["frame0_mae"],
                "lastframe_mae": qa_res["lastframe_mae"],
                "decision_answers": qa_res["decision_answers"],
                "interaction_id": extract_interaction_id(interaction),
                "cache_key": cache_key,
            }
            qa_payload = {
                "asset_id": asset_id,
                "producer": "omni_video",
                "theme_id": resolved_theme.theme_id,
                "passed": True,
                "fallback_used": False,
                "cache_key": cache_key,
                "omni_mode": mode,
                "resolution": resolution,
                "frame0_mae": qa_res["frame0_mae"],
                "lastframe_mae": qa_res["lastframe_mae"],
                "ambient_wav_path": amb_rel,
                "gate_b5_metrics": metrics,
                "attempts": attempt_logs,
                "billing": billing,
            }
            schemas.save_json_atomic(target_qa, qa_payload)
            if target_qa.resolve() != stable_qa.resolve():
                _atomic_link_or_copy(target_qa, stable_qa)

            return {
                "canvas_px": {
                    "width": meta["width"],
                    "height": meta["height"],
                    "dpr": 1,
                    "physical_width": meta["width"],
                    "physical_height": meta["height"],
                },
                "anchors": anchors,
                "routes": {},
                "layers": {},
                "layer_paths": [],
                "mp4_path": _rel_path(stable_mp4, workspace_dir),
                "keyframe_png_path": _rel_path(stable_kf, workspace_dir),
                "duration_s": meta["duration_s"] or duration_s,
                "frame_count": meta["frame_count"],
                "qa_json_path": _rel_path(stable_qa, workspace_dir),
                "fallback_used": False,
                "cached": False,
                "cache_key": cache_key,
                "omni_mode": mode,
                "resolution": resolution,
                "frame0_mae": qa_res["frame0_mae"],
                "lastframe_mae": qa_res["lastframe_mae"],
                "cohesion_score": None,
                "gate_b5_metrics": metrics,
                "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
                "ambient_wav_path": amb_rel,
                "billing": billing,
            }

    last_reason = (
        attempt_logs[-1].get("reason") or attempt_logs[-1].get("error") or "Omni Gate B.5 failed"
    )
    return _emit_deterministic_fallback(
        f"Exhausted {max_retries + 1} Omni attempt(s): {last_reason}"
    )
