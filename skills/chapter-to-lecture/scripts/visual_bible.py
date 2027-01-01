"""Book Visual Bible bootstrapper (`lectures/<book_id>/visual_bible.json`).

Generates and maintains the per-book 4-plate Master Reference Pack for V4
``editorial_standard`` visual cohesion:
  1. ``ref_world_isometric.png``  — 2K 16:9 opaque ``gemini-nano-banana-3`` isometric world anchor
  2. ``ref_metaphor_object.png``  — 2K 1:1 RGBA ``gemini-nano-banana-3`` object anchor (refs: [1])
  3. ``ref_human_silhouette.png`` — 2K 4:3 RGBA ``gemini-nano-banana-3`` silhouette anchor (refs: [1, 2])
  4. ``ref_backdrop_texture.png`` — 1920x1080 deterministic obsidian radial canvas ($0)
  +  ``style_contact_sheet.png``  — 1920x1080 2x2 labeled CP-1 approval sheet ($0)

CLI usage:
    python visual_bible.py --book-dir <lectures/<book_id>> --init-book [--force] [--dry-run] [--json]
    python visual_bible.py --book-dir <lectures/<book_id>> --approve [--json]
    python visual_bible.py --book-dir <lectures/<book_id>> --regenerate <plate_id> [--dry-run] [--json]
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import logging
import math
import os
import random
import re
import shutil
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field, ValidationError

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import gemini_qa
import schemas

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants, Model Config & Canonical Plate Specs
# ---------------------------------------------------------------------------

GENMEDIA_MODEL = "gemini-nano-banana-3"
GENMEDIA_TIMEOUT_MS = 300_000
DEFAULT_NB3_THINKING_LEVEL: Literal["minimal", "medium", "high"] = "medium"
VALID_NB3_THINKING_LEVELS: frozenset[str] = frozenset({"minimal", "medium", "high"})
NB3_2K_IMAGE_COST_USD = 0.0504
NB3_4K_IMAGE_COST_USD = gemini_qa.NB3_IMAGE_COST_USD["4K"]
NB3_THINKING_ESTIMATE_USD: dict[str, float] = dict(gemini_qa.NB3_THINKING_ESTIMATE_USD)
NB3_THINKING_OVERHEAD_USD = 0.018
NB3_PER_PLATE_ESTIMATED_USD = round(NB3_2K_IMAGE_COST_USD + NB3_THINKING_OVERHEAD_USD, 4)

BACKDROP_WIDTH = 1920
BACKDROP_HEIGHT = 1080
BACKDROP_SEED = 40101

CONTACT_SHEET_WIDTH = 1920
CONTACT_SHEET_HEIGHT = 1080

PLATE_ORDER: tuple[schemas.VisualBiblePlateId, ...] = (
    "ref_world_isometric",
    "ref_metaphor_object",
    "ref_human_silhouette",
    "ref_backdrop_texture",
)

# Milestone 2B Story World Kit filenames, dimensions & locked art-direction specs
WORLD_MAP_4K_FILENAME = "world_map_4k.png"
WORLD_MAP_4K_COMPAT_ALIAS = "ref_world_map_4k.png"
WORLD_MAP_PREVIEW_FILENAME = "world_map_preview_1080p.png"
SILHOUETTE_SHEET_FILENAME = "silhouette_poses_rgba.png"
SILHOUETTE_POSES_DIRNAME = "poses"
BOOK_LUT_CUBE_FILENAME = "book_unifier.cube"
WORLD_MAP_4K_TARGET_SIZE: tuple[int, int] = (5440, 3060)
WORLD_MAP_PREVIEW_MAX_SIZE: tuple[int, int] = (1920, 1080)
SILHOUETTE_POSE_CANVAS_PX = 768
WORLD_REGENERATE_TARGETS: tuple[str, ...] = ("map", "silhouettes", "lut")
WORLD_ARCHETYPES: tuple[schemas.WorldArchetype, ...] = (
    "cyclic_lifecycle_campus",
    "layered_elevation_observatory",
    "constellation_archipelago",
)
WORLD_SCOPE_MODES: tuple[schemas.WorldScopeMode, ...] = ("full_book", "single_chapter")

SILHOUETTE_POSE_ORDER: tuple[schemas.SilhouettePoseName, ...] = (
    "curious",
    "skeptical",
    "conflicted",
    "focused",
    "eureka",
    "aligned",
)


@dataclass(frozen=True)
class SilhouettePoseSpec:
    index: int
    pose: schemas.SilhouettePoseName
    filename: str
    rim_hex: str
    gesture: str


SILHOUETTE_POSE_SPECS: dict[schemas.SilhouettePoseName, SilhouettePoseSpec] = {
    "curious": SilhouettePoseSpec(
        index=1,
        pose="curious",
        filename="pose_1_curious.png",
        rim_hex="#58C4DD",
        gesture="Slight inquisitive head tilt with single raised open palm gesture",
    ),
    "skeptical": SilhouettePoseSpec(
        index=2,
        pose="skeptical",
        filename="pose_2_skeptical.png",
        rim_hex="#FFFF00",
        gesture="Arms tightly folded across torso, torso angled slightly back",
    ),
    "conflicted": SilhouettePoseSpec(
        index=3,
        pose="conflicted",
        filename="pose_3_conflicted.png",
        rim_hex="#FC6255",
        gesture="Asymmetric palms-up shrug with subtle opposing shoulder tilt",
    ),
    "focused": SilhouettePoseSpec(
        index=4,
        pose="focused",
        filename="pose_4_focused.png",
        rim_hex="#5CD0B3",
        gesture="Gentle forward lean holding a thin minimalist slate and stylus posture",
    ),
    "eureka": SilhouettePoseSpec(
        index=5,
        pose="eureka",
        filename="pose_5_eureka.png",
        rim_hex="#58C4DD",
        gesture=(
            "Distinct dynamic forward lean with one upright raised index gesture beside a tiny "
            "floating cyan geometric spark (sharply distinct silhouette from aligned)"
        ),
    ),
    "aligned": SilhouettePoseSpec(
        index=6,
        pose="aligned",
        filename="pose_6_aligned.png",
        rim_hex="#83C167",
        gesture="Calm, centered, symmetric, grounded upright posture with relaxed arms",
    ),
}

SILHOUETTE_SHEET_PROMPT_LOCK = (
    "Six abstract architectural mannequin silhouettes arranged cleanly inside the 3x2 grid cells "
    "of the attached alignment guide: lean, minimalist, unmuscled, gender-neutral abstract "
    "architectural mannequin; NO sculpted pectorals, heroic anatomy, or armored torso. "
    "Strictly match the slim matte dark-obsidian faceted forms (#161B22) and ultra-thin colored "
    "rim lighting of the attached ref_human_silhouette plate with crisp negative space around each "
    "figure so every posture reads cleanly in silhouette. "
    "Row 1 (left to right): "
    "(1) curious (#58C4DD cyan rim) — slight inquisitive head tilt with single raised open palm; "
    "(2) skeptical (#FFFF00 amber rim) — arms tightly folded across torso, angled slightly back; "
    "(3) conflicted (#FC6255 coral rim) — asymmetric palms-up shrug with opposing shoulder tilt. "
    "Row 2 (left to right): "
    "(4) focused (#5CD0B3 teal rim) — gentle forward lean holding a thin minimalist slate/stylus; "
    "(5) eureka (#58C4DD cyan-amber rim) — distinct dynamic forward lean with one upright raised "
    "index gesture beside a tiny floating cyan geometric spark (strongly contrasting silhouette "
    "versus aligned); "
    "(6) aligned (#83C167 emerald rim) — calm, centered, symmetric, grounded upright posture with "
    "relaxed arms. "
    "HARD BAN: NO sculpted pectorals, NO superhero deltoids, NO muscular male cyborg anatomy, "
    "NO armored torso plating, NO facial features, NO eyes, NO skin texture, NO visible grid "
    "lines, NO cell borders, NO floor planes, NO cast shadows, ABSOLUTELY ZERO text, zero "
    "letters, zero numbers, zero labels."
)

DEFAULT_DIEGETIC_MOTIF_GRAMMAR: dict[str, dict[str, str]] = {
    "cyan": {
        "color_name": "cyan",
        "hex": "#58C4DD",
        "conceptual_meaning": "Primary architectural structure, clarity, and formal precision",
        "diegetic_material": "Crisp frosted optical glass and blueprint hairline strips",
    },
    "emerald": {
        "color_name": "emerald",
        "hex": "#83C167",
        "conceptual_meaning": "Verified alignment, calibration, and passing stability",
        "diegetic_material": "Soft recessed emerald telemetry glass and grounded rings",
    },
    "amber": {
        "color_name": "amber",
        "hex": "#FFFF00",
        "conceptual_meaning": "Focal tension, hypothesis puzzle, and threshold calibration",
        "diegetic_material": "Warm amber focal prism core and delicate indicator filament",
    },
    "coral": {
        "color_name": "coral",
        "hex": "#FC6255",
        "conceptual_meaning": "Failure mode, error signal, and uncalibrated drift",
        "diegetic_material": "Matte coral fault prism and hairline fracture accent",
    },
    "teal": {
        "color_name": "teal",
        "hex": "#5CD0B3",
        "conceptual_meaning": "Data flow conduits, skyways, and iterative measurement paths",
        "diegetic_material": "Translucent teal optical conduits and skyway rails",
    },
    "purple": {
        "color_name": "purple",
        "hex": "#9A72AC",
        "conceptual_meaning": "Higher-order abstraction, meta-evaluation, and nuance",
        "diegetic_material": "Brushed dark-violet anodized alloy accents",
    },
}

DEFAULT_FULL_BOOK_DISTRICTS: tuple[dict[str, Any], ...] = (
    {
        "district_id": "intake_observatory",
        "label": "Intake Observatory",
        "stage_tag": "STAGE 1 · INTAKE OBSERVATORY",
        "center_norm": (0.20, 0.34),
        "zoom_scale": 2.42,
        "accent_hex": "#58C4DD",
        "status": "completed",
    },
    {
        "district_id": "alignment_plaza",
        "label": "Alignment Plaza",
        "stage_tag": "STAGE 2 · ALIGNMENT PLAZA",
        "center_norm": (0.48, 0.44),
        "zoom_scale": 2.42,
        "accent_hex": "#FFFF00",
        "status": "active",
    },
    {
        "district_id": "measure_foundry",
        "label": "Measure Foundry",
        "stage_tag": "STAGE 3 · MEASURE FOUNDRY",
        "center_norm": (0.76, 0.38),
        "zoom_scale": 2.42,
        "accent_hex": "#5CD0B3",
        "status": "upcoming",
    },
    {
        "district_id": "iteration_commons",
        "label": "Iteration Commons",
        "stage_tag": "STAGE 4 · ITERATION COMMONS",
        "center_norm": (0.64, 0.72),
        "zoom_scale": 2.42,
        "accent_hex": "#83C167",
        "status": "upcoming",
    },
    {
        "district_id": "deployment_spire",
        "label": "Deployment Spire",
        "stage_tag": "STAGE 5 · DEPLOYMENT SPIRE",
        "center_norm": (0.28, 0.72),
        "zoom_scale": 2.42,
        "accent_hex": "#9A72AC",
        "status": "upcoming",
    },
)

DEFAULT_SINGLE_CHAPTER_DISTRICTS: tuple[dict[str, Any], ...] = (
    {
        "district_id": "governance_gate",
        "label": "Governance Gate",
        "stage_tag": "TERRITORY 1 · GOVERNANCE GATE",
        "center_norm": (0.22, 0.36),
        "zoom_scale": 2.42,
        "accent_hex": "#58C4DD",
        "status": "completed",
    },
    {
        "district_id": "skew_trap",
        "label": "Skew Trap",
        "stage_tag": "TERRITORY 2 · SKEW TRAP",
        "center_norm": (0.48, 0.34),
        "zoom_scale": 2.42,
        "accent_hex": "#FC6255",
        "status": "active",
    },
    {
        "district_id": "kappa_prism",
        "label": "Kappa Prism",
        "stage_tag": "TERRITORY 3 · KAPPA PRISM",
        "center_norm": (0.74, 0.44),
        "zoom_scale": 2.42,
        "accent_hex": "#FFFF00",
        "status": "upcoming",
    },
    {
        "district_id": "rubric_forge",
        "label": "Rubric Forge",
        "stage_tag": "TERRITORY 4 · RUBRIC FORGE",
        "center_norm": (0.50, 0.70),
        "zoom_scale": 2.42,
        "accent_hex": "#83C167",
        "status": "upcoming",
    },
)

MASTER_PLATE_PROMPTS: dict[str, str] = {
    "ref_world_isometric": (
        "Minimalist 30-degree isometric technical editorial diorama of a sleek dark-obsidian "
        "architecture and data workstation hub floating on deep void #06090F. Matte "
        "charcoal-obsidian blocks (#0D1117, #161B22) with ultra-fine hairline rim highlights "
        "(#30363D), soft recessed cyan (#58C4DD) and emerald (#83C167) luminous glass accent "
        "strips, one warm amber (#FFFF00) focal prism node, and subtle teal (#5CD0B3) optical "
        "pathways. Museum-grade Stripe-Press-meets-3Blue1Brown minimal geometry, clean negative "
        "space, controlled dark ambient lighting. HARD BAN: ABSOLUTELY ZERO text, zero letters, "
        "zero numbers, zero symbols, zero logos, zero watermarks."
    ),
    "ref_metaphor_object": (
        "Isolated sleek minimalist conceptual object matching the exact obsidian matte material, "
        "hairline chamfered edges, and soft luminous cyan (#58C4DD), emerald (#83C167), and "
        "amber (#FFFF00) rim lighting of the attached reference image: an architectural frosted "
        "dark-glass optical prism suspended inside a brushed dark-slate calibration ring, "
        "casting subtle internal teal glow. Clean isolated silhouette with NO floor plane, NO "
        "cast shadow, NO backdrop box. HARD BAN: ABSOLUTELY ZERO text, zero letters, zero "
        "numbers, zero logos."
    ),
    "ref_human_silhouette": (
        "Three sleek minimalist geometric human silhouettes standing in calm collaborative "
        "discussion, matching the exact matte dark-obsidian material and restrained luminous "
        "rim lighting of the attached reference images. Abstract faceted dark-slate shoulder "
        "and head forms (#161B22) edged with thin cyan (#58C4DD), emerald (#83C167), and subtle "
        "purple (#9A72AC) rim light — zero facial features, zero eyes, zero realistic skin, "
        "zero cartoon proportions. Isolated clean silhouettes with NO floor, NO backdrop, NO "
        "cast shadow. HARD BAN: ABSOLUTELY ZERO text, zero letters, zero numbers."
    ),
}


@dataclass(frozen=True)
class MasterPlateSpec:
    plate_id: schemas.VisualBiblePlateId
    filename: str
    role: str
    title: str
    deterministic: bool
    transparent_rgba: bool
    aspect_ratio: str
    image_size: str
    background: str
    reference_plate_ids: tuple[schemas.VisualBiblePlateId, ...]


MASTER_PLATE_SPECS: dict[schemas.VisualBiblePlateId, MasterPlateSpec] = {
    "ref_world_isometric": MasterPlateSpec(
        plate_id="ref_world_isometric",
        filename="ref_world_isometric.png",
        role="Master isometric dark-obsidian technical world & lighting anchor",
        title="1. World Isometric (16:9 · 2K · Opaque)",
        deterministic=False,
        transparent_rgba=False,
        aspect_ratio="16:9",
        image_size="2K",
        background="opaque",
        reference_plate_ids=(),
    ),
    "ref_metaphor_object": MasterPlateSpec(
        plate_id="ref_metaphor_object",
        filename="ref_metaphor_object.png",
        role="Isolated frosted dark-glass metaphor object RGBA anchor",
        title="2. Metaphor Object (1:1 · 2K · RGBA)",
        deterministic=False,
        transparent_rgba=True,
        aspect_ratio="1:1",
        image_size="2K",
        background="transparent",
        reference_plate_ids=("ref_world_isometric",),
    ),
    "ref_human_silhouette": MasterPlateSpec(
        plate_id="ref_human_silhouette",
        filename="ref_human_silhouette.png",
        role="Minimal geometric dark-slate human silhouettes RGBA anchor",
        title="3. Human Silhouettes (4:3 · 2K · RGBA)",
        deterministic=False,
        transparent_rgba=True,
        aspect_ratio="4:3",
        image_size="2K",
        background="transparent",
        reference_plate_ids=("ref_world_isometric", "ref_metaphor_object"),
    ),
    "ref_backdrop_texture": MasterPlateSpec(
        plate_id="ref_backdrop_texture",
        filename="ref_backdrop_texture.png",
        role="Deterministic obsidian radial backdrop canvas ($0)",
        title="4. Obsidian Backdrop (1920x1080 · $0)",
        deterministic=True,
        transparent_rgba=False,
        aspect_ratio="16:9",
        image_size="1920x1080",
        background="opaque",
        reference_plate_ids=(),
    ),
}

_CONTACT_SHEET_ACCENT_SWATCHES: tuple[tuple[str, str], ...] = (
    ("cyan", "#58C4DD"),
    ("emerald", "#83C167"),
    ("amber", "#FFFF00"),
    ("coral", "#FC6255"),
    ("teal", "#5CD0B3"),
    ("purple", "#9A72AC"),
)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class VisualBibleError(RuntimeError):
    """Base error for Book Visual Bible operations."""


class VisualBibleConfigError(VisualBibleError):
    """Raised on missing configuration / API key / invalid CLI arguments."""


# ---------------------------------------------------------------------------
# Atomic File Helpers & Bundled Font Discovery
# ---------------------------------------------------------------------------


def _save_bytes_atomic(path: Path, data: bytes) -> Path:
    """Atomically persist raw bytes via temp file + ``fsync`` + ``os.replace``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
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


def _save_image_atomic(img: Image.Image, out_path: Path) -> Path:
    """Encode ``img`` as PNG in memory and persist atomically to ``out_path``."""
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return _save_bytes_atomic(out_path, buf.getvalue())


def _resolve_bundled_fonts_dir() -> Path | None:
    for env_var in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        root = os.environ.get(env_var)
        if root:
            candidate = Path(root) / "assets" / "fonts"
            if candidate.is_dir():
                return candidate
    candidate = Path(__file__).resolve().parents[3] / "assets" / "fonts"
    return candidate if candidate.is_dir() else None


def _load_font(
    fonts_dir: Path | None,
    filenames: Sequence[str],
    size: int,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if fonts_dir is not None:
        for fname in filenames:
            candidate = fonts_dir / fname
            if candidate.is_file():
                try:
                    return ImageFont.truetype(str(candidate), size=size)
                except OSError:
                    continue
    return ImageFont.load_default()


def _sanitize_book_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "_", raw.strip().lower()).strip("_-")
    if len(slug) < 2:
        slug = f"book_{slug or 'default'}"
    return slug[:64]


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


# ---------------------------------------------------------------------------
# SDK Client, Request Builder & Transport Retry
# ---------------------------------------------------------------------------


def make_genmedia_client(*, timeout_ms: int = GENMEDIA_TIMEOUT_MS) -> Any:
    """Construct a ``google.genai.Client`` pinned to ``v1beta`` with 300s timeout."""
    try:
        return gemini_qa.make_v1beta_client(timeout_ms=timeout_ms)
    except gemini_qa.GeminiQAConfigError as exc:
        raise VisualBibleConfigError(
            "GEMINI_API_KEY is unset. Export a Paid-tier Gemini API key to generate "
            "Book Visual Bible reference plates (or pass --dry-run)."
        ) from exc


def _status_code_from_exc(exc: BaseException) -> int | None:
    for attr in ("status_code", "code"):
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
    if headers is None:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, min(60.0, float(raw)))
    except ValueError:
        return None


def _is_timeout_or_connection_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    name = type(exc).__name__.lower()
    return any(tok in name for tok in ("timeout", "connect", "network", "transport", "readerror"))


def _call_with_transport_retry(
    fn: Callable[[], Any],
    *,
    max_retries: int = 5,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> Any:
    """Run ``fn()`` with exponential backoff + jitter on transient HTTP/network failures."""
    retryable_codes = {429, 500, 503, 504}
    attempt = 0
    while True:
        try:
            return fn()
        except Exception as exc:
            code = _status_code_from_exc(exc)
            if code == 400:
                raise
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
                "Transient GenMedia error (%s); retrying attempt %d/%d in %.2fs.",
                code or type(exc).__name__,
                attempt + 1,
                max_retries,
                delay,
            )
            sleep_fn(delay)
            attempt += 1


def _extract_attr_or_key(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _decode_image_item(item: Any, *, client: Any | None = None) -> bytes | None:
    data = _extract_attr_or_key(item, "data")
    if isinstance(data, (bytes, bytearray)) and len(data) > 0:
        return bytes(data)
    if isinstance(data, str) and data.strip():
        return base64.b64decode(data)
    uri = _extract_attr_or_key(item, "uri")
    if isinstance(uri, str) and uri.strip() and client is not None:
        files_api = getattr(client, "files", None)
        if files_api is not None and hasattr(files_api, "download"):
            downloaded = files_api.download(file=uri)
            if isinstance(downloaded, (bytes, bytearray)) and len(downloaded) > 0:
                return bytes(downloaded)
    return None


def _extract_image_bytes(interaction: Any, *, client: Any | None = None) -> bytes:
    """Extract the PNG payload from a ``gemini-nano-banana-3`` Interactions response."""
    for step in _extract_attr_or_key(interaction, "steps") or []:
        for item in _extract_attr_or_key(step, "content") or []:
            if _extract_attr_or_key(item, "type") == "image":
                payload = _decode_image_item(item, client=client)
                if payload is not None:
                    return payload

    for item in _extract_attr_or_key(interaction, "outputs") or []:
        if _extract_attr_or_key(item, "type") == "image":
            payload = _decode_image_item(item, client=client)
            if payload is not None:
                return payload

    output_image = _extract_attr_or_key(interaction, "output_image")
    if output_image is not None:
        payload = _decode_image_item(output_image, client=client)
        if payload is not None:
            return payload

    raise VisualBibleError("gemini-nano-banana-3 response contained no image payload.")


def _normalize_thinking_level(thinking_level: str) -> Literal["minimal", "medium", "high"]:
    norm = str(thinking_level).strip().lower()
    if norm not in VALID_NB3_THINKING_LEVELS:
        raise ValueError(
            f"Invalid NB3 thinking_level {thinking_level!r}; expected one of "
            f"{sorted(VALID_NB3_THINKING_LEVELS)}."
        )
    return norm  # type: ignore[return-value]


def build_plate_interaction_kwargs(
    plate_id: schemas.VisualBiblePlateId,
    *,
    ref_images_bytes: Sequence[bytes] = (),
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
) -> dict[str, Any]:
    """Construct verified ``interactions.create`` kwargs for a single NB3 reference plate."""
    spec = MASTER_PLATE_SPECS[plate_id]
    if spec.deterministic:
        raise ValueError(f"Plate {plate_id!r} is deterministic and does not use NB3.")

    norm_thinking = _normalize_thinking_level(thinking_level)
    prompt = MASTER_PLATE_PROMPTS[plate_id]
    if not ref_images_bytes:
        req_input: Any = prompt
    else:
        parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for raw_png in ref_images_bytes:
            parts.append(
                {
                    "type": "image",
                    "mime_type": "image/png",
                    "data": base64.b64encode(raw_png).decode("ascii"),
                }
            )
        req_input = parts

    return {
        "model": model_id,
        "input": req_input,
        "response_format": {
            "type": "image",
            "mime_type": "image/png",
            "aspect_ratio": spec.aspect_ratio,
            "image_size": spec.image_size,
            "background": spec.background,
        },
        "generation_config": {"thinking_level": norm_thinking},
    }


# ---------------------------------------------------------------------------
# Deterministic Obsidian Backdrop Plate ($0, Pure NumPy + Pillow)
# ---------------------------------------------------------------------------


def build_deterministic_backdrop_plate(
    out_path: Path,
    *,
    width: int = BACKDROP_WIDTH,
    height: int = BACKDROP_HEIGHT,
    seed: int = BACKDROP_SEED,
) -> Path:
    """Synthesize the deterministic 1920x1080 obsidian backdrop plate at $0.

    Matches Tier 1's ``obsidian_curiosity.png`` pixel synthesis algorithm:
      1. Elliptical radial obsidian lift (``#0B111C`` center -> ``#030509`` corner).
      2. Subtle upper-right cyan whisper (``#58C4DD`` @ 0.032 peak).
      3. Ultra-faint 48px dot matrix (~3.5% contrast) faded above caption safe zone.
      4. Static spatial ``+-1 LSB`` triangular-PDF dither (zero H.264 bitrate bloat).
    """
    sx = width / 1920.0
    sy = height / 1080.0

    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)

    cx, cy = 960.0 * sx, 486.0 * sy
    rx, ry = 1080.0 * sx, 680.0 * sy
    d = np.sqrt(((xs - cx) / rx) ** 2 + ((ys - cy) / ry) ** 2)
    w = np.clip(1.0 - d, 0.0, 1.0) ** 1.65

    center_rgb = np.array([11.0, 17.0, 28.0], dtype=np.float32)
    edge_rgb = np.array([3.0, 5.0, 9.0], dtype=np.float32)
    rgb = edge_rgb + w[..., None] * (center_rgb - edge_rgb)

    # Mood-tinted upper-right corner whisper (#58C4DD @ 0.032 peak)
    tint_rgb = np.array([88.0, 196.0, 221.0], dtype=np.float32)
    tx, ty = 1680.0 * sx, 140.0 * sy
    sig_x, sig_y = 560.0 * sx, 360.0 * sy
    glow = np.exp(-0.5 * (((xs - tx) / sig_x) ** 2 + ((ys - ty) / sig_y) ** 2))
    rgb += (0.032 * glow)[..., None] * (tint_rgb - edge_rgb)

    # Ultra-faint 48px dot matrix attenuated by radial vignette & caption-band fade
    step = 48.0 * sx
    half = 24.0 * sx
    dx_dot = np.mod(xs + half, step) - half
    dy_dot = np.mod(ys + half, step) - half
    r_dot = np.sqrt(dx_dot * dx_dot + dy_dot * dy_dot)
    dot_sigma = max(0.8, 1.15 * sx)
    dot_mask = np.exp(-((r_dot / dot_sigma) ** 2))
    cap_fade = np.clip((920.0 * sy - ys) / max(1.0, 110.0 * sy), 0.0, 1.0)
    dot_tint = np.array([8.0, 9.5, 11.5], dtype=np.float32)
    rgb += (dot_mask * w * cap_fade)[..., None] * dot_tint

    # Static spatial +-1 LSB triangular-PDF dither
    rng = np.random.default_rng(seed)
    dither = (
        rng.random((height, width, 3), dtype=np.float32)
        + rng.random((height, width, 3), dtype=np.float32)
        - 1.0
    )
    final_u8 = np.clip(np.rint(rgb + dither), 0.0, 255.0).astype(np.uint8)
    img = Image.fromarray(final_u8, mode="RGB")
    return _save_image_atomic(img, out_path)


# ---------------------------------------------------------------------------
# Style Contact Sheet Builder (1920x1080 2x2 Labeled CP-1 Approval Sheet, $0)
# ---------------------------------------------------------------------------


def _draw_checkerboard_badge(
    canvas: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    *,
    cell: int = 5,
) -> None:
    draw = ImageDraw.Draw(canvas)
    for row in range(0, h, cell):
        for col in range(0, w, cell):
            is_light = ((row // cell) + (col // cell)) % 2 == 0
            color = (34, 42, 56) if is_light else (16, 21, 30)
            draw.rectangle(
                [
                    x + col,
                    y + row,
                    min(x + col + cell - 1, x + w - 1),
                    min(y + row + cell - 1, y + h - 1),
                ],
                fill=color,
            )


def build_style_contact_sheet(
    plates: Mapping[str, Path],
    palette_hex: Mapping[str, str],
    out_path: Path,
    *,
    book_id: str = "",
    aesthetic_preset: str = "obsidian_isometric_minimal",
    model_id: str = GENMEDIA_MODEL,
    transparent_flags: Mapping[str, bool] | None = None,
    plate_sha256s: Mapping[str, str] | None = None,
    fonts_dir: Path | None = None,
) -> Path:
    """Build a crisp 1920x1080 2x2 labeled CP-1 approval contact sheet on ``#06090F``."""
    resolved_fonts = fonts_dir if fonts_dir is not None else _resolve_bundled_fonts_dir()
    font_title = _load_font(resolved_fonts, ("Inter-Bold.ttf", "Inter-SemiBold.ttf"), 24)
    font_meta = _load_font(resolved_fonts, ("Inter-Medium.ttf", "Inter-Regular.ttf"), 16)
    font_pill = _load_font(resolved_fonts, ("Inter-SemiBold.ttf", "Inter-Medium.ttf"), 14)
    font_mono = _load_font(resolved_fonts, ("JetBrainsMonoNL-Regular.ttf", "Inter-Regular.ttf"), 14)

    canvas = Image.new("RGB", (CONTACT_SHEET_WIDTH, CONTACT_SHEET_HEIGHT), _hex_to_rgb("#06090F"))
    draw = ImageDraw.Draw(canvas)

    # Top header bar (88px)
    top_bar_h = 88
    draw.rectangle([0, 0, CONTACT_SHEET_WIDTH, top_bar_h], fill=_hex_to_rgb("#0D1117"))
    draw.line(
        [(0, top_bar_h), (CONTACT_SHEET_WIDTH, top_bar_h)], fill=_hex_to_rgb("#30363D"), width=2
    )

    header_title = f"BOOK VISUAL BIBLE  ·  {book_id or 'untitled_book'}"
    draw.text((32, 18), header_title, fill=(240, 246, 252), font=font_title)
    subtitle = f"preset: {aesthetic_preset}   |   model: {model_id}"
    draw.text((32, 52), subtitle, fill=(139, 148, 158), font=font_meta)

    # 6 accent palette swatch pills along right side of top bar
    pill_w = 136
    pill_h = 34
    pill_gap = 12
    total_pills_w = (
        len(_CONTACT_SHEET_ACCENT_SWATCHES) * pill_w
        + (len(_CONTACT_SHEET_ACCENT_SWATCHES) - 1) * pill_gap
    )
    px = CONTACT_SHEET_WIDTH - 32 - total_pills_w
    py = (top_bar_h - pill_h) // 2

    for name, default_hex in _CONTACT_SHEET_ACCENT_SWATCHES:
        swatch_hex = str(palette_hex.get(name, default_hex)).upper()
        swatch_rgb = _hex_to_rgb(swatch_hex)
        draw.rounded_rectangle(
            [px, py, px + pill_w, py + pill_h],
            radius=10,
            fill=_hex_to_rgb("#161B22"),
            outline=_hex_to_rgb("#30363D"),
            width=1,
        )
        draw.ellipse([px + 10, py + 9, px + 26, py + 25], fill=swatch_rgb)
        draw.text(
            (px + 34, py + 8), f"{name} {swatch_hex[1:]}", fill=(230, 237, 243), font=font_pill
        )
        px += pill_w + pill_gap

    # 2x2 Grid: 2 x (916 x 464) tiles with 24px gutter
    margin_x = 32
    margin_top = top_bar_h + 24
    gutter = 24
    tile_w = 916
    tile_h = 464
    tile_bg = _hex_to_rgb("#080C14")
    border_col = _hex_to_rgb("#30363D")

    for idx, plate_id in enumerate(PLATE_ORDER):
        row = idx // 2
        col = idx % 2
        tx = margin_x + col * (tile_w + gutter)
        ty = margin_top + row * (tile_h + gutter)

        draw.rounded_rectangle(
            [tx, ty, tx + tile_w, ty + tile_h],
            radius=12,
            fill=tile_bg,
            outline=border_col,
            width=2,
        )

        spec = MASTER_PLATE_SPECS[plate_id]
        plate_path = plates.get(plate_id)
        is_transparent = (
            bool(transparent_flags.get(plate_id, spec.transparent_rgba))
            if transparent_flags is not None
            else spec.transparent_rgba
        )

        img_dims = "missing"
        if plate_path is not None and Path(plate_path).is_file():
            with Image.open(plate_path) as raw_im:
                orig_w, orig_h = raw_im.size
                img_dims = f"{orig_w}x{orig_h}"
                im_rgba = raw_im.convert("RGBA")

            inner_pad = 14
            max_w = tile_w - 2 * inner_pad
            max_h = tile_h - 2 * inner_pad - 36
            scale = min(max_w / max(1, im_rgba.width), max_h / max(1, im_rgba.height))
            new_w = max(1, round(im_rgba.width * scale))
            new_h = max(1, round(im_rgba.height * scale))
            resized = im_rgba.resize((new_w, new_h), Image.Resampling.LANCZOS)

            paste_x = tx + (tile_w - new_w) // 2
            paste_y = ty + inner_pad + (max_h - new_h) // 2
            tile_patch = Image.new("RGBA", (new_w, new_h), (*tile_bg, 255))
            composited = Image.alpha_composite(tile_patch, resized).convert("RGB")
            canvas.paste(composited, (paste_x, paste_y))

        # Optional RGBA corner badge with subtle checkerboard hint
        if is_transparent:
            badge_w, badge_h = 84, 26
            bx = tx + tile_w - badge_w - 14
            by = ty + 14
            draw.rounded_rectangle(
                [bx, by, bx + badge_w, by + badge_h],
                radius=6,
                fill=_hex_to_rgb("#161B22"),
                outline=_hex_to_rgb("#58C4DD"),
                width=1,
            )
            _draw_checkerboard_badge(canvas, bx + 6, by + 5, 16, 16, cell=4)
            draw.text((bx + 28, by + 5), "RGBA", fill=_hex_to_rgb("#58C4DD"), font=font_pill)

        # Bottom-left metadata overlay badge
        sha_full = ""
        if plate_sha256s is not None and plate_id in plate_sha256s:
            sha_full = plate_sha256s[plate_id]
        elif plate_path is not None and Path(plate_path).is_file():
            sha_full = schemas.file_sha256(plate_path)
        sha_short = sha_full.removeprefix("sha256:")[:12] if sha_full else "uncached"

        label_text = f"{spec.title}   |   {img_dims}   |   {sha_short}"
        badge_h = 32
        by0 = ty + tile_h - badge_h - 10
        draw.rounded_rectangle(
            [tx + 12, by0, tx + tile_w - 12, by0 + badge_h],
            radius=8,
            fill=_hex_to_rgb("#0D1117"),
            outline=_hex_to_rgb("#30363D"),
            width=1,
        )
        draw.text((tx + 24, by0 + 7), label_text, fill=(230, 237, 243), font=font_mono)

    return _save_image_atomic(canvas, out_path)


# ---------------------------------------------------------------------------
# Book Memory Linkage & Workspace Discovery Helpers
# ---------------------------------------------------------------------------


def _link_book_memory(book_dir: Path, bible_filename: str = "visual_bible.json") -> bool:
    """Update ``<book_dir>/book_memory.json`` with ``visual_bible_ref`` when present."""
    bm_path = book_dir / "book_memory.json"
    if not bm_path.is_file():
        return False
    memory = schemas.load_book_memory(bm_path)
    if memory.visual_bible_ref != bible_filename:
        memory.visual_bible_ref = bible_filename
        schemas.save_book_memory(memory, bm_path)
    return True


def resolve_book_visual_bible(
    workspace: str | Path,
) -> tuple[schemas.BookVisualBible | None, Path | None]:
    """Resolve and verify the book-level ``BookVisualBible`` for a chapter workspace.

    Checks (in priority order):
      1. ``<workspace>/../book_memory.json`` -> ``visual_bible_ref`` (if set)
      2. Direct sibling ``<workspace>/../visual_bible.json``
      3. Direct ``<workspace>/visual_bible.json`` (when a book_dir is passed directly)

    Verifies that all 4 canonical reference plate PNGs exist on disk before returning.
    Returns ``(bible, book_dir)`` or ``(None, None)``.
    """
    ws = Path(workspace).resolve()
    candidates: list[tuple[Path, Path]] = []

    parent_dir = ws.parent
    bm_path = parent_dir / "book_memory.json"
    if bm_path.is_file():
        try:
            bm = schemas.load_book_memory(bm_path)
            if bm.visual_bible_ref:
                ref_path = (parent_dir / bm.visual_bible_ref).resolve()
                candidates.append((ref_path, ref_path.parent))
        except (OSError, ValueError, ValidationError) as exc:
            logger.debug("Skipping unreadable book_memory.json at %s: %s", bm_path, exc)

    candidates.append((parent_dir / "visual_bible.json", parent_dir))
    candidates.append((ws / "visual_bible.json", ws))

    seen: set[Path] = set()
    for bible_path, book_dir in candidates:
        if bible_path in seen or not bible_path.is_file():
            continue
        seen.add(bible_path)
        try:
            bible = schemas.load_visual_bible(bible_path)
        except (OSError, ValueError, ValidationError) as exc:
            logger.debug("Skipping invalid visual_bible.json at %s: %s", bible_path, exc)
            continue
        if all((book_dir / entry.path).is_file() for entry in bible.reference_plates.values()):
            return bible, book_dir

    return None, None


# ---------------------------------------------------------------------------
# Core Bootstrap / Regenerate / Approve Operations
# ---------------------------------------------------------------------------


def _infer_book_id(book_dir: Path, explicit_book_id: str | None = None) -> str:
    if explicit_book_id:
        return explicit_book_id
    bm_path = book_dir / "book_memory.json"
    if bm_path.is_file():
        try:
            return schemas.load_book_memory(bm_path).book_id
        except (OSError, ValueError, ValidationError) as exc:
            logger.debug("Ignoring invalid book_memory.json at %s: %s", bm_path, exc)
    bible_path = book_dir / "visual_bible.json"
    if bible_path.is_file():
        try:
            return schemas.load_visual_bible(bible_path).book_id
        except (OSError, ValueError, ValidationError) as exc:
            logger.debug("Ignoring invalid visual_bible.json at %s: %s", bible_path, exc)
    return _sanitize_book_slug(book_dir.name)


def _probe_png_dimensions(path: Path) -> tuple[int, int]:
    with Image.open(path) as im:
        return int(im.width), int(im.height)


def _generate_single_plate(
    plate_id: schemas.VisualBiblePlateId,
    plates_dir: Path,
    *,
    client: Any | None,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
    usage_ledger: gemini_qa.UsageLedger | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> Path:
    spec = MASTER_PLATE_SPECS[plate_id]
    out_path = plates_dir / spec.filename
    if spec.deterministic:
        return build_deterministic_backdrop_plate(out_path)

    if client is None:
        raise VisualBibleConfigError("GenMedia client is required to generate NB3 plates.")

    norm_thinking = _normalize_thinking_level(thinking_level)
    ref_bytes: list[bytes] = []
    for ref_id in spec.reference_plate_ids:
        ref_path = plates_dir / MASTER_PLATE_SPECS[ref_id].filename
        if not ref_path.is_file():
            raise VisualBibleError(
                f"Cannot generate {plate_id!r}: prerequisite plate {ref_id!r} missing at {ref_path}"
            )
        ref_bytes.append(ref_path.read_bytes())

    req_kwargs = build_plate_interaction_kwargs(
        plate_id,
        ref_images_bytes=ref_bytes,
        model_id=model_id,
        thinking_level=norm_thinking,
    )
    t0 = time.monotonic()
    interaction = _call_with_transport_retry(
        lambda: client.interactions.create(**req_kwargs),
        sleep_fn=sleep_fn,
    )
    wall_s = time.monotonic() - t0
    if usage_ledger is not None:
        usage_ledger.record(
            gemini_qa.extract_usage_telemetry(
                interaction,
                model_id=model_id,
                endpoint="interactions",
                is_batch=False,
                fallback_image_count=1,
                fallback_image_size=spec.image_size,
                fallback_thinking_level=norm_thinking,
                wall_s=wall_s,
            )
        )
    png_bytes = _extract_image_bytes(interaction, client=client)

    # Verify the payload decodes as a valid image before writing atomically
    with Image.open(io.BytesIO(png_bytes)) as im:
        im.verify()

    return _save_bytes_atomic(out_path, png_bytes)


def _build_and_save_visual_bible(
    book_dir: Path,
    *,
    book_id: str,
    approved: bool,
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
    model_id: str = GENMEDIA_MODEL,
    fonts_dir: Path | None = None,
    world_kit: schemas.WorldKitRecord | None = None,
) -> tuple[schemas.BookVisualBible, Path, Path]:
    plates_dir = book_dir / "visual_bible"
    palette_hex = dict(schemas.OBSIDIAN_ISOMETRIC_DEFAULT_PALETTE)
    style_lock = schemas.VisualBibleStyleLock()

    plate_records: dict[schemas.VisualBiblePlateId, schemas.ReferencePlateRecord] = {}
    plate_paths: dict[str, Path] = {}
    plate_shas: dict[str, str] = {}
    transparent_flags: dict[str, bool] = {}

    for plate_id in PLATE_ORDER:
        spec = MASTER_PLATE_SPECS[plate_id]
        plate_path = plates_dir / spec.filename
        if not plate_path.is_file():
            raise VisualBibleError(f"Expected reference plate missing on disk: {plate_path}")
        sha = schemas.file_sha256(plate_path)
        w, h = _probe_png_dimensions(plate_path)
        rel_path = f"visual_bible/{spec.filename}"
        plate_records[plate_id] = schemas.ReferencePlateRecord(
            plate_id=plate_id,
            path=rel_path,
            sha256=sha,
            role=spec.role,
            transparent_rgba=spec.transparent_rgba,
            width_px=w,
            height_px=h,
        )
        plate_paths[plate_id] = plate_path
        plate_shas[plate_id] = sha
        transparent_flags[plate_id] = spec.transparent_rgba

    contact_sheet_rel = "visual_bible/style_contact_sheet.png"
    contact_sheet_path = build_style_contact_sheet(
        plate_paths,
        palette_hex,
        book_dir / contact_sheet_rel,
        book_id=book_id,
        aesthetic_preset="obsidian_isometric_minimal",
        model_id=model_id,
        transparent_flags=transparent_flags,
        plate_sha256s=plate_shas,
        fonts_dir=fonts_dir,
    )

    bible_sha = schemas.compute_visual_bible_sha256(
        aesthetic_preset="obsidian_isometric_minimal",
        palette_hex=palette_hex,
        style_lock=style_lock,
        reference_plates=plate_records,
        model_id=model_id,
    )

    now = datetime.now(UTC)
    bible = schemas.BookVisualBible(
        book_id=book_id,
        aesthetic_preset="obsidian_isometric_minimal",
        palette_hex=palette_hex,
        style_lock=style_lock,
        reference_plates=plate_records,
        style_contact_sheet_path=contact_sheet_rel,
        approved=approved,
        model_id=model_id,
        created_at=created_at or now,
        updated_at=updated_at,
        visual_bible_sha256=bible_sha,
        world_kit=world_kit,
    )
    bible_path = schemas.save_visual_bible(bible, book_dir / "visual_bible.json")
    _link_book_memory(book_dir, "visual_bible.json")
    return bible, bible_path, contact_sheet_path


def _plan_plates(
    book_dir: Path,
    *,
    target_plates: Sequence[schemas.VisualBiblePlateId],
    force: bool,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
) -> tuple[list[dict[str, Any]], float]:
    norm_thinking = _normalize_thinking_level(thinking_level)
    per_plate_est = round(NB3_2K_IMAGE_COST_USD + NB3_THINKING_ESTIMATE_USD[norm_thinking], 4)
    plates_dir = book_dir / "visual_bible"
    planned: list[dict[str, Any]] = []
    est_cost = 0.0

    for plate_id in target_plates:
        spec = MASTER_PLATE_SPECS[plate_id]
        plate_path = plates_dir / spec.filename
        cached = plate_path.is_file() and not force
        action = (
            "cache_hit"
            if cached
            else ("synthesize_local" if spec.deterministic else "generate_nb3")
        )
        plate_cost = 0.0 if (cached or spec.deterministic) else per_plate_est
        est_cost += plate_cost

        entry: dict[str, Any] = {
            "plate_id": plate_id,
            "path": f"visual_bible/{spec.filename}",
            "action": action,
            "cached": cached,
            "deterministic": spec.deterministic,
            "transparent_rgba": spec.transparent_rgba,
            "aspect_ratio": spec.aspect_ratio,
            "image_size": spec.image_size,
            "background": spec.background,
            "reference_plate_ids": list(spec.reference_plate_ids),
            "estimated_cost_usd": round(plate_cost, 4),
        }
        if not spec.deterministic:
            entry["model"] = model_id
            entry["prompt"] = MASTER_PLATE_PROMPTS[plate_id]
            entry["generation_config"] = {"thinking_level": norm_thinking}
        planned.append(entry)

    return planned, round(est_cost, 4)


def init_book_visual_bible(
    book_dir: str | Path,
    *,
    book_id: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    client: Any | None = None,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
    fonts_dir: Path | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, Any]:
    """Initialize (or update missing plates for) a book's Visual Bible."""
    norm_thinking = _normalize_thinking_level(thinking_level)
    resolved_dir = Path(book_dir).resolve()
    resolved_book_id = _infer_book_id(resolved_dir, book_id)
    planned, est_cost = _plan_plates(
        resolved_dir,
        target_plates=PLATE_ORDER,
        force=force,
        model_id=model_id,
        thinking_level=norm_thinking,
    )

    if dry_run:
        return {
            "ok": True,
            "action": "init_book",
            "dry_run": True,
            "book_dir": str(resolved_dir),
            "book_id": resolved_book_id,
            "aesthetic_preset": "obsidian_isometric_minimal",
            "model_id": model_id,
            "thinking_level": norm_thinking,
            "api_calls_planned": sum(1 for p in planned if p["action"] == "generate_nb3"),
            "estimated_cost_usd": est_cost,
            "plates": planned,
            "style_contact_sheet_path": "visual_bible/style_contact_sheet.png",
            "visual_bible_path": str(resolved_dir / "visual_bible.json"),
        }

    resolved_dir.mkdir(parents=True, exist_ok=True)
    plates_dir = resolved_dir / "visual_bible"
    plates_dir.mkdir(parents=True, exist_ok=True)

    existing_bible: schemas.BookVisualBible | None = None
    bible_json = resolved_dir / "visual_bible.json"
    if bible_json.is_file():
        try:
            existing_bible = schemas.load_visual_bible(bible_json)
        except (OSError, ValueError, ValidationError) as exc:
            logger.debug("Rebuilding invalid existing visual_bible.json at %s: %s", bible_json, exc)
            existing_bible = None

    needs_nb3 = any(p["action"] == "generate_nb3" for p in planned)
    active_client = client
    if needs_nb3 and active_client is None:
        active_client = make_genmedia_client()

    usage_ledger = gemini_qa.UsageLedger()
    generated_plates: list[str] = []
    for item in planned:
        plate_id: schemas.VisualBiblePlateId = item["plate_id"]
        if item["action"] in ("generate_nb3", "synthesize_local"):
            _generate_single_plate(
                plate_id,
                plates_dir,
                client=active_client,
                model_id=model_id,
                thinking_level=norm_thinking,
                usage_ledger=usage_ledger,
                sleep_fn=sleep_fn,
            )
            generated_plates.append(plate_id)

    keep_approved = (
        bool(existing_bible.approved) if (existing_bible and not generated_plates) else False
    )
    bible, saved_bible_path, sheet_path = _build_and_save_visual_bible(
        resolved_dir,
        book_id=resolved_book_id,
        approved=keep_approved,
        created_at=existing_bible.created_at if existing_bible else None,
        updated_at=datetime.now(UTC) if existing_bible else None,
        model_id=model_id,
        fonts_dir=fonts_dir,
        world_kit=existing_bible.world_kit if existing_bible else None,
    )
    book_memory_linked = (resolved_dir / "book_memory.json").is_file()

    return {
        "ok": True,
        "action": "init_book",
        "dry_run": False,
        "book_dir": str(resolved_dir),
        "book_id": bible.book_id,
        "thinking_level": norm_thinking,
        "visual_bible_path": str(saved_bible_path),
        "style_contact_sheet_path": str(sheet_path),
        "visual_bible_sha256": bible.visual_bible_sha256,
        "approved": bible.approved,
        "generated_plates": generated_plates,
        "book_memory_linked": book_memory_linked,
        "estimated_cost_usd": est_cost,
        "actual_api_cost_usd": usage_ledger.total_cost_usd,
        "usage_summary": usage_ledger.summary(),
        "plates": planned,
    }


def regenerate_plate(
    book_dir: str | Path,
    plate_id: schemas.VisualBiblePlateId,
    *,
    book_id: str | None = None,
    dry_run: bool = False,
    client: Any | None = None,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
    fonts_dir: Path | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, Any]:
    """Regenerate ONE reference plate, rebuild the contact sheet & hash, and reset ``approved=False``."""
    if plate_id not in MASTER_PLATE_SPECS:
        raise VisualBibleConfigError(
            f"Unknown plate_id {plate_id!r}. Expected one of: {', '.join(PLATE_ORDER)}"
        )

    norm_thinking = _normalize_thinking_level(thinking_level)
    resolved_dir = Path(book_dir).resolve()
    resolved_book_id = _infer_book_id(resolved_dir, book_id)
    planned, est_cost = _plan_plates(
        resolved_dir,
        target_plates=(plate_id,),
        force=True,
        model_id=model_id,
        thinking_level=norm_thinking,
    )

    if dry_run:
        return {
            "ok": True,
            "action": "regenerate",
            "plate_id": plate_id,
            "dry_run": True,
            "book_dir": str(resolved_dir),
            "book_id": resolved_book_id,
            "thinking_level": norm_thinking,
            "api_calls_planned": sum(1 for p in planned if p["action"] == "generate_nb3"),
            "estimated_cost_usd": est_cost,
            "plates": planned,
        }

    plates_dir = resolved_dir / "visual_bible"
    plates_dir.mkdir(parents=True, exist_ok=True)

    existing_bible: schemas.BookVisualBible | None = None
    bible_json = resolved_dir / "visual_bible.json"
    if bible_json.is_file():
        existing_bible = schemas.load_visual_bible(bible_json)

    spec = MASTER_PLATE_SPECS[plate_id]
    active_client = client
    if not spec.deterministic and active_client is None:
        active_client = make_genmedia_client()

    usage_ledger = gemini_qa.UsageLedger()
    _generate_single_plate(
        plate_id,
        plates_dir,
        client=active_client,
        model_id=model_id,
        thinking_level=norm_thinking,
        usage_ledger=usage_ledger,
        sleep_fn=sleep_fn,
    )

    bible, saved_bible_path, sheet_path = _build_and_save_visual_bible(
        resolved_dir,
        book_id=resolved_book_id,
        approved=False,
        created_at=existing_bible.created_at if existing_bible else None,
        updated_at=datetime.now(UTC),
        model_id=model_id,
        fonts_dir=fonts_dir,
        world_kit=existing_bible.world_kit if existing_bible else None,
    )
    return {
        "ok": True,
        "action": "regenerate",
        "plate_id": plate_id,
        "dry_run": False,
        "book_dir": str(resolved_dir),
        "book_id": bible.book_id,
        "thinking_level": norm_thinking,
        "visual_bible_path": str(saved_bible_path),
        "style_contact_sheet_path": str(sheet_path),
        "visual_bible_sha256": bible.visual_bible_sha256,
        "approved": bible.approved,
        "estimated_cost_usd": est_cost,
        "actual_api_cost_usd": usage_ledger.total_cost_usd,
        "usage_summary": usage_ledger.summary(),
    }


def approve_visual_bible(book_dir: str | Path) -> dict[str, Any]:
    """Mark ``visual_bible.json`` ``approved=True`` at CP-1 without altering ``visual_bible_sha256``."""
    resolved_dir = Path(book_dir).resolve()
    bible_path = resolved_dir / "visual_bible.json"
    if not bible_path.is_file():
        raise VisualBibleConfigError(
            f"visual_bible.json not found in {resolved_dir}. Run --init-book first."
        )

    bible = schemas.load_visual_bible(bible_path)
    missing_plates = [
        pid
        for pid, rec in bible.reference_plates.items()
        if not (resolved_dir / rec.path).is_file()
    ]
    if missing_plates:
        raise VisualBibleError(
            f"Cannot approve visual_bible.json; missing plate files on disk: {sorted(missing_plates)}"
        )

    bible.approved = True
    if bible.world_kit is not None:
        bible.world_kit.approved = True
    bible.updated_at = datetime.now(UTC)
    saved_path = schemas.save_visual_bible(bible, bible_path)
    book_memory_linked = _link_book_memory(resolved_dir, "visual_bible.json")

    return {
        "ok": True,
        "action": "approve",
        "book_dir": str(resolved_dir),
        "book_id": bible.book_id,
        "visual_bible_path": str(saved_path),
        "visual_bible_sha256": bible.visual_bible_sha256,
        "world_kit_sha256": bible.world_kit.world_kit_sha256 if bible.world_kit else None,
        "approved": bible.approved,
        "book_memory_linked": book_memory_linked,
    }


# ---------------------------------------------------------------------------
# Milestone 2B — Persistent Book-Wide Story World Kit (`--init-world`)
# ---------------------------------------------------------------------------


class LocatedDistrictPoint(BaseModel):
    """Structured normalized ``(u, v)`` center returned by ``--auto-locate-districts``."""

    district_id: str
    u: float = Field(..., ge=0.0, le=1.0)
    v: float = Field(..., ge=0.0, le=1.0)
    confidence: float = Field(1.0, ge=0.0, le=1.0)


class DistrictLocationAuditResult(BaseModel):
    """Structured ``gemini-helium`` response for 4K World Map district coordinate detection."""

    districts: list[LocatedDistrictPoint] = Field(default_factory=list)


def _atomic_link_or_copy(src: Path, dst: Path) -> None:
    """Atomically publish symlink (or copy on Windows) pointing ``dst`` to sibling ``src``."""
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


def _compute_tight_alpha_bounds(
    alpha: np.ndarray,
    *,
    threshold: int = 16,
) -> dict[str, float]:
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


def _make_helium_image_part(png_bytes: bytes) -> Any:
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


def build_silhouette_alignment_grid(
    *,
    width: int = 1536,
    height: int = 1024,
) -> bytes:
    """Synthesize a clean zero-text 3x2 transparent RGBA alignment-grid PNG for NB3 ($0)."""
    canvas = Image.new("RGBA", (int(width), int(height)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    divider_rgba = (*_hex_to_rgb("#30363D"), 96)

    col_w = width // 3
    row_h = height // 2
    for col in (1, 2):
        x = col * col_w
        draw.line([(x, 0), (x, height)], fill=divider_rgba, width=2)
    draw.line([(0, row_h), (width, row_h)], fill=divider_rgba, width=2)

    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


def _parse_world_spec_payload(
    *,
    world_spec_path: str | Path | None = None,
    world_spec: Mapping[str, Any] | None = None,
    archetype: schemas.WorldArchetype = "cyclic_lifecycle_campus",
    scope_mode: schemas.WorldScopeMode = "full_book",
) -> tuple[
    schemas.WorldArchetype,
    schemas.WorldScopeMode,
    list[schemas.WorldDistrictRecord],
    dict[str, schemas.RecurringPropRecord],
    dict[str, schemas.DiegeticMotifEntry],
]:
    """Load and strictly validate Story World districts, props, and motif grammar."""
    raw_spec: dict[str, Any] = {}
    if world_spec_path is not None:
        p = Path(world_spec_path)
        if not p.is_file():
            raise VisualBibleConfigError(f"World spec JSON file not found: {p}")
        raw_spec = json.loads(p.read_text(encoding="utf-8"))
    if world_spec is not None:
        raw_spec = {**raw_spec, **dict(world_spec)}

    eff_archetype = str(raw_spec.get("world_archetype", archetype))
    if eff_archetype not in WORLD_ARCHETYPES:
        raise VisualBibleConfigError(
            f"Unsupported world_archetype {eff_archetype!r}; expected one of {WORLD_ARCHETYPES}."
        )
    eff_scope = str(raw_spec.get("scope_mode", scope_mode))
    if eff_scope not in WORLD_SCOPE_MODES:
        raise VisualBibleConfigError(
            f"Unsupported scope_mode {eff_scope!r}; expected one of {WORLD_SCOPE_MODES}."
        )

    raw_districts = raw_spec.get("districts")
    if raw_districts is None:
        defaults = (
            DEFAULT_SINGLE_CHAPTER_DISTRICTS
            if eff_scope == "single_chapter"
            else DEFAULT_FULL_BOOK_DISTRICTS
        )
        raw_district_list: list[Mapping[str, Any]] = [dict(d) for d in defaults]
    elif isinstance(raw_districts, Mapping):
        raw_district_list = []
        for k, v in raw_districts.items():
            item = dict(v)
            item.setdefault("district_id", str(k))
            raw_district_list.append(item)
    elif isinstance(raw_districts, Sequence) and not isinstance(raw_districts, (str, bytes)):
        raw_district_list = [dict(d) for d in raw_districts]
    else:
        raise VisualBibleConfigError("world_spec.districts must be a list or mapping.")

    validated_districts: list[schemas.WorldDistrictRecord] = []
    seen_ids: set[str] = set()
    for item in raw_district_list:
        try:
            rec = schemas.WorldDistrictRecord.model_validate(item)
        except ValidationError as exc:
            raise VisualBibleConfigError(f"Invalid Story World district spec: {exc}") from exc
        if rec.district_id in seen_ids:
            raise VisualBibleConfigError(
                f"Duplicate district_id in world spec: {rec.district_id!r}"
            )
        seen_ids.add(rec.district_id)
        validated_districts.append(rec)

    raw_props = raw_spec.get("recurring_case_props", raw_spec.get("props")) or {}
    validated_props: dict[str, schemas.RecurringPropRecord] = {}
    if isinstance(raw_props, Mapping):
        for k, v in raw_props.items():
            p_item = dict(v)
            p_item.setdefault("prop_id", str(k))
            try:
                rec_p = schemas.RecurringPropRecord.model_validate(p_item)
            except ValidationError as exc:
                raise VisualBibleConfigError(f"Invalid recurring prop spec {k!r}: {exc}") from exc
            validated_props[rec_p.prop_id] = rec_p
    elif isinstance(raw_props, Sequence) and not isinstance(raw_props, (str, bytes)):
        for v in raw_props:
            try:
                rec_p = schemas.RecurringPropRecord.model_validate(v)
            except ValidationError as exc:
                raise VisualBibleConfigError(f"Invalid recurring prop spec: {exc}") from exc
            validated_props[rec_p.prop_id] = rec_p

    raw_motifs = raw_spec.get("diegetic_motif_grammar") or DEFAULT_DIEGETIC_MOTIF_GRAMMAR
    validated_motifs: dict[str, schemas.DiegeticMotifEntry] = {}
    if isinstance(raw_motifs, Mapping):
        for k, v in raw_motifs.items():
            m_item = dict(v)
            m_item.setdefault("color_name", str(k))
            try:
                rec_m = schemas.DiegeticMotifEntry.model_validate(m_item)
            except ValidationError as exc:
                raise VisualBibleConfigError(f"Invalid diegetic motif {k!r}: {exc}") from exc
            validated_motifs[str(k)] = rec_m

    return (
        eff_archetype,  # type: ignore[return-value]
        eff_scope,  # type: ignore[return-value]
        validated_districts,
        validated_props,
        validated_motifs,
    )


def build_world_map_prompt(
    *,
    archetype: schemas.WorldArchetype,
    scope_mode: schemas.WorldScopeMode,
    districts: Sequence[schemas.WorldDistrictRecord],
) -> str:
    """Build the 4K Discipline World Map prompt (strictly domain-named, zero chapter leaks)."""
    for dist in districts:
        if schemas.FORBIDDEN_CHAPTER_LABEL_RE.search(dist.label) or (
            schemas.FORBIDDEN_CHAPTER_LABEL_RE.search(dist.stage_tag)
        ):
            raise VisualBibleConfigError(
                f"District {dist.district_id!r} leaks a chapter number ({dist.label!r} / "
                f"{dist.stage_tag!r}); use timeless domain naming only."
            )

    archetype_desc = {
        "cyclic_lifecycle_campus": (
            "a cohesive cyclic architectural engineering campus arranged in a wide sweeping arc "
            "connected by slender elevated luminous teal (#5CD0B3) optical skyways"
        ),
        "layered_elevation_observatory": (
            "a stepped multi-tier architectural observatory rising across connected obsidian "
            "terraces linked by clean vertical glass light shafts and bridges"
        ),
        "constellation_archipelago": (
            "distinct sculpted obsidian architectural islands floating across deep void #06090F "
            "linked by hairline luminous optical conduits"
        ),
    }[archetype]

    scope_desc = (
        "Representing the single-topic 4-territory conceptual landscape below without inventing "
        "unrelated outside districts."
        if scope_mode == "single_chapter"
        else "Representing the full discipline-wide architectural territory map below."
    )

    district_clauses = [
        f"{d.label} (anchored near normalized u={d.center_norm[0]:.2f}, v={d.center_norm[1]:.2f}, "
        f"accent {d.accent_hex})"
        for d in districts
    ]
    districts_str = (
        "; ".join(district_clauses) if district_clauses else "interconnected obsidian plazas"
    )

    return (
        f"Ultra-crisp 4K 30-degree isometric architectural discipline world map depicting "
        f"{archetype_desc} floating on deep void #06090F, strictly matching the matte "
        f"charcoal-obsidian blocks (#0D1117, #161B22), hairline chamfered edges (#30363D), "
        f"and restrained luminous glass accents of the attached Master Style Reference plates. "
        f"{scope_desc} Architectural districts with generous dark negative space between clusters "
        f"for clean camera fly-in framing: {districts_str}. "
        f"Museum-grade Stripe-Press-meets-3Blue1Brown minimal architectural craft, controlled dark "
        f"ambient lighting, zero clutter, zero photorealistic faces. "
        f"HARD BAN: ABSOLUTELY ZERO text, zero letters, zero numbers, zero labels, zero street "
        f"signs, zero captions, zero logos, zero watermarks."
    )


def build_world_map_interaction_kwargs(
    *,
    ref_images_bytes: Sequence[bytes],
    archetype: schemas.WorldArchetype,
    scope_mode: schemas.WorldScopeMode,
    districts: Sequence[schemas.WorldDistrictRecord],
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
) -> dict[str, Any]:
    """Construct verified NB3 ``interactions.create`` kwargs for the 4K Discipline World Map."""
    norm_thinking = _normalize_thinking_level(thinking_level)
    prompt = build_world_map_prompt(
        archetype=archetype,
        scope_mode=scope_mode,
        districts=districts,
    )
    parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for raw_png in ref_images_bytes:
        parts.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(raw_png).decode("ascii"),
            }
        )
    return {
        "model": model_id,
        "input": parts,
        "response_format": {
            "type": "image",
            "mime_type": "image/png",
            "aspect_ratio": "16:9",
            "image_size": "4K",
            "background": "opaque",
        },
        "generation_config": {"thinking_level": norm_thinking},
        "store": True,
    }


def build_silhouette_sheet_interaction_kwargs(
    *,
    ref_images_bytes: Sequence[bytes],
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
) -> dict[str, Any]:
    """Construct verified NB3 ``interactions.create`` kwargs for the 3x2 RGBA silhouette sheet."""
    norm_thinking = _normalize_thinking_level(thinking_level)
    parts: list[dict[str, Any]] = [{"type": "text", "text": SILHOUETTE_SHEET_PROMPT_LOCK}]
    for raw_png in ref_images_bytes:
        parts.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(raw_png).decode("ascii"),
            }
        )
    return {
        "model": model_id,
        "input": parts,
        "response_format": {
            "type": "image",
            "mime_type": "image/png",
            "aspect_ratio": "3:2",
            "image_size": "2K",
            "background": "transparent",
        },
        "generation_config": {"thinking_level": norm_thinking},
        "store": True,
    }


def _flood_fill_border_mask(bg_cand: np.ndarray) -> np.ndarray:
    """Pure-NumPy border-connected flood fill over boolean ``bg_cand`` (H, W) with zero scipy."""
    h, w = bg_cand.shape
    if h == 0 or w == 0:
        return np.zeros((h, w), dtype=bool)
    filled = np.zeros((h, w), dtype=bool)
    filled[0, :] = bg_cand[0, :]
    filled[-1, :] = bg_cand[-1, :]
    filled[:, 0] = bg_cand[:, 0]
    filled[:, -1] = bg_cand[:, -1]
    if not bool(filled.any()):
        return filled

    flat_h = bg_cand.ravel()
    row_breaks = np.zeros(h * w, dtype=bool)
    row_breaks[0::w] = True
    row_runs = np.cumsum((~flat_h) | row_breaks)
    n_row_runs = int(row_runs[-1]) + 1

    flat_v = bg_cand.T.ravel()
    col_breaks = np.zeros(h * w, dtype=bool)
    col_breaks[0::h] = True
    col_runs = np.cumsum((~flat_v) | col_breaks)
    n_col_runs = int(col_runs[-1]) + 1

    for _ in range(64):
        prev_count = int(filled.sum())
        r_active = np.zeros(n_row_runs, dtype=bool)
        r_active[row_runs[filled.ravel()]] = True
        filled = (r_active[row_runs] & flat_h).reshape(h, w)

        c_active = np.zeros(n_col_runs, dtype=bool)
        c_active[col_runs[filled.T.ravel()]] = True
        filled = (c_active[col_runs] & flat_v).reshape(w, h).T
        if int(filled.sum()) == prev_count:
            break
    return filled


def _key_uniform_dark_void_background(
    cell: np.ndarray,
    *,
    bbox_alpha_threshold: int = 16,
    min_fg_fraction: float = 0.015,
    max_fg_fraction: float = 0.85,
) -> bool:
    """Key out a uniform dark-obsidian exterior background via border-connected flood fill.

    Returns ``True`` (mutating ``cell`` in-place) ONLY when the cell borders form a uniform
    dark obsidian void (Rec.709 luma <= 36) AND a distinct non-empty figure remains after
    flood-filling the exterior void (preserving enclosed dark mannequin facets while still
    rejecting flat solid opaque cells with no figure).
    """
    h, w = cell.shape[:2]
    if h < 16 or w < 16:
        return False

    c_rgb = cell[..., :3].astype(np.float32)
    border_rgb = np.concatenate([c_rgb[0, :], c_rgb[-1, :], c_rgb[:, 0], c_rgb[:, -1]], axis=0)
    bg_rgb = np.median(border_rgb, axis=0)
    bg_luma = float(0.2126 * bg_rgb[0] + 0.7152 * bg_rgb[1] + 0.0722 * bg_rgb[2])
    if bg_luma > 36.0:
        return False

    border_dist = np.linalg.norm(border_rgb - bg_rgb[None, :], axis=1)
    if float(np.percentile(border_dist, 90)) > 14.0:
        return False

    dist = np.linalg.norm(c_rgb - bg_rgb[None, None, :], axis=2)
    tol = max(5.5, min(10.0, float(np.percentile(border_dist, 98)) + 2.0))
    exterior = _flood_fill_border_mask(dist <= tol)

    fg_frac = float((~exterior).mean())
    if not (min_fg_fraction <= fg_frac <= max_fg_fraction):
        return False

    c_alpha = cell[..., 3].copy()
    c_alpha[exterior] = 0

    # Smooth 1-2px anti-aliased transition strictly on foreground pixels touching the exterior
    ext_dilated = exterior.copy()
    ext_dilated[1:, :] |= exterior[:-1, :]
    ext_dilated[:-1, :] |= exterior[1:, :]
    ext_dilated[:, 1:] |= exterior[:, :-1]
    ext_dilated[:, :-1] |= exterior[:, 1:]
    soft_band = (~exterior) & ext_dilated & (dist < (tol + 8.0))
    if bool(soft_band.any()):
        soft_frac = np.clip((dist[soft_band] - tol) / 8.0, 0.0, 1.0)
        c_alpha[soft_band] = np.clip(
            np.rint(c_alpha[soft_band].astype(np.float32) * soft_frac), 0.0, 255.0
        ).astype(np.uint8)

    if int(c_alpha.min()) >= bbox_alpha_threshold:
        return False

    cell[..., 3] = c_alpha
    cell[c_alpha == 0, :3] = 0
    return True


def slice_silhouette_pose_sheet(
    sheet_source: str | Path | Image.Image,
    out_dir: str | Path,
    *,
    canvas_size: int = SILHOUETTE_POSE_CANVAS_PX,
    shave_px: int = 8,
    alpha_fringe_cutoff: int = 8,
    bbox_alpha_threshold: int = 16,
    baseline_y_frac: float = 0.90,
    min_pad_frac: float = 0.10,
    min_opaque_fraction: float = 0.02,
    max_opaque_fraction: float = 0.70,
    book_dir: Path | None = None,
) -> dict[schemas.SilhouettePoseName, schemas.SilhouettePoseRecord]:
    """Pure-NumPy/Pillow tight-alpha-bbox cell slicer for the 3x2 silhouette pose sheet.

    Splits the ``W x H`` sheet into 6 equal ``(W // 3, H // 2)`` cells, shaves an ``8 px``
    inner border guard, runs Stage 1 RGBA micro-alpha cleanup (``alpha < 8 -> 0``) and dark
    matte de-fringing (with a border-connected dark-void flood-fill fallback if NB3 emits an
    opaque obsidian canvas), extracts the tight ``alpha >= 16`` bounding box, and scales/pastes
    each figure proportionally onto a uniform ``768 x 768`` RGBA canvas with locked bottom
    baseline (``y_bottom = 0.90 * 768``) and ``>= 10%`` transparent side/top margins
    (zero edge clipping, ``min_alpha == 0``).
    """
    if isinstance(sheet_source, (str, Path)):
        with Image.open(sheet_source) as raw_im:
            sheet_rgba = raw_im.convert("RGBA").copy()
    else:
        sheet_rgba = sheet_source.convert("RGBA")

    w, h = sheet_rgba.size
    if w < 96 or h < 64:
        raise VisualBibleError(f"Silhouette pose sheet too small to slice into 3x2 cells: {w}x{h}")

    arr = np.asarray(sheet_rgba, dtype=np.uint8)
    out_path_dir = Path(out_dir)
    out_path_dir.mkdir(parents=True, exist_ok=True)

    cell_w = w // 3
    cell_h = h // 2
    pad_px = math.ceil(canvas_size * float(min_pad_frac))
    baseline_y_px = round(canvas_size * float(baseline_y_frac))
    max_w = canvas_size - 2 * pad_px
    max_h = baseline_y_px - pad_px
    if max_w < 32 or max_h < 32:
        raise ValueError(
            f"Invalid canvas_size={canvas_size} / baseline_y_frac={baseline_y_frac} / "
            f"min_pad_frac={min_pad_frac}: insufficient interior space."
        )

    edge_rgb = np.array([8.0, 12.0, 20.0], dtype=np.float32)
    records: dict[schemas.SilhouettePoseName, schemas.SilhouettePoseRecord] = {}

    for idx, pose_name in enumerate(SILHOUETTE_POSE_ORDER):
        row = idx // 3
        col = idx % 3
        x0 = col * cell_w
        x1 = (col + 1) * cell_w if col < 2 else w
        y0 = row * cell_h
        y1 = (row + 1) * cell_h if row < 1 else h

        cw = x1 - x0
        ch = y1 - y0
        eff_shave = min(int(shave_px), cw // 20, ch // 20)
        cell = arr[y0 + eff_shave : y1 - eff_shave, x0 + eff_shave : x1 - eff_shave].copy()

        # Fallback for opaque dark-obsidian NB3 sprite sheets: border-connected void keying
        if int(cell[..., 3].min()) >= bbox_alpha_threshold:
            _key_uniform_dark_void_background(
                cell,
                bbox_alpha_threshold=bbox_alpha_threshold,
            )

        # Stage 1 RGBA fringe cleanup (`alpha < 8 -> 0` + dark matte de-fringing)
        c_alpha = cell[..., 3]
        c_rgb = cell[..., :3].astype(np.float32)
        c_alpha[c_alpha < alpha_fringe_cutoff] = 0
        c_rgb[c_alpha == 0] = 0.0
        fringe = (c_alpha >= alpha_fringe_cutoff) & (c_alpha < 32)
        if bool(fringe.any()):
            denom = float(max(1, 32 - alpha_fringe_cutoff))
            frac = ((c_alpha[fringe].astype(np.float32) - float(alpha_fringe_cutoff)) / denom)[
                ..., None
            ]
            c_rgb[fringe] = edge_rgb * (1.0 - frac) + c_rgb[fringe] * frac
        cell[..., :3] = np.clip(np.rint(c_rgb), 0.0, 255.0).astype(np.uint8)
        cell[..., 3] = c_alpha

        if int(c_alpha.min()) >= bbox_alpha_threshold:
            raise VisualBibleError(
                f"Silhouette cell {idx + 1} ({pose_name}) lacks transparent alpha background "
                f"(min_alpha={int(c_alpha.min())})."
            )

        mask = c_alpha >= bbox_alpha_threshold
        if not bool(mask.any()):
            raise VisualBibleError(
                f"Silhouette cell {idx + 1} ({pose_name}) is empty after alpha fringe cleanup."
            )

        cell_opaque_frac = float(mask.mean())
        if cell_opaque_frac > 0.88:
            raise VisualBibleError(
                f"Silhouette cell {idx + 1} ({pose_name}) is overfilled/fused "
                f"(cell_opaque_fraction={cell_opaque_frac:.3f})."
            )

        ys, xs = np.nonzero(mask)
        bx0, bx1 = int(xs.min()), int(xs.max()) + 1
        by0, by1 = int(ys.min()), int(ys.max()) + 1
        crop_w = bx1 - bx0
        crop_h = by1 - by0

        cropped = Image.fromarray(cell[by0:by1, bx0:bx1], mode="RGBA")
        scale = min(max_w / max(1, crop_w), max_h / max(1, crop_h))
        new_w = max(1, min(max_w, round(crop_w * scale)))
        new_h = max(1, min(max_h, round(crop_h * scale)))
        resized = cropped.resize((new_w, new_h), Image.Resampling.LANCZOS)

        res_arr = np.asarray(resized, dtype=np.uint8).copy()
        res_arr[res_arr[..., 3] < alpha_fringe_cutoff] = 0

        out_arr = np.zeros((canvas_size, canvas_size, 4), dtype=np.uint8)
        paste_x = (canvas_size - new_w) // 2
        paste_y = baseline_y_px - new_h
        out_arr[paste_y : paste_y + new_h, paste_x : paste_x + new_w] = res_arr

        out_alpha = out_arr[..., 3]
        if int(out_alpha.min()) != 0:
            raise VisualBibleError(
                f"Sliced pose {pose_name!r} failed transparency check (min_alpha={int(out_alpha.min())})."
            )

        # Guarantee zero edge clipping along all 4 canvas borders
        if (
            int(out_alpha[0, :].max()) > 0
            or int(out_alpha[-1, :].max()) > 0
            or int(out_alpha[:, 0].max()) > 0
            or int(out_alpha[:, -1].max()) > 0
        ):
            raise VisualBibleError(f"Sliced pose {pose_name!r} clipped against canvas border.")

        opaque_frac = round(float((out_alpha >= bbox_alpha_threshold).mean()), 6)
        if not (float(min_opaque_fraction) <= opaque_frac <= float(max_opaque_fraction)):
            raise VisualBibleError(
                f"Sliced pose {pose_name!r} opaque_fraction={opaque_frac:.4f} outside "
                f"[{min_opaque_fraction}, {max_opaque_fraction}]."
            )

        tight_box = schemas.NormalizedBox(
            **_compute_tight_alpha_bounds(out_alpha, threshold=bbox_alpha_threshold)
        )
        pose_spec = SILHOUETTE_POSE_SPECS[pose_name]
        pose_file = out_path_dir / pose_spec.filename
        _save_image_atomic(Image.fromarray(out_arr, mode="RGBA"), pose_file)

        if book_dir is not None:
            try:
                rel_pose_path = pose_file.resolve().relative_to(Path(book_dir).resolve()).as_posix()
            except ValueError:
                rel_pose_path = f"visual_bible/{SILHOUETTE_POSES_DIRNAME}/{pose_spec.filename}"
        else:
            rel_pose_path = f"visual_bible/{SILHOUETTE_POSES_DIRNAME}/{pose_spec.filename}"

        records[pose_name] = schemas.SilhouettePoseRecord(
            pose=pose_name,
            path=rel_pose_path,
            sha256=schemas.file_sha256(pose_file),
            rim_hex=pose_spec.rim_hex,
            width_px=canvas_size,
            height_px=canvas_size,
            opaque_fraction=opaque_frac,
            tight_bbox=tight_box,
        )

    return records


def compile_book_unifier_cube(
    out_path: str | Path,
    **kwargs: Any,
) -> dict[str, Any]:
    """Delegate book-level ``33x33x33`` ``.cube`` LUT compilation to ``genmedia_assets`` ($0)."""
    import genmedia_assets

    return genmedia_assets.compile_book_unifier_cube(out_path, **kwargs)


def auto_locate_districts(
    map_image_path: str | Path,
    districts: Sequence[schemas.WorldDistrictRecord],
    *,
    client: Any | None = None,
    model_id: str = gemini_qa.GEMINI_CRITIC_MODEL,
    usage_ledger: gemini_qa.UsageLedger | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> list[schemas.WorldDistrictRecord]:
    """Locate normalized ``(u, v)`` coordinates for each district via ``gemini_qa.run_helium_structured_audit``."""
    if not districts:
        return []
    img_path = Path(map_image_path)
    if not img_path.is_file():
        raise FileNotFoundError(f"World map image not found for district location: {img_path}")

    active_client = client if client is not None else make_genmedia_client()

    # Send <= 1080p image bytes to minimize input tokens while keeping pin localization crisp
    with Image.open(img_path) as im:
        rgb_im = im.convert("RGB")
        if (
            rgb_im.width > WORLD_MAP_PREVIEW_MAX_SIZE[0]
            or rgb_im.height > WORLD_MAP_PREVIEW_MAX_SIZE[1]
        ):
            rgb_im.thumbnail(WORLD_MAP_PREVIEW_MAX_SIZE, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb_im.save(buf, format="PNG")
        img_bytes = buf.getvalue()

    district_lines = [
        f"- district_id={d.district_id!r}, label={d.label!r}, stage_tag={d.stage_tag!r}, "
        f"accent_hex={d.accent_hex}, hint_uv=({d.center_norm[0]:.2f}, {d.center_norm[1]:.2f})"
        for d in districts
    ]
    prompt = (
        "Locate the visual center coordinates (u, v) normalized to [0.0, 1.0] (u=0 left edge, "
        "u=1 right edge, v=0 top edge, v=1 bottom edge) for each named architectural district on "
        "this dark-obsidian isometric Discipline World Map. Keep coordinates inside [0.08, 0.92] "
        "and return strict JSON matching the schema.\n"
        "Districts to locate:\n" + "\n".join(district_lines)
    )
    img_part = _make_helium_image_part(img_bytes)
    parsed, tel = gemini_qa.run_helium_structured_audit(
        active_client,
        [prompt, img_part],
        DistrictLocationAuditResult,
        model_id=model_id,
        thinking_level="low",
        temperature=0.0,
        sleep_fn=sleep_fn,
    )
    if usage_ledger is not None:
        usage_ledger.record(tel)

    located_map = {pt.district_id: pt for pt in parsed.districts}
    updated: list[schemas.WorldDistrictRecord] = []
    for dist in districts:
        pt = located_map.get(dist.district_id)
        if pt is not None:
            u_clamped = round(max(0.08, min(0.92, float(pt.u))), 4)
            v_clamped = round(max(0.08, min(0.92, float(pt.v))), 4)
            updated.append(dist.model_copy(update={"center_norm": (u_clamped, v_clamped)}))
        else:
            updated.append(dist)
    return updated


def _build_world_map_preview(map_path: Path, preview_path: Path) -> Path:
    """Create a 1080p PNG preview of the 4K Discipline World Map for CP-1 review ($0)."""
    with Image.open(map_path) as im:
        rgb_im = im.convert("RGB")
        if (
            rgb_im.width > WORLD_MAP_PREVIEW_MAX_SIZE[0]
            or rgb_im.height > WORLD_MAP_PREVIEW_MAX_SIZE[1]
        ):
            rgb_im.thumbnail(WORLD_MAP_PREVIEW_MAX_SIZE, Image.Resampling.LANCZOS)
        return _save_image_atomic(rgb_im, preview_path)


def _sync_book_memory_world_bible(
    book_dir: Path,
    *,
    book_id: str,
    world_kit: schemas.WorldKitRecord,
    districts: Sequence[schemas.WorldDistrictRecord],
    recurring_props: Mapping[str, schemas.RecurringPropRecord],
    motif_grammar: Mapping[str, schemas.DiegeticMotifEntry],
) -> Path:
    """Persist ``BookMemory.world_bible`` in ``<book_dir>/book_memory.json`` atomically."""
    bm_path = book_dir / "book_memory.json"
    if bm_path.is_file():
        memory = schemas.load_book_memory(bm_path)
    else:
        memory = schemas.BookMemory(
            book_id=book_id,
            book_title=book_id.replace("_", " ").title(),
            visual_bible_ref="visual_bible.json",
        )

    existing_props: dict[str, schemas.RecurringPropRecord] = {}
    if memory.world_bible is not None:
        existing_props.update(memory.world_bible.recurring_case_props)
    existing_props.update(recurring_props)

    motif_colors = {entry.color_name: entry.hex for entry in motif_grammar.values()}
    memory.visual_bible_ref = memory.visual_bible_ref or "visual_bible.json"
    memory.world_bible = schemas.WorldBibleRegistry(
        world_map_4k_path=world_kit.world_map_4k_path,
        world_archetype=world_kit.world_archetype,
        scope_mode=world_kit.scope_mode,
        districts={d.district_id: d for d in districts},
        silhouette_pose_dir=f"visual_bible/{SILHOUETTE_POSES_DIRNAME}",
        recurring_case_props=existing_props,
        diegetic_motif_grammar=dict(motif_grammar),
        motif_colors=motif_colors,
    )
    return schemas.save_book_memory(memory, bm_path)


def init_world_kit(
    book_dir: str | Path,
    *,
    book_id: str | None = None,
    world_spec_path: str | Path | None = None,
    world_spec: Mapping[str, Any] | None = None,
    archetype: schemas.WorldArchetype = "cyclic_lifecycle_campus",
    scope_mode: schemas.WorldScopeMode = "full_book",
    auto_locate_districts_flag: bool = False,
    regenerate_target: Literal["map", "silhouettes", "lut"] | None = None,
    force: bool = False,
    dry_run: bool = False,
    client: Any | None = None,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
    max_silhouette_retries: int = 1,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, Any]:
    """Initialize or update Milestone 2B Story World Kit without altering 4-plate ``visual_bible_sha256``.

    Generates:
      1. ``visual_bible/world_map_4k.png`` (4K 16:9 Discipline World Map + 1080p preview)
      2. ``visual_bible/silhouette_poses_rgba.png`` (3x2 lean unmuscled mannequin RGBA sheet)
         sliced via tight-alpha-bbox slicer into 6 uniform ``768x768`` RGBA poses under
         ``visual_bible/poses/pose_{1..6}_{name}.png``
      3. ``visual_bible/book_unifier.cube`` (``33x33x33`` Adobe 3D LUT via ``genmedia_assets``)
      4. Optional ``--auto-locate-districts`` via ``gemini_qa.run_helium_structured_audit()``
      5. Syncs ``BookVisualBible.world_kit`` (preserving ``visual_bible_sha256``!) AND
         ``BookMemory.world_bible``.
    """
    norm_thinking = _normalize_thinking_level(thinking_level)
    resolved_dir = Path(book_dir).resolve()
    resolved_book_id = _infer_book_id(resolved_dir, book_id)

    eff_archetype, eff_scope, districts, recurring_props, motif_grammar = _parse_world_spec_payload(
        world_spec_path=world_spec_path,
        world_spec=world_spec,
        archetype=archetype,
        scope_mode=scope_mode,
    )

    plates_dir = resolved_dir / "visual_bible"
    map_path = plates_dir / WORLD_MAP_4K_FILENAME
    map_compat_path = plates_dir / WORLD_MAP_4K_COMPAT_ALIAS
    preview_path = plates_dir / WORLD_MAP_PREVIEW_FILENAME
    sheet_path = plates_dir / SILHOUETTE_SHEET_FILENAME
    poses_dir = plates_dir / SILHOUETTE_POSES_DIRNAME
    cube_path = plates_dir / BOOK_LUT_CUBE_FILENAME

    regen_map = force or regenerate_target == "map" or (not map_path.is_file())
    regen_sil = force or regenerate_target == "silhouettes" or (not sheet_path.is_file())
    regen_lut = force or regenerate_target == "lut" or (not cube_path.is_file())

    map_prompt = build_world_map_prompt(
        archetype=eff_archetype,
        scope_mode=eff_scope,
        districts=districts,
    )

    think_est = NB3_THINKING_ESTIMATE_USD[norm_thinking]
    map_est = round(NB3_4K_IMAGE_COST_USD + think_est, 4) if regen_map else 0.0
    sil_est = round(NB3_2K_IMAGE_COST_USD + think_est, 4) if regen_sil else 0.0
    loc_est = 0.004 if auto_locate_districts_flag else 0.0
    est_cost = round(map_est + sil_est + loc_est, 4)

    api_calls_planned = (
        (1 if regen_map else 0) + (1 if regen_sil else 0) + (1 if auto_locate_districts_flag else 0)
    )
    artifacts_plan = [
        {
            "artifact": "world_map_4k",
            "path": f"visual_bible/{WORLD_MAP_4K_FILENAME}",
            "action": "generate_nb3" if regen_map else "cache_hit",
            "image_size": "4K",
            "aspect_ratio": "16:9",
            "target_dimensions": list(WORLD_MAP_4K_TARGET_SIZE),
            "estimated_cost_usd": map_est,
        },
        {
            "artifact": "silhouette_poses_rgba",
            "path": f"visual_bible/{SILHOUETTE_SHEET_FILENAME}",
            "poses_dir": f"visual_bible/{SILHOUETTE_POSES_DIRNAME}",
            "action": "generate_nb3" if regen_sil else "cache_hit",
            "image_size": "2K",
            "aspect_ratio": "3:2",
            "pose_canvas_px": SILHOUETTE_POSE_CANVAS_PX,
            "estimated_cost_usd": sil_est,
        },
        {
            "artifact": "book_unifier_cube",
            "path": f"visual_bible/{BOOK_LUT_CUBE_FILENAME}",
            "action": "compile_local_lut" if regen_lut else "cache_hit",
            "lut_size": 33,
            "estimated_cost_usd": 0.0,
        },
    ]

    if dry_run:
        return {
            "ok": True,
            "action": "init_world",
            "dry_run": True,
            "book_dir": str(resolved_dir),
            "book_id": resolved_book_id,
            "world_archetype": eff_archetype,
            "scope_mode": eff_scope,
            "model_id": model_id,
            "thinking_level": norm_thinking,
            "auto_locate_districts": auto_locate_districts_flag,
            "api_calls_planned": api_calls_planned,
            "estimated_cost_usd": est_cost,
            "world_map_prompt": map_prompt,
            "silhouette_sheet_prompt": SILHOUETTE_SHEET_PROMPT_LOCK,
            "districts": [d.model_dump(mode="json") for d in districts],
            "artifacts": artifacts_plan,
        }

    bible_path = resolved_dir / "visual_bible.json"
    if not bible_path.is_file():
        raise VisualBibleConfigError(
            f"visual_bible.json not found in {resolved_dir}. Run --init-book before --init-world."
        )
    bible = schemas.load_visual_bible(bible_path)
    original_bible_sha = bible.visual_bible_sha256

    for req_pid in ("ref_world_isometric", "ref_metaphor_object", "ref_human_silhouette"):
        req_path = resolved_dir / bible.reference_plates[req_pid].path  # type: ignore[index]
        if not req_path.is_file():
            raise VisualBibleError(
                f"Cannot initialize Story World: prerequisite plate {req_pid!r} missing at {req_path}"
            )

    needs_client = regen_map or regen_sil or auto_locate_districts_flag
    active_client = client
    if needs_client and active_client is None:
        active_client = make_genmedia_client()

    plates_dir.mkdir(parents=True, exist_ok=True)
    usage_ledger = gemini_qa.UsageLedger()
    generated_artifacts: list[str] = []

    # 1. 4K Discipline World Map (`visual_bible/world_map_4k.png`)
    if regen_map:
        assert active_client is not None
        map_refs = [
            (resolved_dir / bible.reference_plates["ref_world_isometric"].path).read_bytes(),
            (resolved_dir / bible.reference_plates["ref_metaphor_object"].path).read_bytes(),
        ]
        map_kwargs = build_world_map_interaction_kwargs(
            ref_images_bytes=map_refs,
            archetype=eff_archetype,
            scope_mode=eff_scope,
            districts=districts,
            model_id=model_id,
            thinking_level=norm_thinking,
        )
        t0 = time.monotonic()
        map_ix = _call_with_transport_retry(
            lambda: active_client.interactions.create(**map_kwargs),
            sleep_fn=sleep_fn,
        )
        wall_s = time.monotonic() - t0
        usage_ledger.record(
            gemini_qa.extract_usage_telemetry(
                map_ix,
                model_id=model_id,
                endpoint="interactions",
                is_batch=False,
                fallback_image_count=1,
                fallback_image_size="4K",
                fallback_thinking_level=norm_thinking,
                wall_s=wall_s,
            )
        )
        map_bytes = _extract_image_bytes(map_ix, client=active_client)
        with Image.open(io.BytesIO(map_bytes)) as im_check:
            im_check.verify()
        _save_bytes_atomic(map_path, map_bytes)
        generated_artifacts.append("world_map_4k")

    _atomic_link_or_copy(map_path, map_compat_path)
    if regen_map or not preview_path.is_file():
        _build_world_map_preview(map_path, preview_path)

    map_dims = _probe_png_dimensions(map_path)

    # 2. Lean, Unmuscled 6-Pose Obsidian Silhouette RGBA Sheet + Tight-Alpha-BBox Cell Slicer
    pose_records: dict[schemas.SilhouettePoseName, schemas.SilhouettePoseRecord]
    if regen_sil:
        assert active_client is not None
        grid_bytes = build_silhouette_alignment_grid()
        sil_ref_bytes = (
            resolved_dir / bible.reference_plates["ref_human_silhouette"].path
        ).read_bytes()
        sil_kwargs = build_silhouette_sheet_interaction_kwargs(
            ref_images_bytes=[grid_bytes, sil_ref_bytes],
            model_id=model_id,
            thinking_level=norm_thinking,
        )
        last_slice_err: Exception | None = None
        pose_records = {}
        for _attempt in range(max(0, int(max_silhouette_retries)) + 1):
            t0 = time.monotonic()
            sil_ix = _call_with_transport_retry(
                lambda: active_client.interactions.create(**sil_kwargs),
                sleep_fn=sleep_fn,
            )
            wall_s = time.monotonic() - t0
            usage_ledger.record(
                gemini_qa.extract_usage_telemetry(
                    sil_ix,
                    model_id=model_id,
                    endpoint="interactions",
                    is_batch=False,
                    fallback_image_count=1,
                    fallback_image_size="2K",
                    fallback_thinking_level=norm_thinking,
                    wall_s=wall_s,
                )
            )
            sheet_bytes = _extract_image_bytes(sil_ix, client=active_client)
            with Image.open(io.BytesIO(sheet_bytes)) as im_check:
                im_check.verify()
            _save_bytes_atomic(sheet_path, sheet_bytes)
            try:
                pose_records = slice_silhouette_pose_sheet(
                    sheet_path,
                    poses_dir,
                    canvas_size=SILHOUETTE_POSE_CANVAS_PX,
                    book_dir=resolved_dir,
                )
                last_slice_err = None
                break
            except VisualBibleError as exc:
                last_slice_err = exc
                logger.warning("Silhouette pose sheet slicing failed (%s); retrying.", exc)
        if last_slice_err is not None:
            raise last_slice_err
        generated_artifacts.append("silhouette_poses_rgba")
    else:
        # Reuse existing pose records when valid on disk, or re-slice locally from cached sheet
        if (
            bible.world_kit is not None
            and len(bible.world_kit.silhouette_poses) == len(SILHOUETTE_POSE_ORDER)
            and all(
                (resolved_dir / bible.world_kit.silhouette_poses[p].path).is_file()
                for p in SILHOUETTE_POSE_ORDER
            )
        ):
            pose_records = dict(bible.world_kit.silhouette_poses)
        else:
            pose_records = slice_silhouette_pose_sheet(
                sheet_path,
                poses_dir,
                canvas_size=SILHOUETTE_POSE_CANVAS_PX,
                book_dir=resolved_dir,
            )

    # 3. Book-Level 33x33x33 `.cube` 3D LUT (`visual_bible/book_unifier.cube`, $0)
    if regen_lut:
        lut_info = compile_book_unifier_cube(cube_path)
        cube_sha = str(lut_info["sha256"])
        generated_artifacts.append("book_unifier_cube")
    else:
        cube_sha = schemas.file_sha256(cube_path)

    # 4. Optional `--auto-locate-districts` via `gemini_qa.run_helium_structured_audit()`
    resolved_districts = list(districts)
    if (
        not auto_locate_districts_flag
        and not force
        and world_spec_path is None
        and world_spec is None
        and bible.world_kit is not None
        and bible.world_kit.districts
    ):
        existing_by_id = {d.district_id: d for d in bible.world_kit.districts}
        resolved_districts = [
            d.model_copy(update={"center_norm": existing_by_id[d.district_id].center_norm})
            if d.district_id in existing_by_id
            else d
            for d in resolved_districts
        ]
    elif auto_locate_districts_flag:
        assert active_client is not None
        locate_img = preview_path if preview_path.is_file() else map_path
        resolved_districts = auto_locate_districts(
            locate_img,
            resolved_districts,
            client=active_client,
            usage_ledger=usage_ledger,
            sleep_fn=sleep_fn,
        )

    keep_world_approved = bool(
        bible.world_kit is not None
        and bible.world_kit.approved
        and not generated_artifacts
        and not auto_locate_districts_flag
    )
    world_kit = schemas.WorldKitRecord(
        world_archetype=eff_archetype,
        scope_mode=eff_scope,
        world_map_4k_path=f"visual_bible/{WORLD_MAP_4K_FILENAME}",
        world_map_4k_sha256=schemas.file_sha256(map_path),
        world_map_preview_path=f"visual_bible/{WORLD_MAP_PREVIEW_FILENAME}",
        world_map_dimensions=map_dims,
        silhouette_sheet_path=f"visual_bible/{SILHOUETTE_SHEET_FILENAME}",
        silhouette_sheet_sha256=schemas.file_sha256(sheet_path),
        silhouette_poses=pose_records,
        districts=resolved_districts,
        book_lut_cube_path=f"visual_bible/{BOOK_LUT_CUBE_FILENAME}",
        book_lut_cube_sha256=cube_sha,
        world_kit_sha256=None,
        approved=keep_world_approved,
    )
    world_kit.world_kit_sha256 = schemas.compute_world_kit_sha256(world_kit)

    # Attach world_kit strictly WITHOUT modifying the 4-plate `visual_bible_sha256`!
    bible.world_kit = world_kit
    bible.updated_at = datetime.now(UTC)
    assert bible.visual_bible_sha256 == original_bible_sha
    saved_bible_path = schemas.save_visual_bible(bible, bible_path)

    bm_saved_path = _sync_book_memory_world_bible(
        resolved_dir,
        book_id=bible.book_id,
        world_kit=world_kit,
        districts=resolved_districts,
        recurring_props=recurring_props,
        motif_grammar=motif_grammar,
    )

    return {
        "ok": True,
        "action": "init_world",
        "dry_run": False,
        "book_dir": str(resolved_dir),
        "book_id": bible.book_id,
        "world_archetype": world_kit.world_archetype,
        "scope_mode": world_kit.scope_mode,
        "thinking_level": norm_thinking,
        "auto_locate_districts": auto_locate_districts_flag,
        "visual_bible_path": str(saved_bible_path),
        "book_memory_path": str(bm_saved_path),
        "visual_bible_sha256": bible.visual_bible_sha256,
        "world_kit_sha256": world_kit.world_kit_sha256,
        "world_map_4k_path": world_kit.world_map_4k_path,
        "world_map_dimensions": list(map_dims),
        "silhouette_sheet_path": world_kit.silhouette_sheet_path,
        "silhouette_pose_dir": f"visual_bible/{SILHOUETTE_POSES_DIRNAME}",
        "silhouette_pose_count": len(pose_records),
        "book_lut_cube_path": world_kit.book_lut_cube_path,
        "book_lut_cube_sha256": world_kit.book_lut_cube_sha256,
        "districts": [d.model_dump(mode="json") for d in resolved_districts],
        "generated_artifacts": generated_artifacts,
        "approved": world_kit.approved,
        "estimated_cost_usd": est_cost,
        "actual_api_cost_usd": usage_ledger.total_cost_usd,
        "usage_summary": usage_ledger.summary(),
    }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="visual_bible.py",
        description=(
            "Bootstrap, approve, or regenerate a Book Visual Bible "
            "(4-plate Master Reference Pack + CP-1 style contact sheet + Milestone 2B Story World Kit)."
        ),
    )
    parser.add_argument(
        "--book-dir",
        type=Path,
        default=None,
        help="Path to the book directory (e.g. lectures/<book_id>).",
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        default=None,
        help="Optional chapter workspace path; infers --book-dir as workspace.parent.",
    )
    parser.add_argument(
        "--book-id",
        type=str,
        default=None,
        help="Optional book slug override (defaults to book_memory.json or directory name).",
    )
    parser.add_argument(
        "--init-book",
        action="store_true",
        help="Generate missing reference plates, visual_bible.json, and style_contact_sheet.png.",
    )
    parser.add_argument(
        "--init-world",
        action="store_true",
        help=(
            "Generate Milestone 2B Story World Kit (4K Discipline World Map, 6-pose lean RGBA "
            "silhouette kit + 768x768 slicer, and 33x33x33 book_unifier.cube LUT)."
        ),
    )
    parser.add_argument(
        "--world-spec",
        type=Path,
        default=None,
        help="Optional Story World JSON spec defining districts, recurring props, and motifs.",
    )
    parser.add_argument(
        "--archetype",
        choices=WORLD_ARCHETYPES,
        default="cyclic_lifecycle_campus",
        help="Story World spatial archetype (default: cyclic_lifecycle_campus).",
    )
    parser.add_argument(
        "--scope",
        choices=WORLD_SCOPE_MODES,
        default="full_book",
        help="Story World map scope: full_book or single_chapter (default: full_book).",
    )
    parser.add_argument(
        "--auto-locate-districts",
        action="store_true",
        help="Use gemini-helium structured audit to locate normalized (u, v) district centers on the 4K map.",
    )
    parser.add_argument(
        "--regenerate-world",
        choices=WORLD_REGENERATE_TARGETS,
        default=None,
        metavar="TARGET",
        help="Regenerate one Story World Kit artifact (map, silhouettes, or lut).",
    )
    parser.add_argument(
        "--approve",
        action="store_true",
        help="Mark visual_bible.json approved=True (CP-1 sign-off, $0; preserves visual_bible_sha256).",
    )
    parser.add_argument(
        "--regenerate",
        choices=PLATE_ORDER,
        default=None,
        metavar="PLATE_ID",
        help=f"Regenerate one plate ({', '.join(PLATE_ORDER)}), rebuild sheet & hash, reset approved=False.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="With --init-book / --init-world, regenerate artifacts even if already cached.",
    )
    parser.add_argument(
        "--thinking-level",
        choices=("minimal", "medium", "high"),
        default=DEFAULT_NB3_THINKING_LEVEL,
        help="NB3 reasoning depth for master style plates and World Kit (default: medium).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Zero API calls; emit planned actions, prompts, and estimated cost.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output on stdout.",
    )
    return parser


def _resolve_cli_book_dir(args: argparse.Namespace) -> Path:
    if args.book_dir is not None:
        return args.book_dir
    if args.workspace is not None:
        return args.workspace.resolve().parent
    raise VisualBibleConfigError("Provide --book-dir <lectures/<book_id>> (or --workspace <dir>).")


def _emit_result(report: Mapping[str, Any], *, as_json: bool, stream: Any = None) -> None:
    target = stream if stream is not None else sys.stdout
    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False), file=target)
        return
    if report.get("ok"):
        action = report.get("action", "done")
        dry_tag = " [dry-run]" if report.get("dry_run") else ""
        cost = report.get("estimated_cost_usd")
        cost_str = f" (est. ${cost:.4f})" if isinstance(cost, (int, float)) else ""
        print(
            f"OK: visual_bible {action}{dry_tag}: {report.get('book_dir')}{cost_str}",
            file=target,
        )
        if report.get("visual_bible_sha256"):
            print(f"  sha256:   {report['visual_bible_sha256']}", file=target)
        if report.get("world_kit_sha256"):
            print(f"  world_kit:{report['world_kit_sha256']}", file=target)
        if "approved" in report:
            print(f"  approved: {report['approved']}", file=target)
    else:
        print(f"ERROR: {report.get('error', 'unknown error')}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    want_world = bool(args.init_world or args.regenerate_world is not None)
    want_init_combo = bool(
        args.init_book
        and args.init_world
        and not args.approve
        and args.regenerate is None
        and args.regenerate_world is None
    )
    exclusive_groups = sum(
        1
        for flag in (
            args.init_book and not want_init_combo,
            want_world and not want_init_combo,
            want_init_combo,
            args.approve,
            args.regenerate is not None,
        )
        if flag
    )
    if args.init_world and args.regenerate_world is not None:
        err = {
            "ok": False,
            "error": "Flags --init-world and --regenerate-world are mutually exclusive.",
        }
        _emit_result(err, as_json=args.as_json, stream=sys.stdout if args.as_json else sys.stderr)
        return 2

    if exclusive_groups == 0:
        if args.dry_run:
            args.init_book = True
        else:
            err = {
                "ok": False,
                "error": (
                    "Specify one of --init-book, --init-world, --approve, --regenerate, "
                    "or --regenerate-world."
                ),
            }
            _emit_result(
                err, as_json=args.as_json, stream=sys.stdout if args.as_json else sys.stderr
            )
            return 2
    elif exclusive_groups > 1:
        err = {
            "ok": False,
            "error": (
                "Flags --init-book, --approve, --regenerate, and --regenerate-world are "
                "mutually exclusive (only --init-book + --init-world may be combined)."
            ),
        }
        _emit_result(err, as_json=args.as_json, stream=sys.stdout if args.as_json else sys.stderr)
        return 2

    try:
        book_dir = _resolve_cli_book_dir(args)
        if want_init_combo:
            book_report = init_book_visual_bible(
                book_dir,
                book_id=args.book_id,
                force=args.force,
                dry_run=args.dry_run,
                thinking_level=args.thinking_level,
            )
            world_report = init_world_kit(
                book_dir,
                book_id=args.book_id,
                world_spec_path=args.world_spec,
                archetype=args.archetype,
                scope_mode=args.scope,
                auto_locate_districts_flag=args.auto_locate_districts,
                force=args.force,
                dry_run=args.dry_run,
                thinking_level=args.thinking_level,
            )
            report: dict[str, Any] = {
                "ok": True,
                "action": "init_book_and_world",
                "dry_run": args.dry_run,
                "book_dir": str(Path(book_dir).resolve()),
                "book_id": world_report["book_id"],
                "estimated_cost_usd": round(
                    float(book_report.get("estimated_cost_usd", 0.0))
                    + float(world_report.get("estimated_cost_usd", 0.0)),
                    4,
                ),
                "book_report": book_report,
                "world_report": world_report,
            }
        elif args.init_book:
            report = init_book_visual_bible(
                book_dir,
                book_id=args.book_id,
                force=args.force,
                dry_run=args.dry_run,
                thinking_level=args.thinking_level,
            )
        elif want_world:
            report = init_world_kit(
                book_dir,
                book_id=args.book_id,
                world_spec_path=args.world_spec,
                archetype=args.archetype,
                scope_mode=args.scope,
                auto_locate_districts_flag=args.auto_locate_districts,
                regenerate_target=args.regenerate_world,
                force=args.force,
                dry_run=args.dry_run,
                thinking_level=args.thinking_level,
            )
        elif args.regenerate is not None:
            report = regenerate_plate(
                book_dir,
                args.regenerate,
                book_id=args.book_id,
                dry_run=args.dry_run,
                thinking_level=args.thinking_level,
            )
        else:
            report = approve_visual_bible(book_dir)
    except VisualBibleConfigError as exc:
        err = {"ok": False, "error": str(exc)}
        _emit_result(err, as_json=args.as_json, stream=sys.stdout if args.as_json else sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        err = {"ok": False, "error": str(exc)}
        _emit_result(err, as_json=args.as_json, stream=sys.stdout if args.as_json else sys.stderr)
        return 1

    _emit_result(report, as_json=args.as_json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
