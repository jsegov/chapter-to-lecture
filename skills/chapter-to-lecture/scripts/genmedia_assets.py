"""Native ``gemini-nano-banana-3`` GenMedia producer, 5-stage unification baker & Gate B.5 QA.

Imported by ``render_assets.py`` for V4/V5 ``editorial_standard`` assets
(``producer in ("editorial_plate", "icon_emblem")``).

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
  2. 5-stage deterministic unification baker (``postprocess_genmedia_plate``, pure Pillow + NumPy):
     - Stage 1: Opaque dark-floor toe (``RGB < 14 -> #06090F``) + 44px feathered edge vignette
       (``#080C14``), OR RGBA micro-alpha fringe cleanup (``alpha < 8 -> 0``) + matte de-fringing.
     - Stage 2: Soft luminance ceiling (``peak <= 0.86``, ``mean <= 0.34``).
     - Stage 3: Gentle chromatic pull (``strength=0.25``) toward canonical ``_C`` accents while
       leaving dark neutral obsidian untouched.
     - Stage 4: Dynamic saturation pre-compensation (``1.0 / saturation_boost``).
     - Stage 5: Tight non-empty alpha bounding box (``alpha >= 16``) as ``NormalizedBox``.
  3. Gate B.5 automated cohesion QA & clean fallback (``run_gate_b5_qa``):
     - Stage 1: Free deterministic NumPy telemetry short-circuit (``$0.00``).
     - Stage 2: Fast zero-output ``gemini-decision-2`` 7-question typed triage auto-accept path.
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
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image
from pydantic import BaseModel, Field

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import gemini_qa
import schemas
import visual_bible as visual_bible_mod

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants, Pricing & Locked Aesthetic Parameters
# ---------------------------------------------------------------------------

GENMEDIA_MODEL = gemini_qa.GEMINI_NB3_MODEL
VLM_QA_MODEL = gemini_qa.GEMINI_CRITIC_MODEL
DECISION_QA_MODEL = gemini_qa.GEMINI_DECISION_MODEL
GENMEDIA_TIMEOUT_MS = 300_000
MAX_NB3_REFERENCE_IMAGES = 14
MAX_NB3_LAYERS = 6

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

# Canonical 6 _C accent target hues in degrees [0, 360):
# coral #FC6255, amber #FFFF00, emerald #83C167, teal #5CD0B3, cyan #58C4DD, purple #9A72AC
CANONICAL_ACCENT_HUES_DEG: tuple[float, ...] = (4.7, 60.0, 101.3, 165.0, 191.3, 281.4)

DEFAULT_BIBLE_REFERENCE_ORDER: tuple[schemas.VisualBiblePlateId, ...] = (
    "ref_world_isometric",
    "ref_metaphor_object",
    "ref_human_silhouette",
)

STRICT_ZERO_TEXT_CLAUSE = (
    "HARD BAN: zero text, zero letters, zero numbers, zero typography, zero labels, "
    "zero captions, zero logos, zero watermarks."
)

# Gate B.5 thresholds (locked to V4/V5 Tier 2 spec)
GATE_B5_POST_GAMUT_MIN = 0.82
GATE_B5_PRE_GAMUT_MIN = 0.65
GATE_B5_PRE_LUMA_MAX = 0.62
GATE_B5_POST_LUMA_MAX = 0.34
GATE_B5_POST_PEAK_MAX = 0.86
GATE_B5_BLACK_FLOOR_MAX = 0.045
GATE_B5_RGBA_OPAQUE_MIN = 0.02
GATE_B5_RGBA_OPAQUE_MAX = 0.92
GATE_B5_COHESION_MIN = 4.0

# Gate B.5 Stage 2 `gemini-decision-2` auto-accept fast-path thresholds (Spec 1 §2.3)
DECISION_TEXT_NOUL_MAX = 0.20
DECISION_TEXT_CONF_MIN = 0.80
DECISION_BINARY_NOUL_MIN = 0.75
DECISION_BINARY_CONF_MIN = 0.70
DECISION_COHESION_SCORE_MIN = GATE_B5_COHESION_MIN

_COHESION_BINARY_FLAGS: tuple[str, ...] = (
    "bas_obsidian_palette_match",
    "bas_accent_restraint",
    "bas_no_uncanny_faces",
    "dsg_subject_matches_prompt",
    "gqm_clean_edges_no_artifacts",
)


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
    bas_obsidian_palette_match: bool = True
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


def _clinical_geometric_rewrite(prompt: str) -> str:
    """Reframe a prompt into strictly abstract geometric obsidian architecture after safety block."""
    return (
        "Strictly abstract minimalist technical geometry only: matte dark-obsidian architectural "
        "prisms, calibration rings, and luminous optical glass conduits on deep void #06090F. "
        "NO human bodies, NO faces, NO organic anatomy, NO weapons, NO sensitive imagery. "
        f"{STRICT_ZERO_TEXT_CLAUSE} "
        f"Abstract visual metaphor derived from: {prompt}"
    )


def load_reference_plate_images(
    visual_bible: schemas.BookVisualBible | None,
    *,
    book_dir: Path | None = None,
    spec: Mapping[str, Any] | None = None,
) -> list[tuple[str, str, bytes]]:
    """Load Bible + optional continuity reference PNGs (strictly capped at ``<= 14``).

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
        if len(refs) >= MAX_NB3_REFERENCE_IMAGES:
            return refs[:MAX_NB3_REFERENCE_IMAGES]

    extra_paths = spec_map.get("extra_reference_paths") or []
    for idx, raw_extra in enumerate(extra_paths):
        if len(refs) >= MAX_NB3_REFERENCE_IMAGES:
            break
        p = Path(str(raw_extra))
        if not p.is_absolute() and book_dir is not None:
            p = book_dir / p
        if p.is_file():
            refs.append(
                (f"continuity_ref_{idx + 1}", "Scene continuity visual anchor", p.read_bytes())
            )

    return refs[:MAX_NB3_REFERENCE_IMAGES]


def build_genmedia_prompt(
    *,
    spec: Mapping[str, Any],
    producer: str,
    visual_bible: schemas.BookVisualBible | None,
    layers: int = 1,
    transparent_rgba: bool = False,
    ref_roles: Sequence[tuple[str, str]] = (),
    retry_critique: str | None = None,
) -> str:
    """Assemble the locked style-prefix + negative-ban + subject prompt for NB3."""
    style_lock = (
        visual_bible.style_lock if visual_bible is not None else schemas.VisualBibleStyleLock()
    )
    sections: list[str] = [style_lock.immutable_prefix]

    if ref_roles:
        ref_lines = [
            f"REF {idx}: {rid} ({role})" for idx, (rid, role) in enumerate(ref_roles, start=1)
        ]
        sections.append("ATTACHED MASTER STYLE REFERENCES: " + "; ".join(ref_lines) + ".")

    subject = str(spec.get("prompt", "")).strip()
    if any(rid == "ref_human_silhouette" for rid, _ in ref_roles) or any(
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
        sections.append(f"ALLOWED ACCENTS: strictly restrict luminous highlights to {accents_str}.")

    if producer == "icon_emblem" or (layers == 1 and transparent_rgba):
        sections.append(
            "ALPHA ISOLATION: render a clean isolated subject on a fully transparent alpha canvas "
            "with NO floor plane, NO backdrop box, and NO cast shadow."
        )
    elif 2 <= layers <= MAX_NB3_LAYERS:
        layer_descs = spec.get("layer_descriptions") or []
        if layer_descs:
            desc_str = " | ".join(str(d) for d in layer_descs)
        else:
            desc_str = (
                "Layer 0: matte dark-obsidian environment backdrop; "
                f"Layer 1..Layer {layers - 1}: isolated foreground subject layers on transparent alpha"
            )
        sections.append(
            f"MULTI-LAYER DECOMPOSITION: Decompose this illustration into exactly {layers} "
            f"pixel-registered layers at identical canvas dimensions (Layer 0 .. Layer {layers - 1}): "
            f"Layer 0 = clean matte dark-obsidian environment/backdrop with foreground subjects removed; "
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
    model_id: str = GENMEDIA_MODEL,
) -> dict[str, Any]:
    """Construct verified ``google-genai>=3.0`` ``interactions.create`` kwargs for NB3.

    Enforces verified 2027 API contracts:
      - ``layers in range(1, 7)`` (``MAX_NB3_LAYERS = 6``).
      - ``layers == 1``: sets ``response_format["background"]`` to ``"transparent"`` or ``"opaque"``.
      - ``2 <= layers <= 6``: OMITS ``background`` so Layer 0 stays opaque obsidian while
        Layers ``1..N-1`` return full-canvas transparent RGBA cutouts.
      - Custom ``WIDTHxHEIGHT``: places ``image_size`` inside ``generation_config["image_config"]``
        and OMITS both ``aspect_ratio`` and ``image_size`` from ``response_format``.
      - Defaults ``thinking_level="medium"`` (configurable ``minimal`` / ``medium`` / ``high``).
      - Hard-bans ``service_tier="flex"`` (unsupported on ``gemini-nano-banana-3``); ``batch=True``
        warns and executes on Standard Interactions (stateless ``generateContent`` Batch uses
        ``build_nb3_generate_content_request`` + ``submit_nb3_batch_job``).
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

    capped_refs = list(ref_images_bytes)[:MAX_NB3_REFERENCE_IMAGES]
    parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for raw_png in capped_refs:
        parts.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(raw_png).decode("ascii"),
            }
        )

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
    }

    if service_tier is not None:
        kwargs["service_tier"] = service_tier

    if previous_interaction_id:
        kwargs["previous_interaction_id"] = previous_interaction_id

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
) -> dict[str, Any]:
    """Construct a canonical stateless ``generateContent`` payload for NB3 JSONL Batch (50% off).

    For custom ``WIDTHxHEIGHT`` dimensions, omits ``aspectRatio`` and sets
    ``imageSize: "<width>x<height>"`` per verified Gemini API ``ImageConfig`` contract.
    """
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
    hue_tolerance_deg: float = 26.0,
) -> float:
    """Compute fraction of active pixels in dark obsidian slate OR within ±26° of ``_C`` accents."""
    if not bool(active_mask.any()):
        return 0.0
    active_rgb = rgb[active_mask]
    h_deg, s, v = _rgb_to_hsv(active_rgb)

    # Dark obsidian slate includes low-sat dark tones (S < 0.28, V < 0.32) as well as
    # deep obsidian void pixels like #06090F / #080C14 where max-min chroma < 0.065.
    chroma = s * v
    is_dark_slate = (v < 0.32) & ((s < 0.28) | (chroma < 0.065))

    targets = np.array(CANONICAL_ACCENT_HUES_DEG, dtype=np.float32)
    diffs = np.abs(((targets[None, :] - h_deg[:, None] + 180.0) % 360.0) - 180.0)
    near_accent = (diffs.min(axis=-1) <= hue_tolerance_deg) & (s >= 0.10)

    in_gamut = is_dark_slate | near_accent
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
    saturation_boost: float = 1.30,
    vignette_feather_px: int = 44,
    black_floor_threshold: int = 14,
    peak_luma_cap: float = 0.86,
    mean_luma_max: float = 0.34,
    hue_pull_strength: float = 0.25,
    alpha_fringe_cutoff: int = 8,
    bbox_alpha_threshold: int = 16,
    apply_saturation_precomp: bool = True,
) -> tuple[Image.Image, BakerTelemetry]:
    """Run the 5-stage deterministic unification baker (pure Pillow + NumPy)."""
    rgba = np.asarray(src_img.convert("RGBA"))
    h, w = rgba.shape[:2]
    rgb = rgba[..., :3].astype(np.float32) / 255.0
    alpha = rgba[..., 3].astype(np.uint8).copy()

    # Pre-bake telemetry (for Gate B.5 severe-drift guard before LUT)
    pre_active = (
        (alpha >= bbox_alpha_threshold) if transparent_rgba else np.ones((h, w), dtype=bool)
    )
    if bool(pre_active.any()):
        pre_y = _rec709_luma(rgb)
        pre_mean_luma = float(pre_y[pre_active].mean())
        pre_gamut_share = _compute_gamut_share(rgb, pre_active)
    else:
        pre_mean_luma = 0.0
        pre_gamut_share = 0.0

    edge_rgb = np.array([8.0, 12.0, 20.0], dtype=np.float32) / 255.0

    # --- Stage 1: Opaque dark-floor toe + 44px vignette OR RGBA fringe cleanup ---
    if not transparent_rgba:
        toe_rgb = np.array([6.0, 9.0, 15.0], dtype=np.float32) / 255.0
        mx = rgb.max(axis=-1, keepdims=True)
        t_cut = max(int(black_floor_threshold), 1) / 255.0
        toe_w = np.clip(mx / t_cut, 0.0, 1.0)
        toe_w = toe_w * toe_w * (3.0 - 2.0 * toe_w)
        rgb = toe_rgb * (1.0 - toe_w) + rgb * toe_w

        if vignette_feather_px > 0:
            y_idx = np.arange(h, dtype=np.float32)[:, None]
            x_idx = np.arange(w, dtype=np.float32)[None, :]
            d_edge = np.minimum(
                np.minimum(y_idx, float(h - 1) - y_idx),
                np.minimum(x_idx, float(w - 1) - x_idx),
            )
            v_mask = np.clip(d_edge / float(vignette_feather_px), 0.0, 1.0)
            v_mask = v_mask * v_mask * (3.0 - 2.0 * v_mask)
            rgb = edge_rgb * (1.0 - v_mask[..., None]) + rgb * v_mask[..., None]

        alpha[:] = 255
    else:
        alpha[alpha < alpha_fringe_cutoff] = 0
        rgb[alpha == 0] = 0.0
        fringe = (alpha >= alpha_fringe_cutoff) & (alpha < 32)
        if bool(fringe.any()):
            denom = float(max(1, 32 - alpha_fringe_cutoff))
            frac = ((alpha[fringe].astype(np.float32) - float(alpha_fringe_cutoff)) / denom)[
                ..., None
            ]
            rgb[fringe] = edge_rgb * (1.0 - frac) + rgb[fringe] * frac

    # --- Stage 2: Soft luminance ceiling (peak <= 0.86, mean <= 0.34) ---
    y_luma = _rec709_luma(rgb)
    knee = min(0.72, float(peak_luma_cap) * 0.84)
    hi = y_luma > knee
    if bool(hi.any()):
        span = max(float(peak_luma_cap) - knee, 1e-4)
        y_target = knee + span * np.tanh((y_luma[hi] - knee) / (2.0 * span))
        scale = (y_target / np.maximum(y_luma[hi], 1e-6))[..., None]
        rgb[hi] = np.clip(rgb[hi] * scale, 0.0, 1.0)

    active = alpha >= bbox_alpha_threshold
    if bool(active.any()):
        y_luma = _rec709_luma(rgb)
        cur_mean = float(y_luma[active].mean())
        # Account for 8-bit quantization rounding (+0.5 LSB) so quantized PNG strictly obeys cap
        mean_target = max(1e-4, float(mean_luma_max) - (0.5 / 255.0))
        if cur_mean > mean_target:
            gamma = min(
                1.85,
                max(1.0, math.log(mean_target) / math.log(max(cur_mean, 1e-4))),
            )
            rgb[active] = np.power(np.clip(rgb[active], 0.0, 1.0), gamma)
            y_after = _rec709_luma(rgb)
            after_mean = float(y_after[active].mean())
            if after_mean > mean_target:
                rgb[active] = np.clip(rgb[active] * (mean_target / after_mean), 0.0, 1.0)

    # --- Stage 3: Gentle chromatic pull toward _C palette hues (strength=0.25) ---
    if hue_pull_strength > 0.0:
        h_deg, s, v = _rgb_to_hsv(rgb)
        targets = np.array(CANONICAL_ACCENT_HUES_DEG, dtype=np.float32)
        diffs = ((targets[None, None, :] - h_deg[..., None] + 180.0) % 360.0) - 180.0
        nearest_idx = np.argmin(np.abs(diffs), axis=-1)
        dh = np.take_along_axis(diffs, nearest_idx[..., None], axis=-1)[..., 0]
        cw = _smoothstep(s, 0.12, 0.35) * _smoothstep(v, 0.08, 0.22)
        h_new = np.mod(h_deg + float(hue_pull_strength) * cw * dh, 360.0)
        rgb = _hsv_to_rgb(h_new, s, v)
        if transparent_rgba:
            rgb[alpha == 0] = 0.0

    # --- Stage 4: Dynamic saturation pre-compensation (1.0 / saturation_boost) ---
    precomp = (1.0 / max(1.0, float(saturation_boost))) if apply_saturation_precomp else 1.0
    if abs(precomp - 1.0) > 1e-6:
        y_cur = _rec709_luma(rgb)
        rgb = np.clip(y_cur[..., None] + precomp * (rgb - y_cur[..., None]), 0.0, 1.0)
        if transparent_rgba:
            rgb[alpha == 0] = 0.0

    # Re-enforce peak ceiling cleanly (with 0.5 LSB quantization margin)
    peak_target = max(1e-4, float(peak_luma_cap) - (0.5 / 255.0))
    y_guard = _rec709_luma(rgb)
    over_peak = y_guard > peak_target
    if bool(over_peak.any()):
        scale_guard = (peak_target / np.maximum(y_guard[over_peak], 1e-6))[..., None]
        rgb[over_peak] = np.clip(rgb[over_peak] * scale_guard, 0.0, 1.0)

    # --- Stage 5: Tight alpha bbox (alpha >= 16) + post-bake telemetry ---
    rgb_u8 = np.clip(np.rint(rgb * 255.0), 0.0, 255.0).astype(np.uint8)
    out_rgba = np.dstack([rgb_u8, alpha])
    out_img = Image.fromarray(out_rgba, mode="RGBA")

    rgb_final = rgb_u8.astype(np.float32) / 255.0
    y_final = _rec709_luma(rgb_final)
    final_active = alpha >= bbox_alpha_threshold
    subject_bounds = compute_tight_alpha_bounds(alpha, threshold=bbox_alpha_threshold)

    if bool(final_active.any()):
        post_mean_luma = float(y_final[final_active].mean())
        post_peak_luma = float(y_final[final_active].max())
        black_floor_p05 = float(np.percentile(y_final[final_active], 5))
        post_gamut_share = _compute_gamut_share(rgb_final, final_active)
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
    layers_expected: int = 1,
    layers_actual: int = 1,
    enforce_layer_count: bool = True,
) -> tuple[bool, list[str], str]:
    """Run Gate B.5 Check 2 (free deterministic NumPy telemetry) at $0."""
    failed: list[str] = []
    fixes: list[str] = []

    if enforce_layer_count and layers_actual < layers_expected:
        failed.append("layer_count_mismatch")
        fixes.append(
            f"Returned {layers_actual} layers instead of {layers_expected}; decompose into "
            f"exactly {layers_expected} distinct pixel-registered layers."
        )

    if (
        telemetry.pre_mean_luma > GATE_B5_PRE_LUMA_MAX
        or telemetry.pre_gamut_share < GATE_B5_PRE_GAMUT_MIN
    ):
        failed.append("pre_bake_severe_drift")
        fixes.append(
            f"Image was too bright/off-palette before baking "
            f"(pre_mean_luma={telemetry.pre_mean_luma:.2f}, pre_gamut={telemetry.pre_gamut_share:.2f}); "
            "render on deep matte obsidian #06090F using only cyan/emerald/amber/coral/teal/purple accents."
        )

    if telemetry.post_gamut_share < GATE_B5_POST_GAMUT_MIN:
        failed.append("post_gamut_low")
        fixes.append(
            f"Palette drift detected (post_gamut_share={telemetry.post_gamut_share:.2f} < {GATE_B5_POST_GAMUT_MIN}); "
            "lock colors strictly to dark obsidian slate and _C accents."
        )

    if telemetry.post_mean_luma > GATE_B5_POST_LUMA_MAX:
        failed.append("post_mean_luma_high")
        fixes.append(
            f"Overall luminance too bright (post_mean_luma={telemetry.post_mean_luma:.2f} > {GATE_B5_POST_LUMA_MAX}); "
            "keep background dark obsidian so Manim white typography dominates contrast."
        )

    if telemetry.post_peak_luma > GATE_B5_POST_PEAK_MAX + 1e-3:
        failed.append("post_peak_luma_high")
        fixes.append(
            f"Peak highlights too bright (post_peak_luma={telemetry.post_peak_luma:.2f} > {GATE_B5_POST_PEAK_MAX}); "
            "avoid pure white specular glare."
        )

    if not transparent_rgba:
        if telemetry.black_floor_p05 > GATE_B5_BLACK_FLOOR_MAX:
            failed.append("black_floor_elevated")
            fixes.append(
                f"Shadow black floor too high (black_floor_p05={telemetry.black_floor_p05:.3f} > {GATE_B5_BLACK_FLOOR_MAX}); "
                "anchor dark void areas to deep obsidian #06090F."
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


def build_gate_b5_decision_questions(subject_prompt: str) -> dict[str, dict[str, Any]]:
    """Construct the 7 parallel typed questions for Gate B.5 Stage 2 (``gemini-decision-2``)."""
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
        "bas_obsidian_palette_match": {
            "type": "noul",
            "instructions": (
                "Does the candidate illustration match the matte dark-obsidian "
                "(#06090F / #0D1117 / #161B22) visual world of the Book Visual Bible contact sheet?"
            ),
            "criteria": {
                "true_description": (
                    "Matte dark-obsidian palette and controlled dark ambient lighting matching "
                    "the style contact sheet."
                ),
                "false_description": (
                    "Bright, glossy, white-background, washed-out, or off-palette color world."
                ),
            },
        },
        "bas_accent_restraint": {
            "type": "noul",
            "instructions": (
                "Are luminous highlights in the candidate illustration restrained and restricted "
                "to canonical cyan, emerald, amber, coral, teal, or purple accents?"
            ),
            "criteria": {
                "true_description": "Restrained canonical palette accents with clean negative space.",
                "false_description": "Garish neon overload or off-brand highlight hues.",
            },
        },
        "bas_no_uncanny_faces": {
            "type": "noul",
            "instructions": (
                "Is the candidate illustration completely free of photorealistic human faces, "
                "uncanny eyes, or realistic human skin?"
            ),
            "criteria": {
                "true_description": (
                    "Zero photorealistic human faces or uncanny anatomy (only abstract silhouettes "
                    "or non-human geometry)."
                ),
                "false_description": "Contains photorealistic human faces, eyes, or uncanny skin.",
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
                "Does the candidate illustration have crisp geometry, clean edges/alpha, and "
                "zero visual glitches or generative artifacts?"
            ),
            "criteria": {
                "true_description": "Crisp geometry, clean edges, and zero glitches or smearing.",
                "false_description": "Blurry edges, ragged cutouts, clipping, or visual artifacts.",
            },
        },
        "cohesion_score": {
            "type": "score",
            "instructions": (
                "Rate overall visual cohesion of the candidate illustration against the Book "
                "Visual Bible style contact sheet from 1 (lowest) to 5 (highest)."
            ),
            "criteria": [
                "1 - Severe mismatch: wrong palette, broken geometry, or completely off-style.",
                "2 - Weak match: noticeable palette drift, glossy artifacts, or poor fidelity.",
                "3 - Borderline: partially matches dark obsidian style but fails cohesion or crispness.",
                "4 - Strong cohesive match: passes all 5 BAS/DSG/GQM checks cleanly on dark obsidian.",
                "5 - Museum-grade match: seamless Book Visual Bible unity and crisp editorial craft.",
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
    model_id: str = VLM_QA_MODEL,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> tuple[CohesionAuditResult, gemini_qa.CallTelemetry]:
    """Gate B.5 Stage 3: Side-by-side ``gemini-helium`` VLM cohesion audit + telemetry."""
    contents: list[Any] = [
        (
            "You are a strict visual art director auditing a newly generated technical lecture "
            "illustration against the Book Visual Bible style contact sheet.\n"
            "Score cohesion_score from 1.0 to 5.0 (require >= 4.0 to pass; rubric: 4.5-5.0 = museum-grade "
            "match, 4.0-4.4 = strong cohesive match passing all 5 checks, <=3.5 = noticeable style/subject "
            "mismatch or artifact) and evaluate all 5 binary checks strictly:\n"
            "- bas_obsidian_palette_match: matches matte dark-obsidian #06090F/#0D1117/#161B22 world\n"
            "- bas_accent_restraint: restrained highlights strictly in cyan/emerald/amber/coral/teal/purple\n"
            "- bas_no_uncanny_faces: zero photorealistic human faces or uncanny skin/eyes\n"
            "- dsg_subject_matches_prompt: faithfully depicts the requested subject\n"
            "- gqm_clean_edges_no_artifacts: crisp geometry, clean alpha/edges, zero glitches\n"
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
    model_id: str = VLM_QA_MODEL,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> CohesionAuditResult:
    """Gate B.5 Stage 3: Side-by-side ``gemini-helium`` VLM cohesion audit (BAS/DSG/GQM)."""
    res, _ = _run_vlm_cohesion_check_with_telemetry(
        client,
        baked_png_bytes,
        contact_sheet_bytes,
        subject_prompt=subject_prompt,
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
    tel_ok, tel_failed, tel_critique = evaluate_baker_telemetry(
        telemetry,
        transparent_rgba=transparent_rgba,
        layers_expected=layers_expected,
        layers_actual=layers_actual,
        enforce_layer_count=enforce_layer_count,
    )
    base_metrics: dict[str, Any] = {
        **asdict(telemetry),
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
            questions = build_gate_b5_decision_questions(subject_prompt)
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
                binary_auto_flags[flag] = (
                    float(ans.get("noul", 0.0)) >= DECISION_BINARY_NOUL_MIN
                    and float(ans.get("confidence", 0.0)) >= DECISION_BINARY_CONF_MIN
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
                model_id=vlm_model,
                sleep_fn=sleep_fn,
            )
            helium_qa_calls = 2
            vlm_calls = 2
            qa_cost_usd = round(ocr_tel.cost_usd + coh_tel.cost_usd, 6)

    ocr_tokens = [str(t) for t in ocr_res.detected_tokens if str(t).strip()]
    ocr_ok = (not ocr_res.has_text) and (len(ocr_tokens) == 0)

    failed_flags = [flag for flag in _COHESION_BINARY_FLAGS if not getattr(coh_res, flag, False)]
    coh_ok = (coh_res.cohesion_score >= GATE_B5_COHESION_MIN) and (len(failed_flags) == 0)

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
        if coh_res.cohesion_score < GATE_B5_COHESION_MIN:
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
    saturation_boost: float,
) -> tuple[Image.Image, BakerTelemetry, list[tuple[Image.Image, BakerTelemetry]]]:
    """Bake 1 single plate or N pixel-registered layers + flattened composite."""
    if layers_requested == 1:
        baked, tel = postprocess_genmedia_plate(
            raw_imgs[0],
            transparent_rgba=transparent_rgba,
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
    pre_gamut_share = _compute_gamut_share(pre_arr, pre_all)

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
        post_gamut_share=round(_compute_gamut_share(comp_rgb, comp_active), 6),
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


def render_genmedia_asset(
    *,
    asset_id: str,
    producer: str,
    spec: Mapping[str, Any],
    out_dir: Path,
    visual_bible: schemas.BookVisualBible | None,
    saturation_boost: float = 1.30,
    batch: bool = False,
    no_genmedia: bool = False,
    skip_vlm_qa: bool = False,
    client: Any | None = None,
    book_dir: Path | None = None,
    workspace_dir: Path | None = None,
    spec_hash_short: str | None = None,
    out_png: Path | None = None,
    expected_anchors: Sequence[str] = (),
    dpr: int | None = None,
    visual_tier: str = "editorial_standard",
    max_retries: int = 2,
    qa_fn: Callable[..., Any] | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, Any]:
    """Compile an ``editorial_plate`` or ``icon_emblem`` asset with NB3 + 5-stage baker + Gate B.5.

    Returns the exact ``raw_out`` dict shape consumed by ``render_assets.py``:
    ``canvas_px``, ``anchors``, ``routes``, ``layers``, ``layer_paths``, ``qa_json_path``,
    ``fallback_used``, ``cohesion_score``, ``gate_b5_metrics``, ``qa_checks``, and ``billing``.
    """
    if producer not in ("editorial_plate", "icon_emblem"):
        raise ValueError(f"Unsupported GenMedia producer: {producer!r}")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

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
    batch_fallback_reason: str | None = None
    if batch:
        batch_fallback_reason = (
            "multilayer_requires_standard_interactions"
            if layers_requested > 1
            else "interactions_api_standard_only"
        )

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

    refs = load_reference_plate_images(visual_bible, book_dir=book_dir, spec=spec)
    ref_roles = [(rid, role) for rid, role, _ in refs]
    ref_bytes = [raw for _, _, raw in refs]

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
    chain_prev_ix_id: str | None = None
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
                "Keep layout, obsidian shading, framing, and all other elements identical. "
                f"{STRICT_ZERO_TEXT_CLAUSE}"
            )
            req_refs: Sequence[bytes] = ()
        else:
            prompt_text = build_genmedia_prompt(
                spec=spec,
                producer=producer,
                visual_bible=visual_bible,
                layers=layers_requested,
                transparent_rgba=transparent_rgba,
                ref_roles=ref_roles,
                retry_critique=retry_critique,
            )
            req_refs = ref_bytes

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
                rewritten_prompt = _clinical_geometric_rewrite(prompt_text)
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
            retry_critique = "Previous call failed; generate clean minimal dark-obsidian geometry."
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

        # 5-stage deterministic unification baker
        composite_img, comp_telemetry, baked_layers = _bake_single_or_multilayer(
            raw_imgs,
            layers_requested=layers_requested,
            transparent_rgba=transparent_rgba,
            saturation_boost=saturation_boost,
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
            retry_critique = "Regenerate crisp dark-obsidian illustration with zero text."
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

            stable_qa = out_dir / f"{asset_id}.qa.json"
            target_qa = (
                out_dir / f"{asset_id}_{spec_hash_short}.qa.json" if spec_hash_short else stable_qa
            )
            qa_payload = {
                "asset_id": asset_id,
                "producer": producer,
                "passed": True,
                "fallback_used": False,
                "cohesion_score": qa_res.cohesion_score,
                "gate_b5_metrics": qa_res.metrics,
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
                "cohesion_score": qa_res.cohesion_score,
                "gate_b5_metrics": qa_res.metrics,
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
