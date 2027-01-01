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
import os
import random
import re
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
from pydantic import ValidationError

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
        "approved": bible.approved,
        "book_memory_linked": book_memory_linked,
    }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="visual_bible.py",
        description=(
            "Bootstrap, approve, or regenerate a Book Visual Bible "
            "(4-plate Master Reference Pack + CP-1 style contact sheet)."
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
        help="With --init-book, regenerate all 4 plates even if already cached.",
    )
    parser.add_argument(
        "--thinking-level",
        choices=("minimal", "medium", "high"),
        default=DEFAULT_NB3_THINKING_LEVEL,
        help="NB3 reasoning depth for master style plates (default: medium).",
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
        if "approved" in report:
            print(f"  approved: {report['approved']}", file=target)
    else:
        print(f"ERROR: {report.get('error', 'unknown error')}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    actions_selected = sum(
        1 for flag in (args.init_book, args.approve, args.regenerate is not None) if flag
    )
    if actions_selected == 0:
        if args.dry_run:
            args.init_book = True
        else:
            err = {"ok": False, "error": "Specify one of --init-book, --approve, or --regenerate."}
            _emit_result(
                err, as_json=args.as_json, stream=sys.stdout if args.as_json else sys.stderr
            )
            return 2
    elif actions_selected > 1:
        err = {
            "ok": False,
            "error": "Flags --init-book, --approve, and --regenerate are mutually exclusive.",
        }
        _emit_result(err, as_json=args.as_json, stream=sys.stdout if args.as_json else sys.stderr)
        return 2

    try:
        book_dir = _resolve_cli_book_dir(args)
        if args.init_book:
            report = init_book_visual_bible(
                book_dir,
                book_id=args.book_id,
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
