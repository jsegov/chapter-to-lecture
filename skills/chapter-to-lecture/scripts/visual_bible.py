"""Book Visual Bible bootstrapper (`lectures/<book_id>/visual_bible.json`).

Generates and maintains the per-book V6 3-Theme 4-plate Master Reference Pack for
``editorial_standard`` visual cohesion across ``warm_chalkboard`` (primary default),
``engineering_vellum``, and ``editorial_broadsheet``:
  1. ``ref_world_campus.png``     — 2K 16:9 opaque ``gemini-nano-banana-3`` campus world anchor
  2. ``ref_metaphor_object.png``  — 2K 1:1 RGBA ``gemini-nano-banana-3`` object anchor (refs: [1])
  3. ``ref_human_cast.png``       — 2K 4:3 RGBA ``gemini-nano-banana-3`` diverse human cast anchor (refs: [1, 2])
  4. ``ref_backdrop_texture.png`` — 1920x1080 deterministic theme substrate canvas ($0)
  +  ``style_contact_sheet.png``  — 1920x1080 2x2 labeled CP-1 approval sheet ($0)
  +  ``theme_picker_sheet.png``   — CP-0.5 3-theme side-by-side comparison sheet ($0)

CLI usage:
    python visual_bible.py --book-dir <lectures/<book_id>> --recommend-theme --preview-sheet [--json]
    python visual_bible.py --book-dir <lectures/<book_id>> --init-book [--theme warm_chalkboard] [--force] [--dry-run] [--json]
    python visual_bible.py --book-dir <lectures/<book_id>> --init-world [--theme warm_chalkboard] [--dry-run] [--json]
    python visual_bible.py --book-dir <lectures/<book_id>> --approve [--json]
    python visual_bible.py --book-dir <lectures/<book_id>> --regenerate <plate_id> [--dry-run] [--json]
"""

from __future__ import annotations

import argparse
import base64
import bisect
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
from collections import deque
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

import ctl_tokens
import gemini_qa
import schemas

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants, Model Config & Canonical V6 3-Theme Plate Specs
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

THEME_PICKER_SHEET_FILENAME = "theme_picker_sheet.png"
THEME_RECOMMENDATION_FILENAME = "theme_recommendation.json"
DEFAULT_PICKER_EQUATION = r"\kappa = \frac{P_o - P_e}{1 - P_e}"

PLATE_ORDER: tuple[schemas.VisualBiblePlateId, ...] = schemas.PLATE_ORDER

# Milestone 2B Story World Kit filenames, dimensions & locked art-direction specs
WORLD_MAP_4K_FILENAME = "world_map_4k.png"
WORLD_MAP_4K_COMPAT_ALIAS = "ref_world_map_4k.png"
WORLD_MAP_PREVIEW_FILENAME = "world_map_preview_1080p.png"
SILHOUETTE_SHEET_FILENAME = "cast_poses_rgba.png"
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

STRICT_ZERO_TEXT_AND_ANTI_SCIFI_LOCK = (
    "HARD ANTI-SCIFI BAN: NO glowing neon, NO electric cyan, NO purple or magenta cyber glow, "
    "NO dark blue-black sci-fi void, NO futuristic holograms, NO glowing wireframe scans, "
    "NO sci-fi HUD rings, NO armored cyborgs, NO faceless dark robotic mannequins, "
    "NO shiny plastic 3D renders, NO outer rectangular border frame or box around the image. "
    "STRICT ZERO-TEXT RULE: ABSOLUTELY ZERO text, ZERO letters, ZERO numbers, ZERO words, "
    "ZERO captions, ZERO labels, ZERO speech bubbles, ZERO checkmarks, ZERO X symbols, "
    "ZERO logos, ZERO watermarks anywhere in the image."
)


def _resolve_theme_manifest(
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    *,
    book_dir: str | Path | None = None,
) -> schemas.ThemeManifest:
    """Resolve a V6 ``ThemeManifest`` from an object, dict, theme ID, or book directory.

    Fails fast with ``ctl_tokens.ObsidianThemeRemovedError`` if a removed legacy preset is passed.
    """
    if isinstance(theme, schemas.ThemeManifest):
        return theme
    if isinstance(theme, Mapping):
        ctl_tokens.check_not_removed_obsidian_theme(
            theme.get("theme_id"),
            source="visual_bible.theme",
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
            source="visual_bible.theme",
            book_dir=book_dir,
        )
        return schemas.load_theme_manifest(theme.strip())
    if book_dir is not None:
        return schemas.resolve_theme_manifest(book_dir)
    return schemas.load_theme_manifest(schemas.DEFAULT_THEME_ID)


def _assert_no_banned_hexes(text: str, *, context: str) -> None:
    """Fail fast if any removed legacy palette hex leaks into a generated prompt."""
    upper = text.upper()
    for banned in ctl_tokens.BANNED_OBSIDIAN_HEXES:
        if banned in upper:
            raise ValueError(f"Forbidden legacy hex {banned} detected in {context}.")


@dataclass(frozen=True)
class SilhouettePoseSpec:
    index: int
    pose: schemas.SilhouettePoseName
    filename: str
    rim_hex: str
    gesture: str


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


@dataclass(frozen=True)
class ThemeBiblePreset:
    """Typed V6 Book Visual Bible art-direction bundle loaded from a ``ThemeManifest``."""

    theme_id: schemas.ThemeId
    display_name: str
    polarity: schemas.ThemePolarity
    compositing_mode: schemas.CompositingMode
    plate_prompts: Mapping[schemas.VisualBiblePlateId, str]
    cast_sheet_prompt: str
    world_map_style_clause: str


def build_cast_pose_specs(
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> dict[schemas.SilhouettePoseName, SilhouettePoseSpec]:
    """Build the 6 diverse expressive human cast pose specs bound to the active theme accents."""
    resolved = _resolve_theme_manifest(theme)
    acc = resolved.accents
    return {
        "curious": SilhouettePoseSpec(
            index=1,
            pose="curious",
            filename="pose_1_curious.png",
            rim_hex=acc.primary,
            gesture="Woman engineer tilting head curiously, holding a pen thoughtfully near her chin",
        ),
        "skeptical": SilhouettePoseSpec(
            index=2,
            pose="skeptical",
            filename="pose_2_skeptical.png",
            rim_hex=acc.negative,
            gesture="Man engineer with glasses, arms calmly folded with skeptical brow",
        ),
        "conflicted": SilhouettePoseSpec(
            index=3,
            pose="conflicted",
            filename="pose_3_conflicted.png",
            rim_hex=acc.warning_fill,
            gesture="South Asian woman engineer shrugging with open palms balancing two blank slips",
        ),
        "focused": SilhouettePoseSpec(
            index=4,
            pose="focused",
            filename="pose_4_focused.png",
            rim_hex=acc.positive,
            gesture="Black man engineer leaning forward intently sketching notes on a clipboard",
        ),
        "eureka": SilhouettePoseSpec(
            index=5,
            pose="eureka",
            filename="pose_5_eureka.png",
            rim_hex=acc.tertiary,
            gesture="East Asian woman engineer smiling brightly, pointing up beside a small hand-drawn lightbulb doodle",
        ),
        "aligned": SilhouettePoseSpec(
            index=6,
            pose="aligned",
            filename="pose_6_aligned.png",
            rim_hex=acc.secondary,
            gesture="Bearded senior engineer in calm upright collaborative posture holding a closed notebook",
        ),
    }


def build_cast_sheet_prompt(
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> str:
    """Return the theme-native 6-pose diverse editorial human cast sheet prompt."""
    resolved = _resolve_theme_manifest(theme)
    prompt = f"{resolved.prompt_dna.cast_sheet_prompt} {STRICT_ZERO_TEXT_AND_ANTI_SCIFI_LOCK}"
    _assert_no_banned_hexes(prompt, context=f"cast_sheet_prompt[{resolved.theme_id}]")
    return prompt


def build_default_motif_grammar(
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> dict[str, dict[str, str]]:
    """Build diegetic motif grammar directly from the active ``ThemeManifest``."""
    resolved = _resolve_theme_manifest(theme)
    return {
        key: entry.model_dump(mode="json")
        for key, entry in resolved.prompt_dna.diegetic_motif_grammar.items()
    }


def build_default_districts(
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    *,
    scope_mode: schemas.WorldScopeMode = "full_book",
) -> tuple[dict[str, Any], ...]:
    """Build domain-named default Story World districts with active theme accents."""
    resolved = _resolve_theme_manifest(theme)
    acc = resolved.accents
    if scope_mode == "single_chapter":
        return (
            {
                "district_id": "governance_gate",
                "label": "Governance Gate",
                "stage_tag": "TERRITORY 1 · GOVERNANCE GATE",
                "center_norm": (0.22, 0.36),
                "zoom_scale": 2.42,
                "accent_hex": acc.primary,
                "status": "completed",
            },
            {
                "district_id": "skew_trap",
                "label": "Skew Trap",
                "stage_tag": "TERRITORY 2 · SKEW TRAP",
                "center_norm": (0.48, 0.34),
                "zoom_scale": 2.42,
                "accent_hex": acc.negative,
                "status": "active",
            },
            {
                "district_id": "kappa_prism",
                "label": "Kappa Prism",
                "stage_tag": "TERRITORY 3 · KAPPA PRISM",
                "center_norm": (0.74, 0.44),
                "zoom_scale": 2.42,
                "accent_hex": acc.warning_ink,
                "status": "upcoming",
            },
            {
                "district_id": "rubric_forge",
                "label": "Rubric Forge",
                "stage_tag": "TERRITORY 4 · RUBRIC FORGE",
                "center_norm": (0.50, 0.70),
                "zoom_scale": 2.42,
                "accent_hex": acc.positive,
                "status": "upcoming",
            },
        )
    return (
        {
            "district_id": "intake_observatory",
            "label": "Intake Observatory",
            "stage_tag": "STAGE 1 · INTAKE OBSERVATORY",
            "center_norm": (0.20, 0.34),
            "zoom_scale": 2.42,
            "accent_hex": acc.primary,
            "status": "completed",
        },
        {
            "district_id": "alignment_plaza",
            "label": "Alignment Plaza",
            "stage_tag": "STAGE 2 · ALIGNMENT PLAZA",
            "center_norm": (0.48, 0.44),
            "zoom_scale": 2.42,
            "accent_hex": acc.warning_ink,
            "status": "active",
        },
        {
            "district_id": "measure_foundry",
            "label": "Measure Foundry",
            "stage_tag": "STAGE 3 · MEASURE FOUNDRY",
            "center_norm": (0.76, 0.38),
            "zoom_scale": 2.42,
            "accent_hex": acc.secondary,
            "status": "upcoming",
        },
        {
            "district_id": "iteration_commons",
            "label": "Iteration Commons",
            "stage_tag": "STAGE 4 · ITERATION COMMONS",
            "center_norm": (0.64, 0.72),
            "zoom_scale": 2.42,
            "accent_hex": acc.positive,
            "status": "upcoming",
        },
        {
            "district_id": "deployment_spire",
            "label": "Deployment Spire",
            "stage_tag": "STAGE 5 · DEPLOYMENT SPIRE",
            "center_norm": (0.28, 0.72),
            "zoom_scale": 2.42,
            "accent_hex": acc.tertiary,
            "status": "upcoming",
        },
    )


def build_master_plate_specs(
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> dict[schemas.VisualBiblePlateId, MasterPlateSpec]:
    """Build canonical 4-plate specs parameterized by the active theme's compositing mode.

    On ``warm_chalkboard`` (``compositing_mode="chalk_key"``), NB3 generates ``ref_metaphor_object``
    and ``ref_human_cast`` on opaque matte slate (``#19231F``) for crisp dry-chalk powder grain,
    then ``extract_chalk_rgba()`` keys the exterior into zero-halo RGBA.
    On ``light_paper`` themes, ``ref_world_campus`` is normalized for ``0.00 ΔE`` multiply while
    ``ref_metaphor_object`` and ``ref_human_cast`` request native transparent RGBA with
    light-paper exterior border-key fallback.
    """
    resolved = _resolve_theme_manifest(theme)
    is_chalk_key = resolved.compositing_mode == "chalk_key"
    cutout_bg = "opaque" if is_chalk_key else "transparent"
    world_label = (
        "1. World Campus (16:9 · 2K · Chalk)"
        if is_chalk_key
        else f"1. World Campus (16:9 · 2K · {resolved.display_name})"
    )
    backdrop_label = f"4. {resolved.display_name} Backdrop (1920x1080 · $0)"
    return {
        "ref_world_campus": MasterPlateSpec(
            plate_id="ref_world_campus",
            filename="ref_world_campus.png",
            role=f"Master {resolved.display_name} architectural campus & substrate world anchor",
            title=world_label,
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
            role=f"Isolated {resolved.display_name} physical metaphor object RGBA anchor",
            title="2. Metaphor Object (1:1 · 2K · RGBA)",
            deterministic=False,
            transparent_rgba=True,
            aspect_ratio="1:1",
            image_size="2K",
            background=cutout_bg,
            reference_plate_ids=("ref_world_campus",),
        ),
        "ref_human_cast": MasterPlateSpec(
            plate_id="ref_human_cast",
            filename="ref_human_cast.png",
            role=f"Diverse expressive {resolved.display_name} editorial human cast RGBA anchor",
            title="3. Human Cast (4:3 · 2K · RGBA)",
            deterministic=False,
            transparent_rgba=True,
            aspect_ratio="4:3",
            image_size="2K",
            background=cutout_bg,
            reference_plate_ids=("ref_world_campus", "ref_metaphor_object"),
        ),
        "ref_backdrop_texture": MasterPlateSpec(
            plate_id="ref_backdrop_texture",
            filename="ref_backdrop_texture.png",
            role=f"Deterministic {resolved.display_name} substrate canvas ($0)",
            title=backdrop_label,
            deterministic=True,
            transparent_rgba=False,
            aspect_ratio="16:9",
            image_size="1920x1080",
            background="opaque",
            reference_plate_ids=(),
        ),
    }


def _build_style_presets() -> dict[schemas.ThemeId, ThemeBiblePreset]:
    presets: dict[schemas.ThemeId, ThemeBiblePreset] = {}
    for tid in schemas.VALID_THEME_IDS:
        manifest = schemas.load_theme_manifest(tid)
        plate_prompts: dict[schemas.VisualBiblePlateId, str] = {}
        for pid in PLATE_ORDER:
            raw_p = manifest.prompt_dna.plate_prompts[pid]
            if pid == "ref_backdrop_texture":
                plate_prompts[pid] = raw_p
            else:
                full_p = f"{raw_p} {STRICT_ZERO_TEXT_AND_ANTI_SCIFI_LOCK}"
                _assert_no_banned_hexes(full_p, context=f"plate_prompts[{tid}][{pid}]")
                plate_prompts[pid] = full_p
        presets[tid] = ThemeBiblePreset(
            theme_id=tid,
            display_name=manifest.display_name,
            polarity=manifest.polarity,
            compositing_mode=manifest.compositing_mode,
            plate_prompts=plate_prompts,
            cast_sheet_prompt=build_cast_sheet_prompt(manifest),
            world_map_style_clause=manifest.prompt_dna.world_map_style_clause,
        )
    return presets


def _contact_sheet_accent_swatches(
    theme: schemas.ThemeManifest,
) -> tuple[tuple[str, str, str], ...]:
    """Return 6 semantic accent swatch tuples ``(label, palette_key, default_hex)`` for a theme."""
    acc = theme.accents
    return (
        ("primary", "primary", acc.primary),
        ("positive", "positive", acc.positive),
        ("warning", "warning_ink", acc.warning_ink),
        ("negative", "negative", acc.negative),
        ("secondary", "secondary", acc.secondary),
        ("tertiary", "tertiary", acc.tertiary),
    )


STYLE_PRESETS: dict[schemas.ThemeId, ThemeBiblePreset] = _build_style_presets()
CAST_SHEET_PROMPTS: dict[schemas.ThemeId, str] = {
    tid: preset.cast_sheet_prompt for tid, preset in STYLE_PRESETS.items()
}
SILHOUETTE_POSE_SPECS: dict[schemas.SilhouettePoseName, SilhouettePoseSpec] = (
    build_cast_pose_specs()
)
DEFAULT_DIEGETIC_MOTIF_GRAMMAR: dict[str, dict[str, str]] = build_default_motif_grammar()
DEFAULT_FULL_BOOK_DISTRICTS: tuple[dict[str, Any], ...] = build_default_districts(
    scope_mode="full_book"
)
DEFAULT_SINGLE_CHAPTER_DISTRICTS: tuple[dict[str, Any], ...] = build_default_districts(
    scope_mode="single_chapter"
)
MASTER_PLATE_SPECS: dict[schemas.VisualBiblePlateId, MasterPlateSpec] = build_master_plate_specs()
MASTER_PLATE_PROMPTS: dict[str, str] = dict(STYLE_PRESETS[schemas.DEFAULT_THEME_ID].plate_prompts)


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
    """Encode ``img`` as lossless PNG in memory and persist atomically to ``out_path``."""
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=6)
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
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
) -> dict[str, Any]:
    """Construct verified ``interactions.create`` kwargs for a single NB3 reference plate."""
    ctl_tokens.check_not_removed_plate_id(plate_id)
    resolved_theme = _resolve_theme_manifest(theme)
    specs = build_master_plate_specs(resolved_theme)
    spec = specs[plate_id]
    if spec.deterministic:
        raise ValueError(f"Plate {plate_id!r} is deterministic and does not use NB3.")

    norm_thinking = _normalize_thinking_level(thinking_level)
    prompt = STYLE_PRESETS[resolved_theme.theme_id].plate_prompts[plate_id]
    _assert_no_banned_hexes(prompt, context=f"build_plate_interaction_kwargs({plate_id})")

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
# Deterministic 3-Theme Substrate Backdrop Plate ($0, Pure NumPy + Pillow)
# ---------------------------------------------------------------------------


def build_deterministic_backdrop_plate(
    out_path: Path,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    width: int = BACKDROP_WIDTH,
    height: int = BACKDROP_HEIGHT,
    seed: int = BACKDROP_SEED,
) -> Path:
    """Synthesize a deterministic 1920x1080 theme substrate plate at ``$0`` (zero scipy).

    Supports all 3 locked V6 themes:
      - ``warm_chalkboard`` (``chalkboard_slate``): matte heritage green-slate ``#19231F`` with
        warm overhead lift toward ``#202D28``, calm outer corners ``#121A17``, warm-neutral
        sum-of-sines dry chalk patina (``+-3.2 LSB``), and static ``+-1 LSB`` dither.
      - ``engineering_vellum`` (``vellum_grid``): warm drafting vellum ``#F3EFE6`` with upper-left
        lamp warmth ``#F8F5EE``, whisper-faint ``5mm`` drafting grid (``<= 4.8%`` luma delta,
        masked above ``y < 920px``), and static ``+-1.6 LSB`` paper-tooth dither.
      - ``editorial_broadsheet`` (``archival_paper``): archival cotton paper ``#F6F3EC`` with
        upper-left highlight ``#FAF8F3``, deckle edge warmth ``#EAE4D7``, and dual-frequency
        3-tap box-smoothed organic cotton fiber grain (``+-2.0 LSB``).
    """
    resolved = _resolve_theme_manifest(theme)
    sx = width / 1920.0
    sy = height / 1080.0
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)

    base_rgb = np.array(_hex_to_rgb(resolved.surfaces.canvas_bg), dtype=np.float32)
    center_rgb = np.array(_hex_to_rgb(resolved.surfaces.canvas_center), dtype=np.float32)
    edge_rgb = np.array(_hex_to_rgb(resolved.surfaces.canvas_edge), dtype=np.float32)
    ink_rgb = np.array(_hex_to_rgb(resolved.surfaces.text_primary), dtype=np.float32)

    rng = np.random.default_rng(seed)

    if resolved.sub_engines.canvas_texture == "vellum_grid":
        # Upper-left drafting lamp warmth (#F8F5EE) fading over #F3EFE6 to #E6DFD0 edge calm
        cx, cy = 0.22 * width, 0.18 * height
        d_lamp = np.sqrt(
            ((xs - cx) / max(1.0, 0.78 * width)) ** 2 + ((ys - cy) / max(1.0, 0.72 * height)) ** 2
        )
        w_lamp = np.clip(1.0 - d_lamp, 0.0, 1.0) ** 1.6
        d_outer = np.sqrt(
            ((xs - 0.5 * width) / max(1.0, 0.62 * width)) ** 2
            + ((ys - 0.5 * height) / max(1.0, 0.62 * height)) ** 2
        )
        w_edge = np.clip((d_outer - 0.62) / 0.58, 0.0, 1.0) ** 1.4
        rgb = (
            base_rgb
            + w_lamp[..., None] * (center_rgb - base_rgb)
            + w_edge[..., None] * (edge_rgb - base_rgb)
        )

        # Whisper-faint 5mm architectural drafting grid (24px minor @ 3.2%, 120px major @ 4.8%)
        minor_step = max(4.0, 24.0 * sx)
        major_step = max(20.0, 120.0 * sx)
        d_min_x = np.minimum(np.mod(xs, minor_step), minor_step - np.mod(xs, minor_step))
        d_min_y = np.minimum(np.mod(ys, minor_step), minor_step - np.mod(ys, minor_step))
        minor_line = (np.minimum(d_min_x, d_min_y) < max(0.65, 0.75 * sx)).astype(np.float32)

        d_maj_x = np.minimum(np.mod(xs, major_step), major_step - np.mod(xs, major_step))
        d_maj_y = np.minimum(np.mod(ys, major_step), major_step - np.mod(ys, major_step))
        major_line = (np.minimum(d_maj_x, d_maj_y) < max(0.85, 1.0 * sx)).astype(np.float32)

        cap_fade = np.clip((920.0 * sy - ys) / max(1.0, 80.0 * sy), 0.0, 1.0)
        grid_alpha = np.maximum(minor_line * 0.032, major_line * 0.048) * cap_fade
        rgb = rgb * (1.0 - grid_alpha[..., None]) + ink_rgb * grid_alpha[..., None]

        # Static cotton-vellum paper-tooth dither (+-1.6 LSB)
        dither = (
            rng.random((height, width, 3), dtype=np.float32)
            + rng.random((height, width, 3), dtype=np.float32)
            - 1.0
        ) * 1.6
        final_u8 = np.clip(np.rint(rgb + dither), 0.0, 255.0).astype(np.uint8)

    elif resolved.sub_engines.canvas_texture == "archival_paper":
        # Upper-left studio highlight (#FAF8F3) + gentle deckle corner warmth (#EAE4D7)
        cx, cy = 0.18 * width, 0.15 * height
        d_lamp = np.sqrt(
            ((xs - cx) / max(1.0, 0.74 * width)) ** 2 + ((ys - cy) / max(1.0, 0.68 * height)) ** 2
        )
        w_lamp = np.clip(1.0 - d_lamp, 0.0, 1.0) ** 1.5
        d_outer = np.sqrt(
            ((xs - 0.5 * width) / max(1.0, 0.60 * width)) ** 2
            + ((ys - 0.5 * height) / max(1.0, 0.60 * height)) ** 2
        )
        w_edge = np.clip((d_outer - 0.60) / 0.62, 0.0, 1.0) ** 1.5
        rgb = (
            base_rgb
            + w_lamp[..., None] * (center_rgb - base_rgb)
            + w_edge[..., None] * (edge_rgb - base_rgb)
        )

        # Dual-frequency pure-NumPy 3-tap box-smoothed organic cotton fiber grain (+-2.0 LSB)
        raw_n = (rng.random((height, width), dtype=np.float32) - 0.5) * 4.0
        h_smooth = raw_n.copy()
        if width >= 3:
            h_smooth[:, 1:-1] = (raw_n[:, :-2] + raw_n[:, 1:-1] + raw_n[:, 2:]) / 3.0
        v_smooth = h_smooth.copy()
        if height >= 3:
            v_smooth[1:-1, :] = (h_smooth[:-2, :] + h_smooth[1:-1, :] + h_smooth[2:, :]) / 3.0
        fine_n = (rng.random((height, width), dtype=np.float32) - 0.5) * 1.4
        grain = (0.65 * v_smooth + 0.35 * fine_n)[..., None] * np.array(
            [1.0, 0.98, 0.94], dtype=np.float32
        )
        final_u8 = np.clip(np.rint(rgb + grain), 0.0, 255.0).astype(np.uint8)

    else:
        # warm_chalkboard (chalkboard_slate): matte heritage green-slate #19231F
        cx, cy = 0.44 * width, 0.36 * height
        d_center = np.sqrt(
            ((xs - cx) / max(1.0, 0.64 * width)) ** 2 + ((ys - cy) / max(1.0, 0.58 * height)) ** 2
        )
        w_center = np.clip(1.0 - d_center, 0.0, 1.0) ** 1.65
        d_outer = np.sqrt(
            ((xs - 0.5 * width) / max(1.0, 0.56 * width)) ** 2
            + ((ys - 0.5 * height) / max(1.0, 0.56 * height)) ** 2
        )
        w_edge = np.clip((d_outer - 0.62) / 0.58, 0.0, 1.0) ** 1.45

        rgb = (
            base_rgb
            + w_center[..., None] * (center_rgb - base_rgb)
            + w_edge[..., None] * (edge_rgb - base_rgb)
        )

        # Low-frequency warm-neutral chalk-dust patina (+-3.2 LSB across 3 incommensurate waves)
        nx = xs / max(1.0, float(width))
        ny = ys / max(1.0, float(height))
        patina = (
            np.sin(2.0 * math.pi * (1.73 * nx + 1.19 * ny + 0.11)) * 0.45
            + np.sin(2.0 * math.pi * (3.11 * nx - 2.37 * ny + 0.43)) * 0.35
            + np.cos(2.0 * math.pi * (5.29 * nx + 4.17 * ny + 0.27)) * 0.20
        )
        cap_atten = 0.35 + 0.65 * np.clip((920.0 * sy - ys) / max(1.0, 110.0 * sy), 0.0, 1.0)
        warm_neutral = np.array([1.0, 0.98, 0.93], dtype=np.float32)
        rgb += (patina * 3.2 * cap_atten)[..., None] * warm_neutral

        # Static spatial +-1.0 LSB triangular-PDF dither
        dither = (
            rng.random((height, width, 3), dtype=np.float32)
            + rng.random((height, width, 3), dtype=np.float32)
            - 1.0
        )
        final_u8 = np.clip(np.rint(rgb + dither), 0.0, 255.0).astype(np.uint8)

    img = Image.fromarray(final_u8, mode="RGB")
    return _save_image_atomic(img, out_path)


# ---------------------------------------------------------------------------
# Pure-NumPy + Pillow Dual-Polarity Extractors (Zero scipy, deque BFS)
# ---------------------------------------------------------------------------


def _bfs_exterior_mask(bg_cand: np.ndarray) -> np.ndarray:
    """Exact 4-connected border-connected BFS flood fill using ``collections.deque`` (zero scipy).

    Extracts contiguous horizontal ``True`` runs per row in NumPy, then runs a ``collections.deque``
    BFS over the run-adjacency graph seeded from all four borders. Mathematically identical to
    pixel-level 4-connected BFS while finishing in ~5-15ms on 2K plates.
    """
    mask_in = np.asarray(bg_cand, dtype=bool)
    h, w = mask_in.shape
    if h == 0 or w == 0 or not bool(mask_in.any()):
        return np.zeros((h, w), dtype=bool)

    padded = np.zeros((h, w + 2), dtype=np.int8)
    padded[:, 1 : w + 1] = mask_in
    diff = np.diff(padded, axis=1)
    starts_r, starts_c = np.nonzero(diff == 1)
    _ends_r, ends_c = np.nonzero(diff == -1)

    row_starts: list[list[int]] = [[] for _ in range(h)]
    row_ends: list[list[int]] = [[] for _ in range(h)]
    for r, x0, x1 in zip(starts_r.tolist(), starts_c.tolist(), ends_c.tolist(), strict=True):
        row_starts[r].append(x0)
        row_ends[r].append(x1)

    visited: list[list[bool]] = [[False] * len(row_starts[r]) for r in range(h)]
    queue: deque[tuple[int, int]] = deque()

    for r in range(h):
        starts = row_starts[r]
        ends = row_ends[r]
        if not starts:
            continue
        if r == 0 or r == h - 1:
            for idx in range(len(starts)):
                visited[r][idx] = True
                queue.append((r, idx))
        else:
            if starts[0] == 0:
                visited[r][0] = True
                queue.append((r, 0))
            last_idx = len(starts) - 1
            if ends[last_idx] == w and not visited[r][last_idx]:
                visited[r][last_idx] = True
                queue.append((r, last_idx))

    while queue:
        r, idx = queue.popleft()
        a0 = row_starts[r][idx]
        a1 = row_ends[r][idx]
        for nr in (r - 1, r + 1):
            if nr < 0 or nr >= h:
                continue
            n_starts = row_starts[nr]
            if not n_starts:
                continue
            n_ends = row_ends[nr]
            n_vis = visited[nr]
            pos = bisect.bisect_right(n_ends, a0)
            n_len = len(n_starts)
            while pos < n_len and n_starts[pos] < a1:
                if not n_vis[pos]:
                    n_vis[pos] = True
                    queue.append((nr, pos))
                pos += 1

    exterior = np.zeros((h, w), dtype=bool)
    for r in range(h):
        n_vis = visited[r]
        if not n_vis:
            continue
        starts = row_starts[r]
        ends = row_ends[r]
        for idx, is_vis in enumerate(n_vis):
            if is_vis:
                exterior[r, starts[idx] : ends[idx]] = True
    return exterior


_flood_fill_border_mask = _bfs_exterior_mask


def extract_chalk_rgba(
    src_img: Image.Image | np.ndarray,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    d_lo: float | None = None,
    d_hi: float | None = None,
    preserve_dark_interiors: bool | None = None,
    edge_feather_r_start: float = 0.90,
    edge_feather_p: float = 6.0,
) -> Image.Image:
    """Extract powdery chalk artwork from matte slate (``#19231F``) into zero-halo RGBA.

    Pure NumPy + Pillow + ``collections.deque`` exterior-aware BFS (zero ``scipy``):
      1. Measures perimeter median slate RGB ``bg_med`` and smoothsteps distance across
         ``[d_lo, d_hi]`` (default ``[10.0, 28.0]``).
      2. Runs exact 4-connected ``collections.deque`` BFS from all four borders to classify
         ``exterior`` background pixels, preserving dark enclosed interiors (hair, pupils,
         glasses, dark clothing where ``luma < bg_luma - 7.0``) inside ``~exterior``.
      3. Applies a ``p=6`` superellipse outer edge feather guaranteeing ``max_outer_4px_alpha == 0``
         and ``seam_delta == 0.000`` on ``#19231F``.
      4. Shifts semi-transparent powdery transitions cleanly toward ``target_bg``.
    """
    resolved = _resolve_theme_manifest(theme)
    eff_d_lo = float(d_lo if d_lo is not None else resolved.baker.chalk_key_d_lo)
    eff_d_hi = float(d_hi if d_hi is not None else resolved.baker.chalk_key_d_hi)
    eff_preserve_dark = bool(
        resolved.baker.preserve_dark_interiors
        if preserve_dark_interiors is None
        else preserve_dark_interiors
    )
    target_bg = np.array(_hex_to_rgb(resolved.surfaces.canvas_bg), dtype=np.float32)

    if isinstance(src_img, Image.Image):
        rgba_in = np.asarray(src_img.convert("RGBA"), dtype=np.float32)
    else:
        raw = np.asarray(src_img)
        if raw.ndim != 3 or raw.shape[-1] not in (3, 4):
            raise ValueError(f"Expected (H, W, 3|4) image array, got shape {raw.shape!r}")
        if raw.shape[-1] == 3:
            alpha_ch = np.full(raw.shape[:2] + (1,), 255.0, dtype=np.float32)
            rgba_in = np.concatenate([raw.astype(np.float32), alpha_ch], axis=-1)
        else:
            rgba_in = raw.astype(np.float32)

    h, w = rgba_in.shape[:2]
    arr = rgba_in[..., :3]
    src_alpha = np.clip(rgba_in[..., 3] / 255.0, 0.0, 1.0)

    pad = max(1, min(16, max(8, min(h, w) // 16), max(1, min(h, w) // 4)))
    border_pixels = np.concatenate(
        [
            arr[:pad, :, :].reshape(-1, 3),
            arr[h - pad :, :, :].reshape(-1, 3),
            arr[:, :pad, :].reshape(-1, 3),
            arr[:, w - pad :, :].reshape(-1, 3),
        ],
        axis=0,
    )
    bg_med = np.median(border_pixels, axis=0).astype(np.float32)
    bg_luma = float(0.2126 * bg_med[0] + 0.7152 * bg_med[1] + 0.0722 * bg_med[2])

    dist = np.linalg.norm(arr - bg_med[None, None, :], axis=2)
    t = np.clip((dist - eff_d_lo) / max(eff_d_hi - eff_d_lo, 1e-6), 0.0, 1.0)
    alpha = t * t * (3.0 - 2.0 * t)

    # Exterior-aware BFS flood fill preserving dark hair, pupils, and dark clothing interiors
    exterior = _bfs_exterior_mask(dist <= (eff_d_lo + 4.0))
    if eff_preserve_dark:
        luma = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]).astype(
            np.float32
        )
        dark_excess = np.clip((bg_luma - 7.0 - luma) / 10.0, 0.0, 1.0)
        alpha = np.where(~exterior, np.maximum(alpha, dark_excess), alpha)

    alpha = alpha * src_alpha

    # Superellipse outer edge feather (p=6, r_start=0.90) -> max_outer_4px_alpha == 0 & seam_delta == 0
    if h >= 16 and w >= 16:
        ny = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
        nx = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
        r = (np.abs(nx) ** float(edge_feather_p) + np.abs(ny) ** float(edge_feather_p)) ** (
            1.0 / float(edge_feather_p)
        )
        r_end = min(0.992, 1.0 - (8.5 / float(max(min(h, w), 32))))
        r_start = min(float(edge_feather_r_start), max(0.5, r_end - 0.05))
        te = np.clip((r_end - r) / max(r_end - r_start, 1e-6), 0.0, 1.0)
        edge_a = te * te * (3.0 - 2.0 * te)
        alpha = alpha * edge_a
        if h > 16 and w > 16:
            alpha[:4, :] = 0.0
            alpha[-4:, :] = 0.0
            alpha[:, :4] = 0.0
            alpha[:, -4:] = 0.0

    # Powdery transition color alignment toward target matte slate (#19231F)
    out_rgb = np.clip(
        arr + (target_bg[None, None, :] - bg_med[None, None, :]) * (1.0 - alpha[..., None]),
        0.0,
        255.0,
    )
    alpha_u8 = np.clip(np.rint(alpha * 255.0), 0.0, 255.0).astype(np.uint8)
    alpha_u8[alpha_u8 < 8] = 0
    out_rgb_u8 = np.clip(np.rint(out_rgb), 0.0, 255.0).astype(np.uint8)
    out_rgb_u8[alpha_u8 == 0] = 0
    return Image.fromarray(np.dstack([out_rgb_u8, alpha_u8]), mode="RGBA")


def normalize_light_paper_multiply(
    src_img: Image.Image | np.ndarray,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    shoulder_luma: float | None = None,
    shoulder_chroma: float | None = None,
    feather_px: int | None = None,
) -> Image.Image:
    """Normalize a light-paper plate for mathematically exact ``0.00 ΔE`` ``multiply`` compositing.

    Pure NumPy + Pillow (zero ``scipy``):
      1. Measures perimeter median ``border_med`` and applies bounded per-channel white-point
         normalization (``border_med > 205 -> 255``, clamped to ``[1.0, 1.15]``).
      2. Applies a soft near-white paper shoulder (``luma > 0.92 & chroma < 0.08``) eliminating
         corner-vignette smudges while preserving delicate washes and ink hatching.
      3. Applies a ``44px`` feathered outer border fade to exact ``#FFFFFF`` (``(255, 255, 255)``)
         so ``1.0 * dst_rgb == dst_rgb`` seamlessly on ``engineering_vellum`` and
         ``editorial_broadsheet``.
    """
    resolved = _resolve_theme_manifest(theme if theme is not None else "engineering_vellum")
    eff_shoulder_luma = float(
        shoulder_luma if shoulder_luma is not None else resolved.baker.paper_shoulder_luma
    )
    eff_shoulder_chroma = float(
        shoulder_chroma if shoulder_chroma is not None else resolved.baker.paper_shoulder_chroma
    )
    eff_feather_px = int(
        feather_px if feather_px is not None else resolved.baker.vignette_feather_px
    )

    if isinstance(src_img, Image.Image):
        if src_img.mode in ("RGBA", "LA") or (
            src_img.mode == "P" and "transparency" in src_img.info
        ):
            rgba_im = src_img.convert("RGBA")
            white_bg = Image.new("RGBA", rgba_im.size, (255, 255, 255, 255))
            rgb_im = Image.alpha_composite(white_bg, rgba_im).convert("RGB")
        else:
            rgb_im = src_img.convert("RGB")
        arr = np.asarray(rgb_im, dtype=np.float32)
    else:
        raw = np.asarray(src_img)
        if raw.ndim != 3 or raw.shape[-1] not in (3, 4):
            raise ValueError(f"Expected (H, W, 3|4) image array, got shape {raw.shape!r}")
        if raw.shape[-1] == 4:
            a = np.clip(raw[..., 3:4].astype(np.float32) / 255.0, 0.0, 1.0)
            arr = raw[..., :3].astype(np.float32) * a + 255.0 * (1.0 - a)
        else:
            arr = raw.astype(np.float32)

    h, w = arr.shape[:2]
    pad = max(1, min(16, max(8, min(h, w) // 16), max(1, min(h, w) // 4)))
    border_pixels = np.concatenate(
        [
            arr[:pad, :, :].reshape(-1, 3),
            arr[h - pad :, :, :].reshape(-1, 3),
            arr[:, :pad, :].reshape(-1, 3),
            arr[:, w - pad :, :].reshape(-1, 3),
        ],
        axis=0,
    )
    border_med = np.median(border_pixels, axis=0).astype(np.float32)

    scale = np.clip(
        np.where(border_med > 205.0, 255.0 / np.maximum(border_med, 1.0), 1.0),
        1.0,
        1.15,
    ).astype(np.float32)
    adj = np.clip(arr * scale[None, None, :], 0.0, 255.0)

    # Soft near-white paper shoulder (prevents corner-vignette smudges under multiply)
    y_adj = (0.2126 * adj[..., 0] + 0.7152 * adj[..., 1] + 0.0722 * adj[..., 2]) / 255.0
    chroma = (adj.max(axis=-1) - adj.min(axis=-1)) / 255.0
    near_white = (y_adj > eff_shoulder_luma) & (chroma < eff_shoulder_chroma)
    dist_white = np.linalg.norm(255.0 - adj, axis=-1)
    t_s = np.clip((dist_white - 10.0) / 18.0, 0.0, 1.0)
    s_w = t_s * t_s * (3.0 - 2.0 * t_s)
    shoulder_rgb = adj * s_w[..., None] + 255.0 * (1.0 - s_w[..., None])
    out = np.where(near_white[..., None], shoulder_rgb, adj)

    # Feathered outer border fade to exact #FFFFFF (0.00 ΔE multiply seam)
    if eff_feather_px > 0 and h >= 8 and w >= 8:
        f_px = min(eff_feather_px, max(2, min(h, w) // 4))
        y_idx = np.arange(h, dtype=np.float32)[:, None]
        x_idx = np.arange(w, dtype=np.float32)[None, :]
        d_edge = np.minimum(
            np.minimum(y_idx, float(h - 1) - y_idx),
            np.minimum(x_idx, float(w - 1) - x_idx),
        )
        v_raw = np.clip((d_edge - 1.0) / float(max(1, f_px - 1)), 0.0, 1.0)
        v_mask = v_raw * v_raw * (3.0 - 2.0 * v_raw)
        out = 255.0 * (1.0 - v_mask[..., None]) + out * v_mask[..., None]

    out_u8 = np.clip(np.rint(out), 0.0, 255.0).astype(np.uint8)
    return Image.fromarray(out_u8, mode="RGB")


def _key_uniform_border_background(
    cell: np.ndarray,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    bbox_alpha_threshold: int = 16,
    min_fg_fraction: float = 0.015,
    max_fg_fraction: float = 0.85,
) -> bool:
    """Dual-polarity border-connected BFS flood-fill keying (zero scipy).

    Mutates ``cell`` (H, W, 4 uint8) in-place and returns ``True`` ONLY when:
      - ``dark_matte`` (``warm_chalkboard``): border forms uniform matte slate (``bg_luma <= 52``
        and ``p90_dist <= 16``) with a distinct chalk figure; preserves enclosed dark hair/eyes.
      - ``light_paper`` (``engineering_vellum``, ``editorial_broadsheet``): border forms uniform
        light paper (``bg_luma >= 205`` and ``p90_dist <= 16``) with a distinct ink/gouache
        figure; strictly border-connected so interior white shirts/sclera stay opaque!
    """
    h, w = cell.shape[:2]
    if h < 16 or w < 16:
        return False

    resolved = _resolve_theme_manifest(theme)
    c_rgb = cell[..., :3].astype(np.float32)
    border_rgb = np.concatenate([c_rgb[0, :], c_rgb[-1, :], c_rgb[:, 0], c_rgb[:, -1]], axis=0)
    bg_rgb = np.median(border_rgb, axis=0)
    bg_luma = float(0.2126 * bg_rgb[0] + 0.7152 * bg_rgb[1] + 0.0722 * bg_rgb[2])

    if resolved.polarity == "dark_matte":
        if bg_luma > 52.0:
            return False
    else:
        if bg_luma < 205.0:
            return False

    border_dist = np.linalg.norm(border_rgb - bg_rgb[None, :], axis=1)
    if float(np.percentile(border_dist, 90)) > 16.0:
        return False

    dist = np.linalg.norm(c_rgb - bg_rgb[None, None, :], axis=2)
    tol_lo = 6.0 if resolved.polarity == "dark_matte" else 8.0
    tol_hi = 14.0 if resolved.polarity == "dark_matte" else 18.0
    tol = max(tol_lo, min(tol_hi, float(np.percentile(border_dist, 98)) + 3.0))
    exterior = _bfs_exterior_mask(dist <= tol)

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
    ramp_width = 12.0 if resolved.polarity == "dark_matte" else 14.0
    soft_band = (~exterior) & ext_dilated & (dist < (tol + ramp_width))
    if bool(soft_band.any()):
        soft_frac = np.clip((dist[soft_band] - tol) / ramp_width, 0.0, 1.0)
        soft_frac = soft_frac * soft_frac * (3.0 - 2.0 * soft_frac)
        c_alpha[soft_band] = np.clip(
            np.rint(c_alpha[soft_band].astype(np.float32) * soft_frac), 0.0, 255.0
        ).astype(np.uint8)

    if resolved.polarity == "dark_matte" and resolved.baker.preserve_dark_interiors:
        luma = (0.2126 * c_rgb[..., 0] + 0.7152 * c_rgb[..., 1] + 0.0722 * c_rgb[..., 2]).astype(
            np.float32
        )
        dark_mask = (~exterior) & (luma < (bg_luma - 7.0))
        if bool(dark_mask.any()):
            dark_alpha = np.clip((bg_luma - 7.0 - luma[dark_mask]) / 10.0, 0.0, 1.0) * 255.0
            c_alpha[dark_mask] = np.maximum(
                c_alpha[dark_mask], np.clip(np.rint(dark_alpha), 0.0, 255.0).astype(np.uint8)
            )

    if int(c_alpha.min()) >= bbox_alpha_threshold:
        return False

    cell[..., 3] = c_alpha
    cell[c_alpha == 0, :3] = 0
    return True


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
    polarity: schemas.ThemePolarity = "dark_matte",
) -> None:
    draw = ImageDraw.Draw(canvas)
    light_col = (232, 226, 214) if polarity == "light_paper" else (58, 76, 68)
    dark_col = (205, 198, 184) if polarity == "light_paper" else (25, 35, 31)
    for row in range(0, h, cell):
        for col in range(0, w, cell):
            is_light = ((row // cell) + (col // cell)) % 2 == 0
            color = light_col if is_light else dark_col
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
    aesthetic_preset: str = schemas.DEFAULT_THEME_ID,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    model_id: str = GENMEDIA_MODEL,
    transparent_flags: Mapping[str, bool] | None = None,
    plate_sha256s: Mapping[str, str] | None = None,
    fonts_dir: Path | None = None,
) -> Path:
    """Build a crisp 1920x1080 2x2 labeled CP-1 approval contact sheet in the active theme."""
    resolved_theme = _resolve_theme_manifest(theme if theme is not None else aesthetic_preset)
    surf = resolved_theme.surfaces
    acc = resolved_theme.accents
    specs = build_master_plate_specs(resolved_theme)

    resolved_fonts = fonts_dir if fonts_dir is not None else _resolve_bundled_fonts_dir()
    title_candidates = (
        ("SourceSerif4-Bold.ttf", "Inter-Bold.ttf")
        if resolved_theme.typography.display_serif == "Source Serif 4"
        else ("IBMPlexSans-Bold.ttf", "Inter-Bold.ttf")
    )
    body_candidates = (
        ("IBMPlexSans-Medium.ttf", "Inter-Medium.ttf")
        if resolved_theme.typography.body_sans == "IBM Plex Sans"
        else ("Inter-Medium.ttf", "Inter-Regular.ttf")
    )
    mono_candidates = (
        ("IBMPlexMono-Regular.ttf", "JetBrainsMonoNL-Regular.ttf")
        if resolved_theme.typography.mono == "IBM Plex Mono"
        else ("JetBrainsMonoNL-Regular.ttf", "Inter-Regular.ttf")
    )
    font_title = _load_font(resolved_fonts, title_candidates, 24)
    font_meta = _load_font(resolved_fonts, body_candidates, 16)
    font_pill = _load_font(resolved_fonts, body_candidates, 13)
    font_mono = _load_font(resolved_fonts, mono_candidates, 14)

    canvas_bg_rgb = _hex_to_rgb(surf.canvas_bg)
    surface_rgb = _hex_to_rgb(surf.surface)
    elevated_rgb = _hex_to_rgb(surf.surface_elevated)
    border_rgb = _hex_to_rgb(surf.border)
    text_primary_rgb = _hex_to_rgb(surf.text_primary)
    text_muted_rgb = _hex_to_rgb(surf.text_muted)
    accent_primary_rgb = _hex_to_rgb(acc.primary)
    radius_px = max(2, int(resolved_theme.sub_engines.card_radius_px))

    canvas = Image.new("RGB", (CONTACT_SHEET_WIDTH, CONTACT_SHEET_HEIGHT), canvas_bg_rgb)
    draw = ImageDraw.Draw(canvas)

    # Top header bar (88px)
    top_bar_h = 88
    draw.rectangle([0, 0, CONTACT_SHEET_WIDTH, top_bar_h], fill=surface_rgb)
    draw.line([(0, top_bar_h), (CONTACT_SHEET_WIDTH, top_bar_h)], fill=border_rgb, width=2)

    header_title = f"BOOK VISUAL BIBLE  ·  {book_id or 'untitled_book'}"
    draw.text((32, 18), header_title, fill=text_primary_rgb, font=font_title)
    subtitle = (
        f"theme: {resolved_theme.display_name} ({resolved_theme.theme_id})   |   "
        f"polarity: {resolved_theme.polarity}   |   model: {model_id}"
    )
    draw.text((32, 52), subtitle, fill=text_muted_rgb, font=font_meta)

    # 6 semantic accent palette swatch pills along right side of top bar
    swatches = _contact_sheet_accent_swatches(resolved_theme)
    pill_w = 148
    pill_h = 34
    pill_gap = 10
    total_pills_w = len(swatches) * pill_w + (len(swatches) - 1) * pill_gap
    px = CONTACT_SHEET_WIDTH - 32 - total_pills_w
    py = (top_bar_h - pill_h) // 2

    for label, pal_key, default_hex in swatches:
        swatch_hex = str(palette_hex.get(pal_key, palette_hex.get(label, default_hex))).upper()
        swatch_rgb = _hex_to_rgb(swatch_hex)
        draw.rounded_rectangle(
            [px, py, px + pill_w, py + pill_h],
            radius=radius_px,
            fill=elevated_rgb,
            outline=border_rgb,
            width=1,
        )
        draw.ellipse([px + 10, py + 9, px + 26, py + 25], fill=swatch_rgb)
        draw.text(
            (px + 33, py + 9),
            f"{label[:4]} {swatch_hex[1:]}",
            fill=text_primary_rgb,
            font=font_pill,
        )
        px += pill_w + pill_gap

    # 2x2 Grid: 2 x (916 x 464) tiles with 24px gutter
    margin_x = 32
    margin_top = top_bar_h + 24
    gutter = 24
    tile_w = 916
    tile_h = 464
    tile_bg = canvas_bg_rgb

    for idx, plate_id in enumerate(PLATE_ORDER):
        row = idx // 2
        col = idx % 2
        tx = margin_x + col * (tile_w + gutter)
        ty = margin_top + row * (tile_h + gutter)

        draw.rounded_rectangle(
            [tx, ty, tx + tile_w, ty + tile_h],
            radius=radius_px,
            fill=tile_bg,
            outline=border_rgb,
            width=2,
        )

        spec = specs[plate_id]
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
            if (
                resolved_theme.compositing_mode == "multiply"
                and not is_transparent
                and plate_id != "ref_backdrop_texture"
            ):
                src_f = np.asarray(resized.convert("RGB"), dtype=np.float32) / 255.0
                dst_f = np.array(tile_bg, dtype=np.float32) / 255.0
                mul_u8 = np.clip(np.rint(src_f * dst_f[None, None, :] * 255.0), 0.0, 255.0).astype(
                    np.uint8
                )
                composited = Image.fromarray(mul_u8, mode="RGB")
            else:
                tile_patch = Image.new("RGBA", (new_w, new_h), (*tile_bg, 255))
                composited = Image.alpha_composite(tile_patch, resized).convert("RGB")
            canvas.paste(composited, (paste_x, paste_y))

        # Optional RGBA corner badge with polarity-matched checkerboard hint
        if is_transparent:
            badge_w, badge_h = 84, 26
            bx = tx + tile_w - badge_w - 14
            by = ty + 14
            draw.rounded_rectangle(
                [bx, by, bx + badge_w, by + badge_h],
                radius=radius_px,
                fill=elevated_rgb,
                outline=accent_primary_rgb,
                width=1,
            )
            _draw_checkerboard_badge(
                canvas,
                bx + 6,
                by + 5,
                16,
                16,
                cell=4,
                polarity=resolved_theme.polarity,
            )
            draw.text((bx + 28, by + 6), "RGBA", fill=accent_primary_rgb, font=font_pill)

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
            radius=radius_px,
            fill=surface_rgb,
            outline=border_rgb,
            width=1,
        )
        draw.text((tx + 24, by0 + 7), label_text, fill=text_primary_rgb, font=font_mono)

    return _save_image_atomic(canvas, out_path)


# ---------------------------------------------------------------------------
# Book Memory Linkage & Workspace Discovery Helpers
# ---------------------------------------------------------------------------


def _link_book_memory(
    book_dir: Path,
    bible_filename: str = "visual_bible.json",
    *,
    theme_id: schemas.ThemeId | None = None,
) -> bool:
    """Update ``<book_dir>/book_memory.json`` with ``visual_bible_ref`` & ``theme_id`` when present."""
    bm_path = book_dir / "book_memory.json"
    if not bm_path.is_file():
        return False
    memory = schemas.load_book_memory(bm_path)
    changed = False
    if memory.visual_bible_ref != bible_filename:
        memory.visual_bible_ref = bible_filename
        changed = True
    if theme_id is not None and memory.theme_id != theme_id:
        memory.theme_id = theme_id
        changed = True
    if changed:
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
# CP-0.5 Zero-Cost Theme Recommender & 3-Theme Specimen Picker (`$0.00`)
# ---------------------------------------------------------------------------


def _collect_book_theme_context(
    book_dir: Path,
    *,
    workspace: str | Path | None = None,
    book_title: str | None = None,
    domain: str | None = None,
    keywords: Sequence[str] = (),
) -> dict[str, Any]:
    """Gather optional book/chapter metadata at ``$0`` for deterministic theme routing & CP-0.5."""
    resolved_title = (book_title or "").strip()
    resolved_domain = (domain or "").strip()
    extra_keywords: list[str] = [str(k) for k in keywords if str(k).strip()]
    sample_equation = DEFAULT_PICKER_EQUATION
    book_id = _infer_book_id(book_dir)

    bm_path = book_dir / "book_memory.json"
    if bm_path.is_file():
        try:
            bm = schemas.load_book_memory(bm_path)
            if not resolved_title:
                resolved_title = bm.book_title
            book_id = bm.book_id
        except (OSError, ValueError, ValidationError):
            pass

    ck_candidates: list[Path] = []
    if workspace is not None:
        ws = Path(workspace).resolve()
        ck_candidates.append(ws / "01_ingested" / "chapter_knowledge.json")
    ck_candidates.append(book_dir / "01_ingested" / "chapter_knowledge.json")
    if book_dir.is_dir():
        for child in sorted(book_dir.iterdir()):
            if child.is_dir():
                cand = child / "01_ingested" / "chapter_knowledge.json"
                if cand.is_file():
                    ck_candidates.append(cand)

    for ck_path in ck_candidates:
        if not ck_path.is_file():
            continue
        try:
            ck = json.loads(ck_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(ck, Mapping):
            continue
        if not resolved_title and isinstance(ck.get("book_title"), str):
            resolved_title = ck["book_title"].strip()
        if not resolved_domain and isinstance(ck.get("domain"), str):
            resolved_domain = ck["domain"].strip()
        for sec in ck.get("sections") or []:
            if isinstance(sec, Mapping):
                sec_title = sec.get("title")
                if isinstance(sec_title, str) and sec_title.strip():
                    extra_keywords.append(sec_title.strip())
                for blk in sec.get("blocks") or []:
                    if not isinstance(blk, Mapping):
                        continue
                    btype = str(blk.get("type") or "")
                    if btype in {"code", "trace_example", "rubric_spec"}:
                        extra_keywords.append(btype)
                    if sample_equation == DEFAULT_PICKER_EQUATION:
                        for eq in blk.get("equations") or []:
                            if isinstance(eq, Mapping) and isinstance(eq.get("latex"), str):
                                eq_ltx = eq["latex"].strip()
                                if eq_ltx:
                                    sample_equation = eq_ltx
                                    break
        break

    if not resolved_title:
        resolved_title = book_id.replace("_", " ").replace("-", " ").title()

    return {
        "book_id": book_id,
        "book_title": resolved_title,
        "domain": resolved_domain,
        "keywords": extra_keywords,
        "sample_equation": sample_equation,
    }


def recommend_book_theme(
    book_dir: str | Path,
    *,
    workspace: str | Path | None = None,
    book_title: str | None = None,
    domain: str | None = None,
    keywords: Sequence[str] = (),
    write_json: bool = True,
) -> dict[str, Any]:
    """Deterministically recommend a V6 theme via ``ctl_tokens.recommend_theme_for_domain`` ($0)."""
    resolved_dir = Path(book_dir).resolve()
    ctx = _collect_book_theme_context(
        resolved_dir,
        workspace=workspace,
        book_title=book_title,
        domain=domain,
        keywords=keywords,
    )
    recommended_id, rationale = ctl_tokens.recommend_theme_for_domain(
        book_title=ctx["book_title"],
        domain=ctx["domain"],
        keywords=ctx["keywords"],
    )
    ranked_themes: list[str] = [recommended_id]
    for tid in schemas.VALID_THEME_IDS:
        if tid not in ranked_themes:
            ranked_themes.append(tid)

    rec_path = resolved_dir / "visual_bible" / THEME_RECOMMENDATION_FILENAME
    report: dict[str, Any] = {
        "ok": True,
        "action": "recommend_theme",
        "book_dir": str(resolved_dir),
        "book_id": ctx["book_id"],
        "book_title": ctx["book_title"],
        "domain": ctx["domain"],
        "recommended_theme": recommended_id,
        "rationale": rationale,
        "ranked_themes": ranked_themes,
        "sample_equation": ctx["sample_equation"],
        "estimated_cost_usd": 0.0,
        "recommendation_path": str(rec_path),
    }
    if write_json:
        schemas.save_json_atomic(rec_path, report)
    return report


def _resolve_templates_dir() -> Path:
    for env_var in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        root = os.environ.get(env_var)
        if root:
            cand = Path(root) / "skills" / "chapter-to-lecture" / "templates"
            if cand.is_dir():
                return cand
    return Path(__file__).resolve().parents[1] / "templates"


def _launch_playwright_chromium(pw: Any) -> Any:
    """Launch headless Chromium across system Chrome/Edge channels or bundled ms-playwright binaries."""
    launch_attempts: list[dict[str, Any]] = [
        {"channel": "chrome", "headless": True},
        {"channel": "msedge", "headless": True},
        {"headless": True},
    ]
    browsers_root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/opt/ms-playwright"))
    if browsers_root.is_dir():
        for pattern in (
            "chromium_headless_shell-*/chrome-headless-shell-*/chrome-headless-shell",
            "chromium-*/chrome-linux*/chrome",
        ):
            for cand in sorted(browsers_root.glob(pattern), reverse=True):
                if cand.is_file() and os.access(cand, os.X_OK):
                    launch_attempts.append({"executable_path": str(cand), "headless": True})
                    break

    last_exc: Exception | None = None
    for kwargs in launch_attempts:
        try:
            return pw.chromium.launch(**kwargs)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
    raise VisualBibleError(f"Unable to launch Playwright Chromium: {last_exc}") from last_exc


def _render_theme_picker_sheet_playwright(
    template_path: Path,
    context: Mapping[str, Any],
    out_path: Path,
    *,
    width: int = CONTACT_SHEET_WIDTH,
    height: int = CONTACT_SHEET_HEIGHT,
) -> Path:
    """Render ``templates/theme_picker_sheet.html`` via offline Playwright + Jinja2 ($0)."""
    import jinja2
    from playwright.sync_api import sync_playwright

    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(template_path.parent)),
        autoescape=jinja2.select_autoescape(["html", "xml"]),
    )
    render_ctx = {"width_px": int(width), "height_px": int(height), **dict(context)}
    html_str = env.get_template(template_path.name).render(**render_ctx)
    html_bytes = html_str.encode("utf-8")

    fonts_dir = _resolve_bundled_fonts_dir()
    vendor_dir = ctl_tokens.resolve_vendor_dir()
    tokens_default = ctl_tokens.load_ctl_tokens()
    tokens_css_default = ctl_tokens.render_css_variables(tokens_default)

    mime_map = {
        ".ttf": "font/ttf",
        ".woff2": "font/woff2",
        ".woff": "font/woff",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".json": "application/json; charset=utf-8",
    }

    def _handle_route(route: Any) -> None:
        url = str(route.request.url)
        if url == "https://ctl.local/__theme_picker_sheet.html":
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html_bytes)
            return
        if url.startswith("https://ctl.local/tokens.css"):
            route.fulfill(
                status=200, content_type="text/css; charset=utf-8", body=tokens_css_default
            )
            return
        if url.startswith("https://ctl.local/tokens.json"):
            route.fulfill(
                status=200,
                content_type="application/json; charset=utf-8",
                body=json.dumps(tokens_default),
            )
            return
        if url.startswith("https://ctl.local/fonts/") and fonts_dir is not None:
            rel = url.removeprefix("https://ctl.local/fonts/").split("?", 1)[0]
            target = (fonts_dir / rel).resolve()
            if target.is_relative_to(fonts_dir.resolve()) and target.is_file():
                ctype = mime_map.get(target.suffix.lower(), "application/octet-stream")
                route.fulfill(status=200, content_type=ctype, body=target.read_bytes())
                return
        if url.startswith("https://ctl.local/vendor/"):
            rel = url.removeprefix("https://ctl.local/vendor/").split("?", 1)[0]
            target = (vendor_dir / rel).resolve()
            if target.is_relative_to(vendor_dir.resolve()) and target.is_file():
                ctype = mime_map.get(target.suffix.lower(), "application/octet-stream")
                route.fulfill(status=200, content_type=ctype, body=target.read_bytes())
                return
        if url.startswith(("https://ctl.local/", "data:")) or url == "about:blank":
            route.fulfill(status=404, body=b"")
            return
        route.abort("blockedbyclient")

    with sync_playwright() as pw:
        browser = _launch_playwright_chromium(pw)
        try:
            page = browser.new_page(viewport={"width": int(width), "height": int(height)})
            page.route("**/*", _handle_route)
            page.goto("https://ctl.local/__theme_picker_sheet.html", wait_until="load")
            page.evaluate(
                "() => Promise.all(["
                "document.fonts ? document.fonts.ready : Promise.resolve(),"
                "window.__ctlReady || Promise.resolve()"
                "])"
            )
            png_bytes = page.screenshot(type="png", full_page=False)
        finally:
            browser.close()

    return _save_bytes_atomic(out_path, png_bytes)


def _render_theme_picker_sheet_pil(
    context: Mapping[str, Any],
    out_path: Path,
    *,
    width: int = CONTACT_SHEET_WIDTH,
    height: int = CONTACT_SHEET_HEIGHT,
    fonts_dir: Path | None = None,
) -> Path:
    """Clean pure-Pillow fallback renderer for CP-0.5 ``theme_picker_sheet.png`` ($0)."""
    resolved_fonts = fonts_dir if fonts_dir is not None else _resolve_bundled_fonts_dir()
    font_h1 = _load_font(resolved_fonts, ("Inter-Bold.ttf", "IBMPlexSans-Bold.ttf"), 28)
    font_h2 = _load_font(resolved_fonts, ("SourceSerif4-Bold.ttf", "Inter-Bold.ttf"), 26)
    font_body = _load_font(resolved_fonts, ("Inter-Regular.ttf", "IBMPlexSans-Regular.ttf"), 17)
    font_meta = _load_font(resolved_fonts, ("Inter-Medium.ttf", "Inter-Regular.ttf"), 15)
    font_mono = _load_font(
        resolved_fonts, ("JetBrainsMonoNL-Regular.ttf", "IBMPlexMono-Regular.ttf"), 15
    )

    themes_list: Sequence[Mapping[str, Any]] = context["themes"]
    canvas = Image.new("RGB", (width, height), (28, 30, 32))
    draw = ImageDraw.Draw(canvas)

    # Top header banner
    header_h = 92
    draw.rectangle([0, 0, width, header_h], fill=(22, 24, 26))
    draw.line([(0, header_h), (width, header_h)], fill=(70, 76, 82), width=2)
    draw.text(
        (32, 16),
        f"CP-0.5 THEME PICKER  ·  {context.get('book_title', 'Untitled Book')}",
        fill=(242, 237, 226),
        font=font_h1,
    )
    draw.text(
        (32, 54),
        (
            f"Recommended: {context.get('recommended_theme', schemas.DEFAULT_THEME_ID)}   |   "
            f"$0.00 Specimen Preview   |   {context.get('recommendation_rationale', '')[:115]}"
        ),
        fill=(188, 194, 183),
        font=font_meta,
    )

    # 3 equal-width specimen columns
    pad = 24
    col_gap = 20
    col_w = (width - 2 * pad - 2 * col_gap) // 3
    col_y0 = header_h + 20
    col_y1 = height - 24

    for idx, t_data in enumerate(themes_list):
        x0 = pad + idx * (col_w + col_gap)
        x1 = x0 + col_w
        surf = t_data["surfaces"]
        acc = t_data["accents"]
        sub = t_data["sub_engines"]
        is_rec = bool(t_data.get("is_recommended"))

        bg_rgb = _hex_to_rgb(surf["canvas_bg"])
        card_rgb = _hex_to_rgb(surf["surface"])
        code_rgb = _hex_to_rgb(surf["surface_code"])
        border_rgb = _hex_to_rgb(surf["border"])
        ink_rgb = _hex_to_rgb(surf["text_primary"])
        muted_rgb = _hex_to_rgb(surf["text_muted"])
        code_ink_rgb = _hex_to_rgb(surf["code_ink"])
        prim_rgb = _hex_to_rgb(acc["primary"])
        on_acc_rgb = _hex_to_rgb(surf["text_on_accent"])
        radius = max(2, int(sub.get("card_radius_px", 2)))

        draw.rounded_rectangle(
            [x0, col_y0, x1, col_y1],
            radius=radius,
            fill=bg_rgb,
            outline=prim_rgb if is_rec else border_rgb,
            width=3 if is_rec else 2,
        )

        # Drafting grid hint for engineering_vellum
        if sub.get("canvas_texture") == "vellum_grid":
            grid_col = tuple(round(bg_rgb[c] * 0.94 + ink_rgb[c] * 0.06) for c in range(3))
            for gx in range(x0 + 24, x1, 24):
                draw.line([(gx, col_y0 + 2), (gx, col_y1 - 2)], fill=grid_col, width=1)
            for gy in range(col_y0 + 24, col_y1, 24):
                draw.line([(x0 + 2, gy), (x1 - 2, gy)], fill=grid_col, width=1)

        inner_x = x0 + 26
        inner_w = col_w - 52
        cy = col_y0 + 24

        # Badge row
        if is_rec:
            draw.rounded_rectangle(
                [inner_x, cy, inner_x + 178, cy + 30],
                radius=radius,
                fill=prim_rgb,
            )
            draw.text((inner_x + 14, cy + 6), "RECOMMENDED", fill=on_acc_rgb, font=font_meta)
        draw.text(
            (x1 - 210, cy + 6),
            f"{t_data['polarity']} · {t_data['compositing_mode']}",
            fill=muted_rgb,
            font=font_meta,
        )
        cy += 48

        draw.text((inner_x, cy), str(t_data["display_name"]), fill=ink_rgb, font=font_h2)
        cy += 38
        draw.text((inner_x, cy), f"id: {t_data['theme_id']}", fill=muted_rgb, font=font_mono)
        cy += 32
        draw.text(
            (inner_x, cy),
            f"Type: {t_data['typography']['display_serif']} / {t_data['typography']['body_sans']}",
            fill=muted_rgb,
            font=font_meta,
        )
        cy += 36

        # Specimen surface card + equation preview
        card_h = 210
        draw.rounded_rectangle(
            [inner_x, cy, inner_x + inner_w, cy + card_h],
            radius=radius,
            fill=card_rgb,
            outline=border_rgb,
            width=2,
        )
        draw.text(
            (inner_x + 18, cy + 16),
            str(context.get("book_title", "Lecture Specimen"))[:36],
            fill=ink_rgb,
            font=font_h2,
        )
        draw.text(
            (inner_x + 18, cy + 56),
            "Clear editorial hierarchy & tactile substrate",
            fill=muted_rgb,
            font=font_body,
        )
        draw.text(
            (inner_x + 18, cy + 94),
            f"Eq: {str(context.get('sample_equation', DEFAULT_PICKER_EQUATION))[:38]}",
            fill=prim_rgb,
            font=font_mono,
        )

        # Semantic pills (PASS / WARN / FAIL)
        pill_y = cy + 148
        for p_idx, (p_lbl, p_hex) in enumerate(
            [
                ("PASS", acc["positive"]),
                ("WARN", acc["warning_fill"]),
                ("FAIL", acc["negative"]),
            ]
        ):
            px0 = inner_x + 18 + p_idx * 116
            p_ink = (
                ink_rgb if (p_lbl == "WARN" and t_data["polarity"] == "light_paper") else on_acc_rgb
            )
            draw.rounded_rectangle(
                [px0, pill_y, px0 + 98, pill_y + 34],
                radius=radius,
                fill=_hex_to_rgb(p_hex),
            )
            draw.text((px0 + 22, pill_y + 8), p_lbl, fill=p_ink, font=font_meta)
        cy += card_h + 24

        # Code inset block honoring code_polarity
        code_h = 148
        draw.rounded_rectangle(
            [inner_x, cy, inner_x + inner_w, cy + code_h],
            radius=radius,
            fill=code_rgb,
            outline=_hex_to_rgb(surf["surface_code_border"]),
            width=1,
        )
        code_lines = [
            f"# code_polarity: {sub['code_polarity']}",
            "def cohen_kappa(po: float, pe: float) -> float:",
            "    return (po - pe) / max(1.0 - pe, 1e-9)",
        ]
        for l_idx, line in enumerate(code_lines):
            draw.text(
                (inner_x + 16, cy + 18 + l_idx * 34),
                line,
                fill=code_ink_rgb,
                font=font_mono,
            )
        cy += code_h + 28

        # 6 Accent swatches strip
        sw_w = (inner_w - 5 * 10) // 6
        for s_idx, skey in enumerate(
            ("primary", "positive", "warning_ink", "negative", "secondary", "tertiary")
        ):
            sx0 = inner_x + s_idx * (sw_w + 10)
            s_hex = acc[skey]
            draw.rounded_rectangle(
                [sx0, cy, sx0 + sw_w, cy + 44],
                radius=radius,
                fill=_hex_to_rgb(s_hex),
                outline=border_rgb,
                width=1,
            )
            draw.text((sx0, cy + 50), s_hex, fill=muted_rgb, font=font_meta)
        cy += 92

        # Photometry badge footer
        draw.text(
            (inner_x, min(cy, col_y1 - 44)),
            "WCAG AA/AAA + APCA-W3 PASS  ·  $0.00 Preview",
            fill=muted_rgb,
            font=font_meta,
        )

    return _save_image_atomic(canvas, out_path)


def build_theme_picker_sheet(
    book_dir: str | Path,
    *,
    out_path: Path | None = None,
    workspace: str | Path | None = None,
    book_title: str | None = None,
    domain: str | None = None,
    keywords: Sequence[str] = (),
    fonts_dir: Path | None = None,
    prefer_playwright: bool = True,
) -> dict[str, Any]:
    """Render the CP-0.5 ``$0.00`` 3-theme comparison sheet ``theme_picker_sheet.png``.

    Uses Playwright + Jinja2 ``templates/theme_picker_sheet.html`` when available, falling back
    cleanly to a deterministic Pillow specimen renderer with zero API calls.
    """
    resolved_dir = Path(book_dir).resolve()
    rec = recommend_book_theme(
        resolved_dir,
        workspace=workspace,
        book_title=book_title,
        domain=domain,
        keywords=keywords,
        write_json=True,
    )
    recommended_id = str(rec["recommended_theme"])
    ranked: list[str] = list(rec["ranked_themes"])

    themes_list: list[dict[str, Any]] = []
    themes_by_id: dict[str, dict[str, Any]] = {}
    for tid in schemas.VALID_THEME_IDS:
        t_dict = ctl_tokens.load_theme_dict(tid)
        t_dict["is_recommended"] = tid == recommended_id
        t_dict["rank"] = ranked.index(tid) + 1 if tid in ranked else 3
        t_dict["tokens_css"] = ctl_tokens.render_css_variables(t_dict)
        themes_list.append(t_dict)
        themes_by_id[tid] = t_dict

    context: dict[str, Any] = {
        "book_id": rec["book_id"],
        "book_title": rec["book_title"],
        "domain": rec["domain"],
        "recommended_theme": recommended_id,
        "recommendation_rationale": rec["rationale"],
        "ranked_themes": ranked,
        "sample_equation": rec["sample_equation"],
        "themes": themes_list,
        "themes_by_id": themes_by_id,
    }

    target_png = (
        Path(out_path).resolve()
        if out_path is not None
        else (resolved_dir / "visual_bible" / THEME_PICKER_SHEET_FILENAME)
    )
    template_path = _resolve_templates_dir() / "theme_picker_sheet.html"
    renderer_used = "pil_fallback"
    if prefer_playwright and template_path.is_file():
        try:
            _render_theme_picker_sheet_playwright(template_path, context, target_png)
            renderer_used = "playwright_jinja2"
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Playwright theme_picker_sheet render failed (%s); falling back to Pillow.", exc
            )
            _render_theme_picker_sheet_pil(context, target_png, fonts_dir=fonts_dir)
            renderer_used = "pil_fallback"
    else:
        _render_theme_picker_sheet_pil(context, target_png, fonts_dir=fonts_dir)

    w_px, h_px = _probe_png_dimensions(target_png)
    return {
        "ok": True,
        "action": "preview_sheet",
        "book_dir": str(resolved_dir),
        "book_id": rec["book_id"],
        "book_title": rec["book_title"],
        "recommended_theme": recommended_id,
        "rationale": rec["rationale"],
        "ranked_themes": ranked,
        "theme_picker_sheet_path": str(target_png),
        "recommendation_path": rec["recommendation_path"],
        "renderer_used": renderer_used,
        "width_px": w_px,
        "height_px": h_px,
        "estimated_cost_usd": 0.0,
    }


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
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    client: Any | None,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
    usage_ledger: gemini_qa.UsageLedger | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> Path:
    resolved_theme = _resolve_theme_manifest(theme)
    specs = build_master_plate_specs(resolved_theme)
    spec = specs[plate_id]
    out_path = plates_dir / spec.filename
    if spec.deterministic:
        return build_deterministic_backdrop_plate(out_path, theme=resolved_theme)

    if client is None:
        raise VisualBibleConfigError("GenMedia client is required to generate NB3 plates.")

    norm_thinking = _normalize_thinking_level(thinking_level)
    ref_bytes: list[bytes] = []
    for ref_id in spec.reference_plate_ids:
        ref_path = plates_dir / specs[ref_id].filename
        if not ref_path.is_file():
            raise VisualBibleError(
                f"Cannot generate {plate_id!r}: prerequisite plate {ref_id!r} missing at {ref_path}"
            )
        ref_bytes.append(ref_path.read_bytes())

    req_kwargs = build_plate_interaction_kwargs(
        plate_id,
        ref_images_bytes=ref_bytes,
        theme=resolved_theme,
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

    # Verify the payload decodes as a valid image and apply theme-native post-extraction
    with Image.open(io.BytesIO(png_bytes)) as raw_im:
        decoded = raw_im.copy()

    if spec.transparent_rgba:
        rgba_im = decoded.convert("RGBA")
        arr = np.asarray(rgba_im, dtype=np.uint8)
        if int(arr[..., 3].min()) >= 16:
            if resolved_theme.compositing_mode == "chalk_key":
                extracted = extract_chalk_rgba(rgba_im, theme=resolved_theme)
                return _save_image_atomic(extracted, out_path)
            # Light-paper fallback if NB3 returns opaque #FFFFFF instead of transparent RGBA
            cell_copy = arr.copy()
            if _key_uniform_border_background(cell_copy, theme=resolved_theme):
                return _save_image_atomic(Image.fromarray(cell_copy, mode="RGBA"), out_path)
    elif resolved_theme.compositing_mode == "multiply" and plate_id == "ref_world_campus":
        norm_im = normalize_light_paper_multiply(decoded, theme=resolved_theme)
        return _save_image_atomic(norm_im, out_path)

    return _save_bytes_atomic(out_path, png_bytes)


def _build_and_save_visual_bible(
    book_dir: Path,
    *,
    book_id: str,
    approved: bool,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
    model_id: str = GENMEDIA_MODEL,
    fonts_dir: Path | None = None,
    world_kit: schemas.WorldKitRecord | None = None,
) -> tuple[schemas.BookVisualBible, Path, Path]:
    resolved_theme = _resolve_theme_manifest(theme, book_dir=book_dir if theme is None else None)
    specs = build_master_plate_specs(resolved_theme)
    plates_dir = book_dir / "visual_bible"
    palette_hex = schemas.default_visual_bible_palette(resolved_theme.theme_id)
    style_lock = schemas.VisualBibleStyleLock(
        immutable_prefix=resolved_theme.prompt_dna.immutable_prefix,
        negative_constraints=list(resolved_theme.prompt_dna.negative_constraints),
        human_rule=resolved_theme.prompt_dna.human_rule,
    )
    t_sha = resolved_theme.theme_sha256 or schemas.compute_theme_sha256(resolved_theme)

    plate_records: dict[schemas.VisualBiblePlateId, schemas.ReferencePlateRecord] = {}
    plate_paths: dict[str, Path] = {}
    plate_shas: dict[str, str] = {}
    transparent_flags: dict[str, bool] = {}

    for plate_id in PLATE_ORDER:
        spec = specs[plate_id]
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
        aesthetic_preset=resolved_theme.theme_id,
        theme=resolved_theme,
        model_id=model_id,
        transparent_flags=transparent_flags,
        plate_sha256s=plate_shas,
        fonts_dir=fonts_dir,
    )

    bible_sha = schemas.compute_visual_bible_sha256(
        aesthetic_preset=resolved_theme.theme_id,
        palette_hex=palette_hex,
        style_lock=style_lock,
        reference_plates=plate_records,
        model_id=model_id,
        theme_sha256=t_sha,
    )

    now = datetime.now(UTC)
    bible = schemas.BookVisualBible(
        book_id=book_id,
        aesthetic_preset=resolved_theme.theme_id,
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
        theme_sha256=t_sha,
    )
    bible_path = schemas.save_visual_bible(bible, book_dir / "visual_bible.json")
    _link_book_memory(book_dir, "visual_bible.json", theme_id=resolved_theme.theme_id)
    return bible, bible_path, contact_sheet_path


def _plan_plates(
    book_dir: Path,
    *,
    target_plates: Sequence[schemas.VisualBiblePlateId],
    force: bool,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
) -> tuple[list[dict[str, Any]], float]:
    resolved_theme = _resolve_theme_manifest(theme)
    specs = build_master_plate_specs(resolved_theme)
    prompts = STYLE_PRESETS[resolved_theme.theme_id].plate_prompts
    norm_thinking = _normalize_thinking_level(thinking_level)
    per_plate_est = round(NB3_2K_IMAGE_COST_USD + NB3_THINKING_ESTIMATE_USD[norm_thinking], 4)
    plates_dir = book_dir / "visual_bible"
    planned: list[dict[str, Any]] = []
    est_cost = 0.0

    for plate_id in target_plates:
        spec = specs[plate_id]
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
            entry["prompt"] = prompts[plate_id]
            entry["generation_config"] = {"thinking_level": norm_thinking}
        planned.append(entry)

    return planned, round(est_cost, 4)


def init_book_visual_bible(
    book_dir: str | Path,
    *,
    book_id: str | None = None,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    force: bool = False,
    dry_run: bool = False,
    client: Any | None = None,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
    fonts_dir: Path | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, Any]:
    """Initialize (or update missing plates for) a book's V6 3-Theme Visual Bible."""
    norm_thinking = _normalize_thinking_level(thinking_level)
    resolved_dir = Path(book_dir).resolve()
    resolved_theme = _resolve_theme_manifest(
        theme,
        book_dir=resolved_dir if (theme is None and not force) else None,
    )
    resolved_book_id = _infer_book_id(resolved_dir, book_id)

    existing_bible: schemas.BookVisualBible | None = None
    bible_json = resolved_dir / "visual_bible.json"
    if bible_json.is_file():
        try:
            existing_bible = schemas.load_visual_bible(bible_json)
        except (OSError, ValueError, ValidationError) as exc:
            logger.debug("Rebuilding invalid existing visual_bible.json at %s: %s", bible_json, exc)
            existing_bible = None

    theme_changed = (
        existing_bible is not None and existing_bible.aesthetic_preset != resolved_theme.theme_id
    )
    effective_force = force or theme_changed

    planned, est_cost = _plan_plates(
        resolved_dir,
        target_plates=PLATE_ORDER,
        force=effective_force,
        theme=resolved_theme,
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
            "aesthetic_preset": resolved_theme.theme_id,
            "theme_id": resolved_theme.theme_id,
            "polarity": resolved_theme.polarity,
            "compositing_mode": resolved_theme.compositing_mode,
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
                theme=resolved_theme,
                client=active_client,
                model_id=model_id,
                thinking_level=norm_thinking,
                usage_ledger=usage_ledger,
                sleep_fn=sleep_fn,
            )
            generated_plates.append(plate_id)

    keep_approved = (
        bool(existing_bible.approved)
        if (existing_bible and not generated_plates and not theme_changed)
        else False
    )
    bible, saved_bible_path, sheet_path = _build_and_save_visual_bible(
        resolved_dir,
        book_id=resolved_book_id,
        approved=keep_approved,
        theme=resolved_theme,
        created_at=existing_bible.created_at if existing_bible else None,
        updated_at=datetime.now(UTC) if existing_bible else None,
        model_id=model_id,
        fonts_dir=fonts_dir,
        world_kit=existing_bible.world_kit if (existing_bible and not theme_changed) else None,
    )
    book_memory_linked = (resolved_dir / "book_memory.json").is_file()

    return {
        "ok": True,
        "action": "init_book",
        "dry_run": False,
        "book_dir": str(resolved_dir),
        "book_id": bible.book_id,
        "aesthetic_preset": bible.aesthetic_preset,
        "theme_id": bible.aesthetic_preset,
        "theme_sha256": bible.theme_sha256,
        "polarity": resolved_theme.polarity,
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
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    dry_run: bool = False,
    client: Any | None = None,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
    fonts_dir: Path | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, Any]:
    """Regenerate ONE reference plate, rebuild the contact sheet & hash, and reset ``approved=False``."""
    ctl_tokens.check_not_removed_plate_id(plate_id, book_dir=book_dir)
    if plate_id not in PLATE_ORDER:
        raise VisualBibleConfigError(
            f"Unknown plate_id {plate_id!r}. Expected one of: {', '.join(PLATE_ORDER)}"
        )

    norm_thinking = _normalize_thinking_level(thinking_level)
    resolved_dir = Path(book_dir).resolve()
    existing_bible: schemas.BookVisualBible | None = None
    bible_json = resolved_dir / "visual_bible.json"
    if bible_json.is_file():
        existing_bible = schemas.load_visual_bible(bible_json)

    resolved_theme = _resolve_theme_manifest(
        theme
        if theme is not None
        else (existing_bible.aesthetic_preset if existing_bible else None),
        book_dir=resolved_dir if theme is None else None,
    )
    resolved_book_id = _infer_book_id(resolved_dir, book_id)
    planned, est_cost = _plan_plates(
        resolved_dir,
        target_plates=(plate_id,),
        force=True,
        theme=resolved_theme,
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
            "aesthetic_preset": resolved_theme.theme_id,
            "theme_id": resolved_theme.theme_id,
            "thinking_level": norm_thinking,
            "api_calls_planned": sum(1 for p in planned if p["action"] == "generate_nb3"),
            "estimated_cost_usd": est_cost,
            "plates": planned,
        }

    plates_dir = resolved_dir / "visual_bible"
    plates_dir.mkdir(parents=True, exist_ok=True)

    spec = build_master_plate_specs(resolved_theme)[plate_id]
    active_client = client
    if not spec.deterministic and active_client is None:
        active_client = make_genmedia_client()

    usage_ledger = gemini_qa.UsageLedger()
    _generate_single_plate(
        plate_id,
        plates_dir,
        theme=resolved_theme,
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
        theme=resolved_theme,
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
        "aesthetic_preset": bible.aesthetic_preset,
        "theme_id": bible.aesthetic_preset,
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
    book_memory_linked = _link_book_memory(
        resolved_dir,
        "visual_bible.json",
        theme_id=bible.aesthetic_preset,
    )

    return {
        "ok": True,
        "action": "approve",
        "book_dir": str(resolved_dir),
        "book_id": bible.book_id,
        "aesthetic_preset": bible.aesthetic_preset,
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
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> bytes:
    """Synthesize a clean zero-text 3x2 transparent RGBA alignment-grid PNG for NB3 ($0)."""
    resolved = _resolve_theme_manifest(theme)
    canvas = Image.new("RGBA", (int(width), int(height)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    divider_rgba = (*_hex_to_rgb(resolved.surfaces.border), 96)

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
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> tuple[
    schemas.WorldArchetype,
    schemas.WorldScopeMode,
    list[schemas.WorldDistrictRecord],
    dict[str, schemas.RecurringPropRecord],
    dict[str, schemas.DiegeticMotifEntry],
]:
    """Load and strictly validate Story World districts, props, and theme-native motif grammar."""
    resolved_theme = _resolve_theme_manifest(theme)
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
        defaults = build_default_districts(resolved_theme, scope_mode=eff_scope)  # type: ignore[arg-type]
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

    raw_motifs = raw_spec.get("diegetic_motif_grammar") or build_default_motif_grammar(
        resolved_theme
    )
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
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
) -> str:
    """Build the theme-native 4K Discipline World Map prompt (strictly domain-named, zero chapter leaks)."""
    resolved = _resolve_theme_manifest(theme)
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
            "a cohesive cyclic architectural campus arranged in a wide sweeping arc "
            "connected by hand-drawn footpaths, cloistered walkways, and courtyard bridges"
        ),
        "layered_elevation_observatory": (
            "a stepped multi-tier architectural observatory rising across connected scholarly "
            "terraces linked by stone stairways, drafting walkways, and timber galleries"
        ),
        "constellation_archipelago": (
            "distinct sculpted architectural campus pavilions arranged across open substrate "
            "space linked by clean dotted paths and garden bridges"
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
        "; ".join(district_clauses) if district_clauses else "interconnected scholarly pavilions"
    )

    prompt = (
        f"Ultra-crisp 4K architectural discipline world map depicting {archetype_desc}. "
        f"{resolved.prompt_dna.world_map_style_clause} "
        f"Strictly match the surface, palette, and hand-crafted linework of the attached "
        f"{resolved.display_name} Master Style Reference plates. "
        f"{scope_desc} Architectural districts with generous clean negative space between clusters "
        f"for smooth camera fly-in framing: {districts_str}. "
        f"{STRICT_ZERO_TEXT_AND_ANTI_SCIFI_LOCK}"
    )
    _assert_no_banned_hexes(prompt, context=f"build_world_map_prompt[{resolved.theme_id}]")
    return prompt


def build_world_map_interaction_kwargs(
    *,
    ref_images_bytes: Sequence[bytes],
    archetype: schemas.WorldArchetype,
    scope_mode: schemas.WorldScopeMode,
    districts: Sequence[schemas.WorldDistrictRecord],
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
) -> dict[str, Any]:
    """Construct verified NB3 ``interactions.create`` kwargs for the 4K Discipline World Map."""
    norm_thinking = _normalize_thinking_level(thinking_level)
    prompt = build_world_map_prompt(
        archetype=archetype,
        scope_mode=scope_mode,
        districts=districts,
        theme=theme,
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
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    model_id: str = GENMEDIA_MODEL,
    thinking_level: Literal["minimal", "medium", "high"] = DEFAULT_NB3_THINKING_LEVEL,
) -> dict[str, Any]:
    """Construct verified NB3 ``interactions.create`` kwargs for the 3x2 6-pose human cast sheet."""
    resolved = _resolve_theme_manifest(theme)
    norm_thinking = _normalize_thinking_level(thinking_level)
    prompt = build_cast_sheet_prompt(resolved)
    parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for raw_png in ref_images_bytes:
        parts.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(raw_png).decode("ascii"),
            }
        )
    bg_mode = "opaque" if resolved.compositing_mode == "chalk_key" else "transparent"
    return {
        "model": model_id,
        "input": parts,
        "response_format": {
            "type": "image",
            "mime_type": "image/png",
            "aspect_ratio": "3:2",
            "image_size": "2K",
            "background": bg_mode,
        },
        "generation_config": {"thinking_level": norm_thinking},
        "store": True,
    }


build_cast_sheet_interaction_kwargs = build_silhouette_sheet_interaction_kwargs


def slice_silhouette_pose_sheet(
    sheet_source: str | Path | Image.Image,
    out_dir: str | Path,
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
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
    """Pure-NumPy/Pillow dual-polarity tight-alpha-bbox slicer for the 3x2 6-pose cast sheet.

    Splits the ``W x H`` sheet into 6 equal ``(W // 3, H // 2)`` cells, shaves an ``8 px``
    inner border guard, runs dual-polarity exterior BFS keying (chalk-slate on ``warm_chalkboard``
    preserving dark hair/pupils, or light-paper border keying on ``engineering_vellum`` /
    ``editorial_broadsheet`` preserving interior white shirts/highlights) when opaque, runs Stage 1
    micro-alpha cleanup and theme-matched matte de-fringing (``theme.surfaces.canvas_bg``),
    extracts the tight ``alpha >= 16`` bounding box, and pastes each figure onto a uniform
    ``768 x 768`` RGBA canvas with locked bottom baseline and ``>= 10%`` transparent margins.
    """
    resolved_theme = _resolve_theme_manifest(theme)
    pose_specs = build_cast_pose_specs(resolved_theme)

    if isinstance(sheet_source, (str, Path)):
        with Image.open(sheet_source) as raw_im:
            sheet_rgba = raw_im.convert("RGBA").copy()
    else:
        sheet_rgba = sheet_source.convert("RGBA")

    w, h = sheet_rgba.size
    if w < 96 or h < 64:
        raise VisualBibleError(f"Cast pose sheet too small to slice into 3x2 cells: {w}x{h}")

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

    edge_rgb = np.array(_hex_to_rgb(resolved_theme.surfaces.canvas_bg), dtype=np.float32)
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

        # Dual-polarity opaque-sheet keying (warm_chalkboard slate OR light_paper #FFFFFF/#F3EFE6)
        if int(cell[..., 3].min()) >= bbox_alpha_threshold:
            _key_uniform_border_background(
                cell,
                theme=resolved_theme,
                bbox_alpha_threshold=bbox_alpha_threshold,
            )

        # Stage 1 RGBA fringe cleanup (`alpha < 8 -> 0` + theme canvas_bg matte de-fringing)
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
                f"Cast pose cell {idx + 1} ({pose_name}) lacks transparent alpha background "
                f"(min_alpha={int(c_alpha.min())})."
            )

        mask = c_alpha >= bbox_alpha_threshold
        if not bool(mask.any()):
            raise VisualBibleError(
                f"Cast pose cell {idx + 1} ({pose_name}) is empty after alpha fringe cleanup."
            )

        cell_opaque_frac = float(mask.mean())
        if cell_opaque_frac > 0.88:
            raise VisualBibleError(
                f"Cast pose cell {idx + 1} ({pose_name}) is overfilled/fused "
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
        pose_spec = pose_specs[pose_name]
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
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Delegate theme-driven ``33x33x33`` ``.cube`` LUT compilation to ``genmedia_assets`` ($0)."""
    import genmedia_assets

    return genmedia_assets.compile_book_unifier_cube(out_path, theme=theme, **kwargs)


def auto_locate_districts(
    map_image_path: str | Path,
    districts: Sequence[schemas.WorldDistrictRecord],
    *,
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
    client: Any | None = None,
    model_id: str = gemini_qa.GEMINI_CRITIC_MODEL,
    usage_ledger: gemini_qa.UsageLedger | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> list[schemas.WorldDistrictRecord]:
    """Locate normalized ``(u, v)`` coordinates for each district via ``gemini_qa.run_helium_structured_audit``."""
    if not districts:
        return []
    resolved_theme = _resolve_theme_manifest(theme)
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
        f"this {resolved_theme.display_name} architectural Discipline World Map. Keep coordinates "
        "inside [0.08, 0.92] and return strict JSON matching the schema.\n"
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
    theme_id: schemas.ThemeId | None = None,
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
            theme_id=theme_id or schemas.DEFAULT_THEME_ID,
        )

    existing_props: dict[str, schemas.RecurringPropRecord] = {}
    if memory.world_bible is not None:
        existing_props.update(memory.world_bible.recurring_case_props)
    existing_props.update(recurring_props)

    motif_colors = {entry.color_name: entry.hex for entry in motif_grammar.values()}
    memory.visual_bible_ref = memory.visual_bible_ref or "visual_bible.json"
    if theme_id is not None:
        memory.theme_id = theme_id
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
    theme: schemas.ThemeManifest | Mapping[str, Any] | str | None = None,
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
      2. ``visual_bible/cast_poses_rgba.png`` (3x2 diverse expressive human cast sheet)
         sliced via dual-polarity tight-alpha-bbox slicer into 6 uniform ``768x768`` RGBA poses
         under ``visual_bible/poses/pose_{1..6}_{name}.png``
      3. ``visual_bible/book_unifier.cube`` (theme-calibrated ``33x33x33`` Adobe 3D LUT)
      4. Optional ``--auto-locate-districts`` via ``gemini_qa.run_helium_structured_audit()``
      5. Syncs ``BookVisualBible.world_kit`` (preserving ``visual_bible_sha256``!) AND
         ``BookMemory.world_bible``.
    """
    norm_thinking = _normalize_thinking_level(thinking_level)
    resolved_dir = Path(book_dir).resolve()
    resolved_book_id = _infer_book_id(resolved_dir, book_id)

    bible_path = resolved_dir / "visual_bible.json"
    existing_bible_theme: str | None = None
    if bible_path.is_file():
        try:
            existing_bible_theme = schemas.load_visual_bible(bible_path).aesthetic_preset
        except (OSError, ValueError, ValidationError):
            existing_bible_theme = None

    resolved_theme = _resolve_theme_manifest(
        theme if theme is not None else existing_bible_theme,
        book_dir=resolved_dir if (theme is None and existing_bible_theme is None) else None,
    )

    eff_archetype, eff_scope, districts, recurring_props, motif_grammar = _parse_world_spec_payload(
        world_spec_path=world_spec_path,
        world_spec=world_spec,
        archetype=archetype,
        scope_mode=scope_mode,
        theme=resolved_theme,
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
        theme=resolved_theme,
    )
    cast_prompt = build_cast_sheet_prompt(resolved_theme)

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
            "artifact": "cast_poses_rgba",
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
            "aesthetic_preset": resolved_theme.theme_id,
            "theme_id": resolved_theme.theme_id,
            "polarity": resolved_theme.polarity,
            "world_archetype": eff_archetype,
            "scope_mode": eff_scope,
            "model_id": model_id,
            "thinking_level": norm_thinking,
            "auto_locate_districts": auto_locate_districts_flag,
            "api_calls_planned": api_calls_planned,
            "estimated_cost_usd": est_cost,
            "world_map_prompt": map_prompt,
            "silhouette_sheet_prompt": cast_prompt,
            "cast_sheet_prompt": cast_prompt,
            "districts": [d.model_dump(mode="json") for d in districts],
            "artifacts": artifacts_plan,
        }

    if not bible_path.is_file():
        raise VisualBibleConfigError(
            f"visual_bible.json not found in {resolved_dir}. Run --init-book before --init-world."
        )
    bible = schemas.load_visual_bible(bible_path)
    original_bible_sha = bible.visual_bible_sha256
    resolved_theme = _resolve_theme_manifest(theme if theme is not None else bible.aesthetic_preset)

    for req_pid in ("ref_world_campus", "ref_metaphor_object", "ref_human_cast"):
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
            (resolved_dir / bible.reference_plates["ref_world_campus"].path).read_bytes(),
            (resolved_dir / bible.reference_plates["ref_metaphor_object"].path).read_bytes(),
        ]
        map_kwargs = build_world_map_interaction_kwargs(
            ref_images_bytes=map_refs,
            archetype=eff_archetype,
            scope_mode=eff_scope,
            districts=districts,
            theme=resolved_theme,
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
            map_im = im_check.copy()
        if resolved_theme.compositing_mode == "multiply":
            map_im = normalize_light_paper_multiply(map_im, theme=resolved_theme)
            _save_image_atomic(map_im, map_path)
        else:
            _save_bytes_atomic(map_path, map_bytes)
        generated_artifacts.append("world_map_4k")

    _atomic_link_or_copy(map_path, map_compat_path)
    if regen_map or not preview_path.is_file():
        _build_world_map_preview(map_path, preview_path)

    map_dims = _probe_png_dimensions(map_path)

    # 2. Diverse Expressive 6-Pose Human Cast Sheet + Dual-Polarity Tight-Alpha-BBox Cell Slicer
    pose_records: dict[schemas.SilhouettePoseName, schemas.SilhouettePoseRecord]
    if regen_sil:
        assert active_client is not None
        grid_bytes = build_silhouette_alignment_grid(theme=resolved_theme)
        cast_ref_bytes = (resolved_dir / bible.reference_plates["ref_human_cast"].path).read_bytes()
        sil_kwargs = build_silhouette_sheet_interaction_kwargs(
            ref_images_bytes=[grid_bytes, cast_ref_bytes],
            theme=resolved_theme,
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
                    theme=resolved_theme,
                    canvas_size=SILHOUETTE_POSE_CANVAS_PX,
                    book_dir=resolved_dir,
                )
                last_slice_err = None
                break
            except VisualBibleError as exc:
                last_slice_err = exc
                logger.warning("Cast pose sheet slicing failed (%s); retrying.", exc)
        if last_slice_err is not None:
            raise last_slice_err
        generated_artifacts.append("cast_poses_rgba")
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
                theme=resolved_theme,
                canvas_size=SILHOUETTE_POSE_CANVAS_PX,
                book_dir=resolved_dir,
            )

    # 3. Book-Level Theme-Calibrated 33x33x33 `.cube` 3D LUT (`visual_bible/book_unifier.cube`, $0)
    if regen_lut:
        lut_info = compile_book_unifier_cube(cube_path, theme=resolved_theme)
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
            theme=resolved_theme,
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
        theme_id=resolved_theme.theme_id,
    )

    return {
        "ok": True,
        "action": "init_world",
        "dry_run": False,
        "book_dir": str(resolved_dir),
        "book_id": bible.book_id,
        "aesthetic_preset": resolved_theme.theme_id,
        "theme_id": resolved_theme.theme_id,
        "polarity": resolved_theme.polarity,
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
            "Bootstrap, approve, recommend, preview, or regenerate a V6 3-Theme Book Visual Bible "
            "(CP-0.5 Theme Picker + 4-plate Master Reference Pack + CP-1 style contact sheet + "
            "Milestone 2B Story World Kit)."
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
        "--theme",
        choices=schemas.VALID_THEME_IDS,
        default=None,
        help=(
            "V6 3-theme preset to lock during --init-book / --init-world / --regenerate "
            f"(default: {schemas.DEFAULT_THEME_ID})."
        ),
    )
    parser.add_argument(
        "--recommend-theme",
        action="store_true",
        help="CP-0.5 ($0): deterministically recommend one of the 3 V6 themes via domain signals.",
    )
    parser.add_argument(
        "--preview-sheet",
        action="store_true",
        help=(
            f"CP-0.5 ($0): render 3-theme side-by-side comparison sheet "
            f"visual_bible/{THEME_PICKER_SHEET_FILENAME}."
        ),
    )
    parser.add_argument(
        "--book-title",
        type=str,
        default=None,
        help="Optional book title override for --recommend-theme / --preview-sheet.",
    )
    parser.add_argument(
        "--domain",
        type=str,
        default=None,
        help="Optional domain override for --recommend-theme / --preview-sheet.",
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
            "Generate Milestone 2B Story World Kit (4K Discipline World Map, 6-pose diverse "
            "human cast sheet + 768x768 slicer, and theme-calibrated 33x33x33 book_unifier.cube LUT)."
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
        if report.get("recommended_theme"):
            print(f"  recommended: {report['recommended_theme']}", file=target)
        if report.get("theme_picker_sheet_path"):
            print(f"  picker_sheet:{report['theme_picker_sheet_path']}", file=target)
        if report.get("visual_bible_sha256"):
            print(f"  sha256:      {report['visual_bible_sha256']}", file=target)
        if report.get("world_kit_sha256"):
            print(f"  world_kit:   {report['world_kit_sha256']}", file=target)
        if "approved" in report:
            print(f"  approved:    {report['approved']}", file=target)
    else:
        print(f"ERROR: {report.get('error', 'unknown error')}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    want_picker = bool(args.recommend_theme or args.preview_sheet)
    want_world = bool(args.init_world or args.regenerate_world is not None)
    want_init_combo = bool(
        args.init_book
        and args.init_world
        and not args.approve
        and args.regenerate is None
        and args.regenerate_world is None
        and not want_picker
    )
    exclusive_groups = sum(
        1
        for flag in (
            want_picker,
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
                    "Specify one of --recommend-theme, --preview-sheet, --init-book, --init-world, "
                    "--approve, --regenerate, or --regenerate-world."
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
                "Flags --recommend-theme/--preview-sheet, --init-book, --approve, --regenerate, "
                "and --regenerate-world are mutually exclusive (only --init-book + --init-world "
                "or --recommend-theme + --preview-sheet may be combined)."
            ),
        }
        _emit_result(err, as_json=args.as_json, stream=sys.stdout if args.as_json else sys.stderr)
        return 2

    try:
        book_dir = _resolve_cli_book_dir(args)
        if want_picker:
            if args.preview_sheet:
                report = build_theme_picker_sheet(
                    book_dir,
                    workspace=args.workspace,
                    book_title=args.book_title,
                    domain=args.domain,
                )
            else:
                report = recommend_book_theme(
                    book_dir,
                    workspace=args.workspace,
                    book_title=args.book_title,
                    domain=args.domain,
                    write_json=not args.dry_run,
                )
        elif want_init_combo:
            book_report = init_book_visual_bible(
                book_dir,
                book_id=args.book_id,
                theme=args.theme,
                force=args.force,
                dry_run=args.dry_run,
                thinking_level=args.thinking_level,
            )
            world_report = init_world_kit(
                book_dir,
                book_id=args.book_id,
                theme=args.theme or book_report.get("aesthetic_preset"),
                world_spec_path=args.world_spec,
                archetype=args.archetype,
                scope_mode=args.scope,
                auto_locate_districts_flag=args.auto_locate_districts,
                force=args.force,
                dry_run=args.dry_run,
                thinking_level=args.thinking_level,
            )
            report = {
                "ok": True,
                "action": "init_book_and_world",
                "dry_run": args.dry_run,
                "book_dir": str(Path(book_dir).resolve()),
                "book_id": world_report["book_id"],
                "aesthetic_preset": world_report["aesthetic_preset"],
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
                theme=args.theme,
                force=args.force,
                dry_run=args.dry_run,
                thinking_level=args.thinking_level,
            )
        elif want_world:
            report = init_world_kit(
                book_dir,
                book_id=args.book_id,
                theme=args.theme,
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
                theme=args.theme,
                dry_run=args.dry_run,
                thinking_level=args.thinking_level,
            )
        else:
            report = approve_visual_bible(book_dir)
    except (VisualBibleConfigError, ctl_tokens.ObsidianThemeRemovedError) as exc:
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
