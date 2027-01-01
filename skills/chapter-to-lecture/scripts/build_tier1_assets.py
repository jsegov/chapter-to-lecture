#!/usr/bin/env python3
"""Deterministic builder and verifier for bundled studio assets.

Generates and verifies:
  1. 12 pre-baked themed ambient mood canvases (`assets/backgrounds/{theme}_{mood}.png`,
     1920x1080 8-bit RGB PNG across `warm_chalkboard`, `engineering_vellum`, and
     `editorial_broadsheet` x 4 moods: `curiosity`, `build`, `derivation`, `resolution`).
  2. 8 D-minor tuned micro-SFX cues (`assets/sfx/*.wav`, 48 kHz 16-bit mono PCM WAV,
     peak <= -3 dBFS, total pack < 350 KB).
  3. 96 curated stroke-only ISC Lucide vector icon paths (`assets/icons/lucide_paths.json`)
     plus verbatim license (`assets/icons/LICENSE-Lucide-ISC.txt`).

Zero runtime API cost, zero external downloads required for backgrounds, SFX, or --check.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import sys
import wave
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ASSETS_ROOT = REPO_ROOT / "assets"

BG_WIDTH = 1920
BG_HEIGHT = 1080

SFX_SAMPLE_RATE = 48_000
SFX_TARGET_PEAK_DBFS = -4.0  # Strictly <= -3.0 dBFS (zero clipping, comfortable headroom)
SFX_MAX_PEAK_DBFS = -3.0
SFX_MAX_PACK_BYTES = 350_000

VALID_ICON_PRIMITIVE_TYPES: frozenset[str] = frozenset(
    {"path", "circle", "ellipse", "rect", "line", "polyline", "polygon"}
)

# Exact reconciled 96-icon curated stroke-only Lucide pack (v4_plan_tier1_cinema.md §2.1
# + 5 verified additions from v4_plan_verified.md §2.5).
CURATED_LUCIDE_ICONS: tuple[tuple[str, str], ...] = (
    # People & Roles (8)
    ("user", "people"),
    ("users", "people"),
    ("user-check", "people"),
    ("user-x", "people"),
    ("user-plus", "people"),
    ("bot", "people"),
    ("brain", "people"),
    ("eye", "people"),
    # Status & Verification (14)
    ("check", "status"),
    ("check-circle-2", "status"),
    ("x", "status"),
    ("x-circle", "status"),
    ("alert-triangle", "status"),
    ("alert-circle", "status"),
    ("info", "status"),
    ("help-circle", "status"),
    ("shield", "status"),
    ("shield-check", "status"),
    ("shield-alert", "status"),
    ("thumbs-up", "status"),
    ("thumbs-down", "status"),
    ("flag", "status"),
    # Data, Charts & Math (14)
    ("bar-chart-3", "data"),
    ("line-chart", "data"),
    ("pie-chart", "data"),
    ("trending-up", "data"),
    ("trending-down", "data"),
    ("activity", "data"),
    ("gauge", "data"),
    ("scale", "data"),
    ("sliders", "data"),
    ("filter", "data"),
    ("percent", "data"),
    ("sigma", "data"),
    ("hash", "data"),
    ("binary", "data"),
    # Systems, Code & Architecture (18 + 3 reconciled = 21)
    ("cpu", "systems"),
    ("database", "systems"),
    ("server", "systems"),
    ("layers", "systems"),
    ("workflow", "systems"),
    ("network", "systems"),
    ("git-branch", "systems"),
    ("git-merge", "systems"),
    ("git-pull-request", "systems"),
    ("git-commit-horizontal", "systems"),
    ("git-compare", "systems"),
    ("code-2", "systems"),
    ("terminal", "systems"),
    ("bug", "systems"),
    ("wrench", "systems"),
    ("settings", "systems"),
    ("box", "systems"),
    ("boxes", "systems"),
    ("package", "systems"),
    ("lock", "systems"),
    ("monitor", "systems"),
    # Documents & Workflows (13 + 1 reconciled = 14)
    ("file-text", "documents"),
    ("file-code", "documents"),
    ("file-check", "documents"),
    ("clipboard-check", "documents"),
    ("list-checks", "documents"),
    ("book-open", "documents"),
    ("graduation-cap", "documents"),
    ("search", "documents"),
    ("bookmark", "documents"),
    ("clock", "documents"),
    ("timer", "documents"),
    ("calendar", "documents"),
    ("message-square", "documents"),
    ("message-square-warning", "documents"),
    # Navigation, Emphasis & Domain Metaphors (24 + 1 reconciled = 25)
    ("arrow-right", "navigation"),
    ("arrow-left", "navigation"),
    ("arrow-up", "navigation"),
    ("arrow-down", "navigation"),
    ("arrow-up-right", "navigation"),
    ("refresh-cw", "navigation"),
    ("repeat", "navigation"),
    ("shuffle", "navigation"),
    ("link", "navigation"),
    ("unlink", "navigation"),
    ("key", "navigation"),
    ("unlock", "navigation"),
    ("sparkles", "navigation"),
    ("zap", "navigation"),
    ("flame", "navigation"),
    ("lightbulb", "navigation"),
    ("compass", "navigation"),
    ("target", "navigation"),
    ("crosshair", "navigation"),
    ("star", "navigation"),
    ("award", "navigation"),
    ("crown", "navigation"),
    ("home", "navigation"),
    ("building-2", "navigation"),
    ("anchor", "navigation"),
)

EXPECTED_ICON_NAMES: tuple[str, ...] = tuple(name for name, _ in CURATED_LUCIDE_ICONS)


THEME_IDS: tuple[str, ...] = (
    "warm_chalkboard",
    "engineering_vellum",
    "editorial_broadsheet",
)

MOOD_NAMES: tuple[str, ...] = (
    "curiosity",
    "build",
    "derivation",
    "resolution",
)


@dataclass(frozen=True)
class ThemeBackdropSpec:
    theme_id: str
    mood: str
    filename: str
    center_rgb: tuple[float, float, float]
    edge_rgb: tuple[float, float, float]
    tint_rgb: tuple[float, float, float]
    tint_peak: float
    seed: int


THEME_BACKDROP_SPECS: tuple[ThemeBackdropSpec, ...] = (
    # Theme 1: warm_chalkboard — matte heritage green-slate (#19231F, center #1F2B26 -> edge #141D1A)
    ThemeBackdropSpec(
        theme_id="warm_chalkboard",
        mood="curiosity",
        filename="warm_chalkboard_curiosity.png",
        center_rgb=(31.0, 43.0, 38.0),  # #1F2B26
        edge_rgb=(20.0, 29.0, 26.0),  # #141D1A
        tint_rgb=(147.0, 210.0, 236.0),  # #93D2EC (chalk sky dust whisper)
        tint_peak=0.012,
        seed=60101,
    ),
    ThemeBackdropSpec(
        theme_id="warm_chalkboard",
        mood="build",
        filename="warm_chalkboard_build.png",
        center_rgb=(30.0, 44.0, 38.0),
        edge_rgb=(19.0, 29.0, 26.0),
        tint_rgb=(141.0, 212.0, 160.0),  # #8DD4A0 (sage chalk dust whisper)
        tint_peak=0.012,
        seed=60102,
    ),
    ThemeBackdropSpec(
        theme_id="warm_chalkboard",
        mood="derivation",
        filename="warm_chalkboard_derivation.png",
        center_rgb=(31.0, 42.0, 39.0),
        edge_rgb=(20.0, 28.0, 27.0),
        tint_rgb=(203.0, 179.0, 235.0),  # #CBB3EB (lavender chalk dust whisper)
        tint_peak=0.011,
        seed=60103,
    ),
    ThemeBackdropSpec(
        theme_id="warm_chalkboard",
        mood="resolution",
        filename="warm_chalkboard_resolution.png",
        center_rgb=(33.0, 43.0, 37.0),
        edge_rgb=(21.0, 29.0, 25.0),
        tint_rgb=(242.0, 207.0, 109.0),  # #F2CF6D (warm butter chalk whisper)
        tint_peak=0.012,
        seed=60104,
    ),
    # Theme 2: engineering_vellum — warm drafting vellum (#F3EFE6) + whisper-faint 5mm grid (#E4DDD0)
    ThemeBackdropSpec(
        theme_id="engineering_vellum",
        mood="curiosity",
        filename="engineering_vellum_curiosity.png",
        center_rgb=(246.0, 242.0, 234.0),  # #F6F2EA
        edge_rgb=(240.0, 236.0, 226.0),  # #F0ECE2
        tint_rgb=(28.0, 77.0, 135.0),  # #1C4D87 (drafting cobalt whisper)
        tint_peak=0.005,
        seed=60201,
    ),
    ThemeBackdropSpec(
        theme_id="engineering_vellum",
        mood="build",
        filename="engineering_vellum_build.png",
        center_rgb=(245.0, 242.0, 234.0),
        edge_rgb=(239.0, 236.0, 226.0),
        tint_rgb=(26.0, 96.0, 112.0),  # #1A6070 (drafting teal whisper)
        tint_peak=0.005,
        seed=60202,
    ),
    ThemeBackdropSpec(
        theme_id="engineering_vellum",
        mood="derivation",
        filename="engineering_vellum_derivation.png",
        center_rgb=(245.0, 241.0, 233.0),
        edge_rgb=(239.0, 235.0, 225.0),
        tint_rgb=(82.0, 92.0, 107.0),  # #525C6B (graphite whisper)
        tint_peak=0.005,
        seed=60203,
    ),
    ThemeBackdropSpec(
        theme_id="engineering_vellum",
        mood="resolution",
        filename="engineering_vellum_resolution.png",
        center_rgb=(247.0, 243.0, 233.0),
        edge_rgb=(241.0, 236.0, 224.0),
        tint_rgb=(229.0, 183.0, 46.0),  # #E5B72E (warm mildliner lamp whisper)
        tint_peak=0.008,
        seed=60204,
    ),
    # Theme 3: editorial_broadsheet — warm archival cotton paper (#F6F3EC) + organic cotton-rag grain
    ThemeBackdropSpec(
        theme_id="editorial_broadsheet",
        mood="curiosity",
        filename="editorial_broadsheet_curiosity.png",
        center_rgb=(249.0, 246.0, 240.0),  # #F9F6F0
        edge_rgb=(243.0, 239.0, 231.0),  # #F3EFE7
        tint_rgb=(30.0, 77.0, 123.0),  # #1E4D7B (broadsheet cobalt whisper)
        tint_peak=0.004,
        seed=60301,
    ),
    ThemeBackdropSpec(
        theme_id="editorial_broadsheet",
        mood="build",
        filename="editorial_broadsheet_build.png",
        center_rgb=(248.0, 246.0, 239.0),
        edge_rgb=(242.0, 239.0, 231.0),
        tint_rgb=(35.0, 107.0, 72.0),  # #236B48 (forest wash whisper)
        tint_peak=0.004,
        seed=60302,
    ),
    ThemeBackdropSpec(
        theme_id="editorial_broadsheet",
        mood="derivation",
        filename="editorial_broadsheet_derivation.png",
        center_rgb=(248.0, 245.0, 239.0),
        edge_rgb=(242.0, 238.0, 229.0),
        tint_rgb=(109.0, 63.0, 107.0),  # #6D3F6B (plum folio whisper)
        tint_peak=0.004,
        seed=60303,
    ),
    ThemeBackdropSpec(
        theme_id="editorial_broadsheet",
        mood="resolution",
        filename="editorial_broadsheet_resolution.png",
        center_rgb=(250.0, 247.0, 239.0),
        edge_rgb=(244.0, 239.0, 230.0),
        tint_rgb=(232.0, 187.0, 74.0),  # #E8BB4A (warm sunlit ochre whisper)
        tint_peak=0.008,
        seed=60304,
    ),
)

EXPECTED_BACKGROUND_FILES: tuple[str, ...] = tuple(spec.filename for spec in THEME_BACKDROP_SPECS)

SFX_CUE_NAMES: tuple[str, ...] = (
    "whoosh_in",
    "whoosh_out",
    "tick_soft",
    "pop_reveal",
    "bloom_formula",
    "chime_ponder",
    "thud_alert",
    "lock_click",
)

# ---------------------------------------------------------------------------
# 1. Themed Ambient Canvas Synthesis (12 x 1920x1080 RGB PNG, zero scipy)
# ---------------------------------------------------------------------------


def _value_noise_2d(
    rng: np.random.Generator,
    height: int,
    width: int,
    grid_h: int,
    grid_w: int,
) -> np.ndarray:
    """Pure-NumPy smoothstep-interpolated 2D value noise in [-1, 1]."""
    grid = rng.uniform(-1.0, 1.0, size=(grid_h + 1, grid_w + 1)).astype(np.float32)
    y = np.linspace(0.0, float(grid_h), height, endpoint=False, dtype=np.float32)
    x = np.linspace(0.0, float(grid_w), width, endpoint=False, dtype=np.float32)
    iy = np.floor(y).astype(np.int32)
    ix = np.floor(x).astype(np.int32)
    fy = y - iy
    fx = x - ix
    sy = fy * fy * (3.0 - 2.0 * fy)
    sx = fx * fx * (3.0 - 2.0 * fx)
    g00 = grid[iy[:, None], ix[None, :]]
    g01 = grid[iy[:, None], ix[None, :] + 1]
    g10 = grid[iy[:, None] + 1, ix[None, :]]
    g11 = grid[iy[:, None] + 1, ix[None, :] + 1]
    top = g00 + (g01 - g00) * sx[None, :]
    bot = g10 + (g11 - g10) * sx[None, :]
    return top + (bot - top) * sy[:, None]


def _achromatic_tpdf_dither(
    rng: np.random.Generator,
    height: int,
    width: int,
    amplitude: float = 1.0,
) -> np.ndarray:
    """Static achromatic triangular-PDF spatial dither (prevents 8-bit banding cleanly)."""
    noise = (rng.random((height, width)) + rng.random((height, width)) - 1.0).astype(np.float32)
    return (noise * np.float32(amplitude))[..., None]


def _synthesize_warm_chalkboard(
    spec: ThemeBackdropSpec,
    x_coords: np.ndarray,
    y_coords: np.ndarray,
    rng: np.random.Generator,
) -> np.ndarray:
    """Matte heritage green-slate (#19231F) with erased-chalk dust clouds and mineral tooth."""
    edge = np.array(spec.edge_rgb, dtype=np.float32)
    center = np.array(spec.center_rgb, dtype=np.float32)
    tint = np.array(spec.tint_rgb, dtype=np.float32)
    chalk_ivory = np.array((242.0, 237.0, 226.0), dtype=np.float32)

    # 1. Soft overhead lecture-lamp falloff centered on MAIN_STAGE focal zone
    d = np.sqrt(((x_coords - 960.0) / 1120.0) ** 2 + ((y_coords - 468.0) / 700.0) ** 2)
    w = np.clip(1.0 - d, 0.0, 1.0) ** 1.45
    rgb = edge + w[..., None] * (center - edge)

    # 2. Subtle matte erased-chalk dust clouds (anisotropic horizontal felt-eraser sweeps)
    dust_coarse = _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 7, 12)
    dust_mid = _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 16, 26)
    dust_wipe = _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 28, 10)
    dust_field = 0.48 * dust_coarse + 0.30 * dust_mid + 0.22 * dust_wipe
    dust_veil = np.clip((dust_field + 0.15) / 1.15, 0.0, 1.0) ** 1.55

    # Keep outer margins and bottom caption strip (y >= 925) calm and uncluttered
    work_x = np.clip(1.0 - np.abs((x_coords - 960.0) / 960.0) ** 2.6, 0.0, 1.0)
    work_y = np.clip(1.0 - np.abs((y_coords - 470.0) / 510.0) ** 2.4, 0.0, 1.0)
    cap_fade = np.clip((940.0 - y_coords) / 140.0, 0.0, 1.0)
    board_mask = work_x * work_y * cap_fade

    # Blend matte ivory chalk dust + whisper-subtle mood pigment (0 neon glow)
    dust_color = 0.86 * chalk_ivory + 0.14 * tint
    rgb += (0.014 * dust_veil * board_mask)[..., None] * (dust_color - edge)

    # Ultra-subtle mood nuance in upper-center slate lighting (non-glowing, <= 2.5 RGB)
    mood_pool = np.exp(
        -0.5 * (((x_coords - 1020.0) / 720.0) ** 2 + ((y_coords - 340.0) / 420.0) ** 2)
    )
    rgb += (spec.tint_peak * mood_pool * cap_fade)[..., None] * (tint - edge)

    # 3. Matte slate mineral tooth + static achromatic TPDF dither
    tooth = _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 110, 195) * np.float32(0.85)
    rgb += tooth[..., None] + _achromatic_tpdf_dither(rng, BG_HEIGHT, BG_WIDTH, amplitude=1.10)
    return np.clip(np.rint(rgb), 0.0, 255.0).astype(np.uint8)


def _synthesize_engineering_vellum(
    spec: ThemeBackdropSpec,
    x_coords: np.ndarray,
    y_coords: np.ndarray,
    rng: np.random.Generator,
) -> np.ndarray:
    """Warm drafting vellum (#F3EFE6) with whisper-faint 5mm grid (#E4DDD0, <=4% luma delta)."""
    edge = np.array(spec.edge_rgb, dtype=np.float32)
    center = np.array(spec.center_rgb, dtype=np.float32)
    tint = np.array(spec.tint_rgb, dtype=np.float32)
    grid_target = np.array((228.0, 221.0, 208.0), dtype=np.float32)  # #E4DDD0

    # 1. Uniform bright drafting-table illumination with gentle folio edge falloff
    d = np.sqrt(((x_coords - 960.0) / 1180.0) ** 2 + ((y_coords - 500.0) / 740.0) ** 2)
    w = np.clip(1.0 - d, 0.0, 1.0) ** 1.35
    rgb = edge + w[..., None] * (center - edge)

    # 2. Whisper-subtle mood pigment bias (strictly < 1.5 RGB shift)
    mood_wash = np.exp(
        -0.5 * (((x_coords - 1260.0) / 780.0) ** 2 + ((y_coords - 300.0) / 480.0) ** 2)
    )
    rgb += (spec.tint_peak * mood_wash)[..., None] * (tint - center)

    # 3. Whisper-faint 5mm architectural drafting grid (24px minor, 120px major = 16x9 blocks)
    # Kept strictly <= 4% luma delta for crisp H.264 compression and zero moire
    xi = x_coords.astype(np.int32)
    yi = y_coords.astype(np.int32)
    minor_mask = ((xi % 24 == 0) | (yi % 24 == 0)).astype(np.float32)
    major_mask = ((xi % 120 == 0) | (yi % 120 == 0)).astype(np.float32)

    margin_x = np.clip(np.minimum(x_coords, BG_WIDTH - 1.0 - x_coords) / 42.0, 0.0, 1.0)
    margin_y = np.clip(np.minimum(y_coords, BG_HEIGHT - 1.0 - y_coords) / 36.0, 0.0, 1.0)
    cap_soft = 0.45 + 0.55 * np.clip((940.0 - y_coords) / 90.0, 0.0, 1.0)
    grid_env = margin_x * margin_y * cap_soft

    grid_strength = np.maximum(minor_mask * np.float32(0.36), major_mask * np.float32(0.56))
    grid_alpha = (grid_strength * grid_env)[..., None]
    rgb = rgb * (1.0 - grid_alpha) + grid_target * grid_alpha

    # 4. Subtle rag-vellum paper translucency & fine tactile tooth + static TPDF dither
    paper_cloud = _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 12, 20) * np.float32(
        1.10
    ) + _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 32, 56) * np.float32(0.60)
    paper_tooth = _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 135, 240) * np.float32(0.75)
    rgb += (paper_cloud + paper_tooth)[..., None]
    rgb += _achromatic_tpdf_dither(rng, BG_HEIGHT, BG_WIDTH, amplitude=0.90)
    return np.clip(np.rint(rgb), 0.0, 255.0).astype(np.uint8)


def _synthesize_editorial_broadsheet(
    spec: ThemeBackdropSpec,
    x_coords: np.ndarray,
    y_coords: np.ndarray,
    rng: np.random.Generator,
) -> np.ndarray:
    """Warm archival cotton paper (#F6F3EC) with organic cotton-rag fibers and folio edge tone."""
    edge = np.array(spec.edge_rgb, dtype=np.float32)
    center = np.array(spec.center_rgb, dtype=np.float32)
    tint = np.array(spec.tint_rgb, dtype=np.float32)

    # 1. Warm archival paper base with ultra-gentle folio perimeter tone
    d = np.sqrt(((x_coords - 960.0) / 1160.0) ** 2 + ((y_coords - 500.0) / 720.0) ** 2)
    w = np.clip(1.0 - d, 0.0, 1.0) ** 1.30
    rgb = edge + w[..., None] * (center - edge)

    # Subtle warm paper folio lip along top/bottom book edges
    edge_y = np.abs((y_coords - 540.0) / 540.0) ** 3.2
    folio_warm = np.array((-0.8, -1.2, -1.8), dtype=np.float32)
    rgb += edge_y[..., None] * folio_warm

    # 2. Ultra-subtle mood pigment wash
    mood_wash = np.exp(
        -0.5 * (((x_coords - 1200.0) / 800.0) ** 2 + ((y_coords - 320.0) / 480.0) ** 2)
    )
    rgb += (spec.tint_peak * mood_wash)[..., None] * (tint - center)

    # 3. Organic mould-made cotton cloud + subtle cross-laid cotton-rag fibers + tactile tooth
    sheet_cloud = _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 10, 18) * np.float32(
        1.35
    ) + _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 28, 48) * np.float32(0.75)
    fiber_h = _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 180, 32) * np.float32(0.65)
    fiber_v = _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 36, 180) * np.float32(0.45)
    tooth = _value_noise_2d(rng, BG_HEIGHT, BG_WIDTH, 150, 260) * np.float32(0.65)

    rgb += (sheet_cloud + fiber_h + fiber_v + tooth)[..., None]
    rgb += _achromatic_tpdf_dither(rng, BG_HEIGHT, BG_WIDTH, amplitude=0.90)
    return np.clip(np.rint(rgb), 0.0, 255.0).astype(np.uint8)


def synthesize_theme_backdrop(spec: ThemeBackdropSpec) -> np.ndarray:
    """Synthesize a deterministic 1920x1080 uint8 RGB themed ambient backdrop."""
    y_coords, x_coords = np.mgrid[0:BG_HEIGHT, 0:BG_WIDTH].astype(np.float32)
    rng = np.random.default_rng(spec.seed)
    if spec.theme_id == "warm_chalkboard":
        return _synthesize_warm_chalkboard(spec, x_coords, y_coords, rng)
    if spec.theme_id == "engineering_vellum":
        return _synthesize_engineering_vellum(spec, x_coords, y_coords, rng)
    if spec.theme_id == "editorial_broadsheet":
        return _synthesize_editorial_broadsheet(spec, x_coords, y_coords, rng)
    raise ValueError(f"Unsupported theme_id: {spec.theme_id!r}")


def build_backgrounds(
    assets_root: Path,
    *,
    optimize: bool = True,
    compress_level: int = 9,
) -> dict[str, int]:
    """Generate all 12 themed mood PNGs (3 themes x 4 moods) and return {filename: byte_size}."""
    out_dir = assets_root / "backgrounds"
    out_dir.mkdir(parents=True, exist_ok=True)
    sizes: dict[str, int] = {}
    for spec in THEME_BACKDROP_SPECS:
        arr = synthesize_theme_backdrop(spec)
        out_path = out_dir / spec.filename
        img = Image.fromarray(arr, mode="RGB")
        img.save(out_path, format="PNG", optimize=optimize, compress_level=compress_level)
        sizes[spec.filename] = out_path.stat().st_size
    return sizes


def verify_backgrounds(assets_root: Path) -> list[str]:
    """Verify all 12 themed PNGs exist, match 1920x1080 RGB, match synthesis, with no stray PNGs."""
    errors: list[str] = []
    bg_dir = assets_root / "backgrounds"
    expected_names = set(EXPECTED_BACKGROUND_FILES)
    if bg_dir.is_dir():
        unexpected = sorted(p.name for p in bg_dir.glob("*.png") if p.name not in expected_names)
        if unexpected:
            errors.append(f"Unexpected legacy or extra background PNGs in {bg_dir}: {unexpected}")
    for spec in THEME_BACKDROP_SPECS:
        path = bg_dir / spec.filename
        if not path.is_file():
            errors.append(f"Missing background: {path}")
            continue
        with Image.open(path) as im:
            if im.mode != "RGB" or im.size != (BG_WIDTH, BG_HEIGHT):
                errors.append(
                    f"{spec.filename}: expected RGB {BG_WIDTH}x{BG_HEIGHT}, got {im.mode} {im.size}"
                )
                continue
            actual = np.asarray(im, dtype=np.uint8)
        expected = synthesize_theme_backdrop(spec)
        if not np.array_equal(actual, expected):
            diff = np.abs(actual.astype(np.int16) - expected.astype(np.int16))
            max_diff = int(np.max(diff))
            mismatch_ratio = float(np.count_nonzero(diff) / diff.size)
            # Allow +/-1 LSB float32 transcendental rounding drift across CPU/libm
            # implementations (e.g. x86_64 glibc vs Apple Silicon arm64) on <0.1% of samples.
            if max_diff > 1 or mismatch_ratio >= 1e-3:
                errors.append(
                    f"{spec.filename}: pixel mismatch against deterministic synthesis "
                    f"(max_diff={max_diff}, mismatch_ratio={mismatch_ratio:.6f})"
                )
    return errors


# ---------------------------------------------------------------------------
# 2. D-Minor Procedural Micro-SFX Synthesis (48 kHz 16-bit mono PCM WAV)
# ---------------------------------------------------------------------------


def _fft_bandpass(
    signal: np.ndarray,
    sr: int,
    low_hz: float | None = None,
    high_hz: float | None = None,
    rolloff_hz: float = 80.0,
) -> np.ndarray:
    """Zero-phase FFT bandpass / lowpass filter with smooth raised-cosine skirts."""
    n = len(signal)
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    spec = np.fft.rfft(signal)
    mask = np.ones_like(freqs, dtype=np.float64)
    if low_hz is not None:
        lo_start = max(0.0, low_hz - rolloff_hz)
        mask *= np.where(
            freqs <= lo_start,
            0.0,
            np.where(
                freqs >= low_hz,
                1.0,
                0.5 * (1.0 - np.cos(np.pi * (freqs - lo_start) / max(low_hz - lo_start, 1e-6))),
            ),
        )
    if high_hz is not None:
        hi_end = high_hz + rolloff_hz
        mask *= np.where(
            freqs >= hi_end,
            0.0,
            np.where(
                freqs <= high_hz,
                1.0,
                0.5 * (1.0 + np.cos(np.pi * (freqs - high_hz) / max(hi_end - high_hz, 1e-6))),
            ),
        )
    return np.fft.irfft(spec * mask, n=n)


def _raised_cosine_attack(t: np.ndarray, attack_s: float) -> np.ndarray:
    if attack_s <= 0.0:
        return np.ones_like(t)
    u = np.clip(t / attack_s, 0.0, 1.0)
    return 0.5 * (1.0 - np.cos(np.pi * u))


def _apply_edge_tapers(
    signal: np.ndarray, sr: int, fade_in_ms: float, fade_out_ms: float
) -> np.ndarray:
    out = signal.copy()
    n_in = min(len(out), max(1, round(sr * fade_in_ms / 1000.0)))
    n_out = min(len(out), max(1, round(sr * fade_out_ms / 1000.0)))
    if n_in > 1:
        out[:n_in] *= 0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, n_in)))
    if n_out > 1:
        out[-n_out:] *= 0.5 * (1.0 + np.cos(np.pi * np.linspace(0.0, 1.0, n_out)))
    out[0] = 0.0
    out[-1] = 0.0
    return out


def _normalize_to_int16(
    signal: np.ndarray, target_dbfs: float = SFX_TARGET_PEAK_DBFS
) -> np.ndarray:
    peak = float(np.max(np.abs(signal)))
    if peak <= 1e-12:
        raise ValueError("Synthesized SFX signal is silent")
    target_linear = 10.0 ** (target_dbfs / 20.0)
    scaled = signal * (target_linear / peak)
    scaled = np.clip(scaled, -0.99, 0.99)
    pcm = np.rint(scaled * 32767.0).astype("<i2")
    pcm[0] = 0
    pcm[-1] = 0
    return pcm


def synthesize_sfx_cue(cue_name: str, sr: int = SFX_SAMPLE_RATE) -> np.ndarray:
    """Synthesize a single deterministic 48 kHz int16 mono SFX cue."""
    if cue_name == "whoosh_in":
        dur = 0.260
        n = round(sr * dur)
        t = np.arange(n, dtype=np.float64) / sr
        rng = np.random.default_rng(50101)
        noise = rng.standard_normal(n)
        low_band = _fft_bandpass(noise, sr, low_hz=240.0, high_hz=900.0, rolloff_hz=80.0)
        high_band = _fft_bandpass(noise, sr, low_hz=550.0, high_hz=1800.0, rolloff_hz=120.0)
        u = t / dur
        # Rising spectral center tilt from low_band -> high_band
        blended = (1.0 - 0.65 * u) * low_band + (0.35 + 0.85 * u) * high_band
        env = np.sin(np.pi * u) ** 1.6
        sig = _apply_edge_tapers(blended * env, sr, fade_in_ms=4.0, fade_out_ms=6.0)
        return _normalize_to_int16(sig)

    if cue_name == "whoosh_out":
        dur = 0.240
        n = round(sr * dur)
        t = np.arange(n, dtype=np.float64) / sr
        rng = np.random.default_rng(50102)
        noise = rng.standard_normal(n)
        high_band = _fft_bandpass(noise, sr, low_hz=600.0, high_hz=1500.0, rolloff_hz=100.0)
        low_band = _fft_bandpass(noise, sr, low_hz=220.0, high_hz=720.0, rolloff_hz=70.0)
        u = t / dur
        # Downward two-band crossfade (1500 -> 220 Hz) with asymmetric soft decay
        blended = ((1.0 - u) ** 1.2) * high_band + (u**0.8) * low_band
        rise = np.clip(u / 0.22, 0.0, 1.0)
        attack = 0.5 * (1.0 - np.cos(np.pi * rise))
        decay = np.where(u <= 0.22, 1.0, ((1.0 - u) / 0.78) ** 1.8)
        sig = _apply_edge_tapers(blended * attack * decay, sr, fade_in_ms=3.0, fade_out_ms=8.0)
        return _normalize_to_int16(sig)

    if cue_name == "tick_soft":
        dur = 0.045
        n = round(sr * dur)
        t = np.arange(n, dtype=np.float64) / sr
        # D6 (1174.66 Hz) + 0.35 * D7 (2349.32 Hz), tau = 7 ms, 1.5 ms attack
        f_d6 = 1174.66
        f_d7 = 2349.32
        tone = np.sin(2.0 * np.pi * f_d6 * t) + 0.35 * np.sin(2.0 * np.pi * f_d7 * t)
        rng = np.random.default_rng(50103)
        wood = _fft_bandpass(
            rng.standard_normal(n), sr, low_hz=900.0, high_hz=2400.0, rolloff_hz=150.0
        )
        wood_env = np.exp(-t / 0.0025)
        env = _raised_cosine_attack(t, 0.0015) * np.exp(-t / 0.007)
        sig = tone * env + 0.12 * wood * wood_env * _raised_cosine_attack(t, 0.001)
        sig = _apply_edge_tapers(sig, sr, fade_in_ms=1.0, fade_out_ms=3.0)
        return _normalize_to_int16(sig)

    if cue_name == "pop_reveal":
        dur = 0.080
        n = round(sr * dur)
        t = np.arange(n, dtype=np.float64) / sr
        # Smooth upward fifth chirp D5 (587.33) -> A5 (880.00 Hz)
        f0, f1 = 587.33, 880.00
        inst_freq = f0 + (f1 - f0) * (1.0 - np.exp(-t / 0.018))
        phase = 2.0 * np.pi * np.cumsum(inst_freq) / sr
        tone = np.sin(phase) + 0.18 * np.sin(2.0 * phase)
        env = _raised_cosine_attack(t, 0.003) * np.exp(-t / 0.022)
        sig = _apply_edge_tapers(tone * env, sr, fade_in_ms=1.5, fade_out_ms=5.0)
        return _normalize_to_int16(sig)

    if cue_name == "bloom_formula":
        dur = 0.680
        n = round(sr * dur)
        t = np.arange(n, dtype=np.float64) / sr
        # Warm felt harmonic swell: D5 + 0.55*A5 + 0.25*D6 + subtle 2 Hz chorus
        f_d5, f_a5, f_d6 = 587.33, 880.00, 1174.66
        chorus_lfo = 0.5 * (1.0 + 0.12 * np.sin(2.0 * np.pi * 2.0 * t))
        p1 = 0.5 * (
            np.sin(2.0 * np.pi * (f_d5 - 0.55) * t) + np.sin(2.0 * np.pi * (f_d5 + 0.55) * t)
        )
        p2 = 0.5 * (
            np.sin(2.0 * np.pi * (f_a5 - 0.70) * t) + np.sin(2.0 * np.pi * (f_a5 + 0.70) * t)
        )
        p3 = np.sin(2.0 * np.pi * f_d6 * t)
        t_tail = np.maximum(0.0, t - 0.028)
        env1 = _raised_cosine_attack(t, 0.028) * np.exp(-t_tail / 0.220)
        env2 = _raised_cosine_attack(t, 0.032) * np.exp(-t_tail / 0.185)
        env3 = _raised_cosine_attack(t, 0.036) * np.exp(-t_tail / 0.145)
        sig = (p1 * env1 + 0.55 * p2 * env2 + 0.25 * p3 * env3) * chorus_lfo
        sig = _apply_edge_tapers(sig, sr, fade_in_ms=4.0, fade_out_ms=20.0)
        return _normalize_to_int16(sig)

    if cue_name == "chime_ponder":
        dur = 1.200
        n = round(sr * dur)
        t = np.arange(n, dtype=np.float64) / sr
        # Warm felt bell: D5 (587.33 Hz) + 0.42*A5 (880.00 Hz) + 0.14*D6 (1174.66 Hz)
        f_d5, f_a5, f_d6 = 587.33, 880.00, 1174.66
        t_tail = np.maximum(0.0, t - 0.012)
        attack = _raised_cosine_attack(t, 0.012)
        s1 = np.sin(2.0 * np.pi * f_d5 * t) * np.exp(-t_tail / 0.340)
        s2 = 0.42 * np.sin(2.0 * np.pi * f_a5 * t) * np.exp(-t_tail / 0.260)
        s3 = 0.14 * np.sin(2.0 * np.pi * f_d6 * t) * np.exp(-t_tail / 0.180)
        sig = attack * (s1 + s2 + s3)
        sig = _apply_edge_tapers(sig, sr, fade_in_ms=3.0, fade_out_ms=30.0)
        return _normalize_to_int16(sig)

    if cue_name == "thud_alert":
        dur = 0.180
        n = round(sr * dur)
        t = np.arange(n, dtype=np.float64) / sr
        # Muted low pitch drop D3 (146.83) -> A1 (55.00 Hz), lowpass < 400 Hz
        f0, f1 = 146.83, 55.00
        inst_freq = f1 + (f0 - f1) * np.exp(-t / 0.032)
        phase = 2.0 * np.pi * np.cumsum(inst_freq) / sr
        tone = np.sin(phase) + 0.22 * np.sin(2.0 * phase)
        env = _raised_cosine_attack(t, 0.004) * np.exp(-t / 0.045)
        sig = _fft_bandpass(tone * env, sr, low_hz=None, high_hz=360.0, rolloff_hz=60.0)
        sig = _apply_edge_tapers(sig, sr, fade_in_ms=2.0, fade_out_ms=10.0)
        return _normalize_to_int16(sig)

    if cue_name == "lock_click":
        dur = 0.055
        n = round(sr * dur)
        t = np.arange(n, dtype=np.float64) / sr
        # Crisp mechanical detent: A5 (880 Hz) + 0.4*A6 (1760 Hz), tau = 9 ms + 2 ms transient
        f_a5, f_a6 = 880.00, 1760.00
        tone = np.sin(2.0 * np.pi * f_a5 * t) + 0.40 * np.sin(2.0 * np.pi * f_a6 * t)
        tone_env = _raised_cosine_attack(t, 0.001) * np.exp(-t / 0.009)
        rng = np.random.default_rng(50108)
        click = _fft_bandpass(
            rng.standard_normal(n), sr, low_hz=1200.0, high_hz=4500.0, rolloff_hz=200.0
        )
        click_env = _raised_cosine_attack(t, 0.0005) * np.exp(-t / 0.002)
        sig = tone * tone_env + 0.22 * click * click_env
        sig = _apply_edge_tapers(sig, sr, fade_in_ms=0.8, fade_out_ms=4.0)
        return _normalize_to_int16(sig)

    raise ValueError(f"Unknown SFX cue name: {cue_name!r}")


def _write_mono_wav(path: Path, pcm_int16: np.ndarray, sr: int = SFX_SAMPLE_RATE) -> int:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm_int16.astype("<i2").tobytes())
    return path.stat().st_size


def build_sfx(assets_root: Path) -> dict[str, int]:
    """Generate all 8 D-minor micro-SFX WAVs and return {filename: byte_size}."""
    out_dir = assets_root / "sfx"
    out_dir.mkdir(parents=True, exist_ok=True)
    sizes: dict[str, int] = {}
    for cue in SFX_CUE_NAMES:
        pcm = synthesize_sfx_cue(cue)
        filename = f"{cue}.wav"
        sizes[filename] = _write_mono_wav(out_dir / filename, pcm)
    return sizes


def verify_sfx(assets_root: Path) -> list[str]:
    """Verify all 8 SFX WAVs exist, match deterministic DSP, headroom, and total size budget."""
    errors: list[str] = []
    sfx_dir = assets_root / "sfx"
    total_bytes = 0
    max_peak_linear = 10.0 ** (SFX_MAX_PEAK_DBFS / 20.0)

    for cue in SFX_CUE_NAMES:
        filename = f"{cue}.wav"
        path = sfx_dir / filename
        if not path.is_file():
            errors.append(f"Missing SFX file: {path}")
            continue
        total_bytes += path.stat().st_size
        try:
            with wave.open(str(path), "rb") as wf:
                if (
                    wf.getnchannels() != 1
                    or wf.getsampwidth() != 2
                    or wf.getframerate() != SFX_SAMPLE_RATE
                ):
                    errors.append(
                        f"{filename}: expected 48kHz 16-bit mono, got "
                        f"ch={wf.getnchannels()} sw={wf.getsampwidth()} sr={wf.getframerate()}"
                    )
                    continue
                raw = wf.readframes(wf.getnframes())
        except wave.Error as exc:
            errors.append(f"{filename}: unreadable WAV ({exc})")
            continue

        actual = np.frombuffer(raw, dtype="<i2")
        expected = synthesize_sfx_cue(cue)
        if not np.array_equal(actual, expected):
            errors.append(f"{filename}: PCM mismatch against deterministic synthesis")
        peak = float(np.max(np.abs(actual))) / 32767.0
        if peak <= 0.05 or peak > max_peak_linear + 1e-4:
            errors.append(
                f"{filename}: peak {peak:.4f} outside allowed (0.05, {max_peak_linear:.4f}]"
            )

    if total_bytes >= SFX_MAX_PACK_BYTES:
        errors.append(
            f"Total SFX pack size {total_bytes} bytes exceeds {SFX_MAX_PACK_BYTES} byte cap"
        )
    return errors


# ---------------------------------------------------------------------------
# 3. Curated 96-Icon Lucide Manifest Compiler & Verifier
# ---------------------------------------------------------------------------

_NUM_RE = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")
_SVG_PATH_TOKEN_RE = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")
_SVG_CMD_ARG_COUNTS: dict[str, int] = {
    "M": 2,
    "m": 2,
    "L": 2,
    "l": 2,
    "H": 1,
    "h": 1,
    "V": 1,
    "v": 1,
    "C": 6,
    "c": 6,
    "S": 4,
    "s": 4,
    "Q": 4,
    "q": 4,
    "T": 2,
    "t": 2,
    "A": 7,
    "a": 7,
    "Z": 0,
    "z": 0,
}


def _clean_float(val: str) -> float | int:
    num = float(val)
    if num.is_integer():
        return int(num)
    return round(num, 4)


def _parse_svg_points(points_str: str) -> list[list[float | int]]:
    nums = [_clean_float(m) for m in _NUM_RE.findall(points_str)]
    if len(nums) < 4 or len(nums) % 2 != 0:
        raise ValueError(f"Malformed SVG points attribute: {points_str!r}")
    return [[nums[i], nums[i + 1]] for i in range(0, len(nums), 2)]


def _parse_lucide_svg(svg_path: Path) -> list[dict[str, Any]]:
    root = ET.fromstring(svg_path.read_text(encoding="utf-8"))
    if root.attrib.get("viewBox") != "0 0 24 24":
        raise ValueError(f"{svg_path.name}: unexpected viewBox {root.attrib.get('viewBox')!r}")

    primitives: list[dict[str, Any]] = []
    for child in root:
        tag = child.tag.split("}")[-1]
        if tag == "path":
            primitives.append({"type": "path", "d": child.attrib["d"].strip()})
        elif tag == "circle":
            primitives.append(
                {
                    "type": "circle",
                    "cx": _clean_float(child.attrib["cx"]),
                    "cy": _clean_float(child.attrib["cy"]),
                    "r": _clean_float(child.attrib["r"]),
                }
            )
        elif tag == "ellipse":
            primitives.append(
                {
                    "type": "ellipse",
                    "cx": _clean_float(child.attrib["cx"]),
                    "cy": _clean_float(child.attrib["cy"]),
                    "rx": _clean_float(child.attrib["rx"]),
                    "ry": _clean_float(child.attrib["ry"]),
                }
            )
        elif tag == "rect":
            prim: dict[str, Any] = {
                "type": "rect",
                "x": _clean_float(child.attrib.get("x", "0")),
                "y": _clean_float(child.attrib.get("y", "0")),
                "width": _clean_float(child.attrib["width"]),
                "height": _clean_float(child.attrib["height"]),
            }
            rx_raw = child.attrib.get("rx", child.attrib.get("ry"))
            if rx_raw is not None:
                rx_val = _clean_float(rx_raw)
                if rx_val:
                    prim["rx"] = rx_val
            primitives.append(prim)
        elif tag == "line":
            primitives.append(
                {
                    "type": "line",
                    "x1": _clean_float(child.attrib["x1"]),
                    "y1": _clean_float(child.attrib["y1"]),
                    "x2": _clean_float(child.attrib["x2"]),
                    "y2": _clean_float(child.attrib["y2"]),
                }
            )
        elif tag in ("polyline", "polygon"):
            primitives.append(
                {
                    "type": tag,
                    "points": _parse_svg_points(child.attrib["points"]),
                }
            )
        else:
            raise ValueError(f"{svg_path.name}: unsupported SVG element <{tag}>")
    if not primitives:
        raise ValueError(f"{svg_path.name}: SVG contains zero primitives")
    return primitives


def build_icons_from_lucide_source(lucide_source_dir: Path, assets_root: Path) -> dict[str, int]:
    """Compile assets/icons/lucide_paths.json and LICENSE-Lucide-ISC.txt from a Lucide tree."""
    icons_src = lucide_source_dir / "icons"
    license_src = lucide_source_dir / "LICENSE"
    if not icons_src.is_dir():
        raise FileNotFoundError(f"Lucide icons directory not found: {icons_src}")
    if not license_src.is_file():
        raise FileNotFoundError(f"Lucide LICENSE not found: {license_src}")

    alias_map: dict[str, str] = {}
    for meta_path in sorted(icons_src.glob("*.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        for alias in meta.get("aliases", []):
            alias_name = alias["name"] if isinstance(alias, dict) else str(alias)
            alias_map[alias_name] = meta_path.stem

    icons_payload: dict[str, dict[str, Any]] = {}
    for icon_name, category in CURATED_LUCIDE_ICONS:
        svg_path = icons_src / f"{icon_name}.svg"
        if not svg_path.is_file() and icon_name in alias_map:
            svg_path = icons_src / f"{alias_map[icon_name]}.svg"
        if not svg_path.is_file():
            raise FileNotFoundError(f"Could not resolve Lucide SVG for icon {icon_name!r}")
        icons_payload[icon_name] = {
            "category": category,
            "primitives": _parse_lucide_svg(svg_path),
        }

    manifest = {
        "schema_version": "1.0",
        "source": "lucide-static",
        "license": "ISC",
        "viewBox": [0, 0, 24, 24],
        "default_stroke_width": 2.0,
        "icons": icons_payload,
    }

    out_dir = assets_root / "icons"
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "lucide_paths.json"
    json_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    lic_path = out_dir / "LICENSE-Lucide-ISC.txt"
    shutil.copyfile(license_src, lic_path)

    return {
        "lucide_paths.json": json_path.stat().st_size,
        "LICENSE-Lucide-ISC.txt": lic_path.stat().st_size,
        "icon_count": len(icons_payload),
    }


def _validate_path_d(d: str) -> str | None:
    if not isinstance(d, str) or not d.strip():
        return "empty path d string"
    tokens = _SVG_PATH_TOKEN_RE.findall(d)
    if not tokens:
        return "path d has no tokens"
    idx = 0
    while idx < len(tokens):
        cmd = tokens[idx]
        if cmd not in _SVG_CMD_ARG_COUNTS:
            return f"unexpected path token {cmd!r}"
        idx += 1
        arity = _SVG_CMD_ARG_COUNTS[cmd]
        if arity == 0:
            continue
        arg_count = 0
        while idx < len(tokens) and tokens[idx] not in _SVG_CMD_ARG_COUNTS:
            val = float(tokens[idx])
            if not math.isfinite(val):
                return f"non-finite path coordinate {tokens[idx]!r}"
            arg_count += 1
            idx += 1
        if arg_count == 0 or arg_count % arity != 0:
            return (
                f"command {cmd!r} has invalid arg count {arg_count} (expected multiple of {arity})"
            )
    return None


def verify_icons(assets_root: Path) -> list[str]:
    """Verify assets/icons/lucide_paths.json (96 icons, closed 7-primitive schema) & ISC license."""
    errors: list[str] = []
    icons_dir = assets_root / "icons"
    json_path = icons_dir / "lucide_paths.json"
    lic_path = icons_dir / "LICENSE-Lucide-ISC.txt"

    if not lic_path.is_file() or lic_path.stat().st_size == 0:
        errors.append(f"Missing or empty license file: {lic_path}")
    else:
        lic_text = lic_path.read_text(encoding="utf-8", errors="replace")
        if "ISC License" not in lic_text:
            errors.append(f"{lic_path} does not contain 'ISC License'")

    if not json_path.is_file():
        errors.append(f"Missing icon manifest: {json_path}")
        return errors

    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f"Invalid JSON in {json_path}: {exc}")
        return errors

    if data.get("schema_version") != "1.0":
        errors.append(
            f"lucide_paths.json: expected schema_version '1.0', got {data.get('schema_version')!r}"
        )
    if data.get("source") != "lucide-static":
        errors.append(
            f"lucide_paths.json: expected source 'lucide-static', got {data.get('source')!r}"
        )
    if data.get("license") != "ISC":
        errors.append(f"lucide_paths.json: expected license 'ISC', got {data.get('license')!r}")
    if data.get("viewBox") != [0, 0, 24, 24]:
        errors.append(
            f"lucide_paths.json: expected viewBox [0, 0, 24, 24], got {data.get('viewBox')!r}"
        )
    if data.get("default_stroke_width") != 2.0:
        errors.append(
            f"lucide_paths.json: expected default_stroke_width 2.0, got {data.get('default_stroke_width')!r}"
        )

    icons = data.get("icons")
    if not isinstance(icons, dict):
        errors.append("lucide_paths.json: 'icons' must be a JSON object")
        return errors

    expected_set = set(EXPECTED_ICON_NAMES)
    actual_set = set(icons.keys())
    if len(icons) != 96:
        errors.append(f"lucide_paths.json: expected exact 96 icons, found {len(icons)}")
    missing = sorted(expected_set - actual_set)
    extra = sorted(actual_set - expected_set)
    if missing:
        errors.append(f"lucide_paths.json: missing required icons: {missing}")
    if extra:
        errors.append(f"lucide_paths.json: unexpected extra icons: {extra}")

    for name, entry in icons.items():
        if not isinstance(entry, dict):
            errors.append(f"icon {name!r}: entry must be an object")
            continue
        if not isinstance(entry.get("category"), str) or not entry["category"].strip():
            errors.append(f"icon {name!r}: missing category")
        primitives = entry.get("primitives")
        if not isinstance(primitives, list) or not primitives:
            errors.append(f"icon {name!r}: primitives must be a non-empty list")
            continue
        for idx, prim in enumerate(primitives):
            if not isinstance(prim, dict):
                errors.append(f"icon {name!r}[{idx}]: primitive must be an object")
                continue
            ptype = prim.get("type")
            if ptype not in VALID_ICON_PRIMITIVE_TYPES:
                errors.append(f"icon {name!r}[{idx}]: invalid primitive type {ptype!r}")
                continue
            if ptype == "path":
                err = _validate_path_d(prim.get("d", ""))
                if err:
                    errors.append(f"icon {name!r}[{idx}]: {err}")
            elif ptype == "circle":
                for k in ("cx", "cy", "r"):
                    if not isinstance(prim.get(k), (int, float)):
                        errors.append(f"icon {name!r}[{idx}]: circle missing numeric {k}")
            elif ptype == "ellipse":
                for k in ("cx", "cy", "rx", "ry"):
                    if not isinstance(prim.get(k), (int, float)):
                        errors.append(f"icon {name!r}[{idx}]: ellipse missing numeric {k}")
            elif ptype == "rect":
                for k in ("x", "y", "width", "height"):
                    if not isinstance(prim.get(k), (int, float)):
                        errors.append(f"icon {name!r}[{idx}]: rect missing numeric {k}")
            elif ptype == "line":
                for k in ("x1", "y1", "x2", "y2"):
                    if not isinstance(prim.get(k), (int, float)):
                        errors.append(f"icon {name!r}[{idx}]: line missing numeric {k}")
            elif ptype in ("polyline", "polygon"):
                pts = prim.get("points")
                if not isinstance(pts, list) or len(pts) < 2:
                    errors.append(f"icon {name!r}[{idx}]: {ptype} requires >= 2 points")

    return errors


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build or verify deterministic bundled studio assets."
    )
    parser.add_argument(
        "--assets-root",
        type=Path,
        default=DEFAULT_ASSETS_ROOT,
        help="Target assets directory (default: <repo>/assets).",
    )
    parser.add_argument(
        "--backgrounds",
        action="store_true",
        help="Build (or with --check, verify) the 12 themed ambient mood canvases (3 themes x 4 moods).",
    )
    parser.add_argument(
        "--sfx",
        action="store_true",
        help="Build (or with --check, verify) the 8 D-minor micro-SFX WAVs.",
    )
    parser.add_argument(
        "--icons",
        action="store_true",
        help="Verify bundled Lucide icons (or compile when --icons-from is provided).",
    )
    parser.add_argument(
        "--icons-from",
        type=Path,
        default=None,
        help="Optional path to a local Lucide repository checkout containing icons/ and LICENSE.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify existing assets on disk without modifying files (exit 0 on pass).",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Use fast lossless PNG compression (compress_level=1) for quicker test roundtrips.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON summary to stdout.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    assets_root = args.assets_root.resolve()

    select_all = not (args.backgrounds or args.sfx or args.icons or args.icons_from is not None)
    do_bg = select_all or args.backgrounds
    do_sfx = select_all or args.sfx
    do_icons = select_all or args.icons or args.icons_from is not None

    summary: dict[str, Any] = {
        "mode": "check" if args.check else "build",
        "assets_root": str(assets_root),
    }

    if args.check:
        errors: list[str] = []
        if do_bg:
            errors.extend(verify_backgrounds(assets_root))
        if do_sfx:
            errors.extend(verify_sfx(assets_root))
        if do_icons:
            errors.extend(verify_icons(assets_root))
        summary["passed"] = len(errors) == 0
        summary["errors"] = errors
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            if errors:
                for err in errors:
                    print(f"ERROR: {err}", file=sys.stderr)
            else:
                print(f"Tier 1 assets verified OK ({assets_root})")
        return 0 if not errors else 1

    if do_bg:
        summary["backgrounds"] = build_backgrounds(
            assets_root,
            optimize=not args.fast,
            compress_level=1 if args.fast else 9,
        )
    if do_sfx:
        summary["sfx"] = build_sfx(assets_root)
        summary["sfx_total_bytes"] = sum(summary["sfx"].values())
    if args.icons_from is not None:
        summary["icons"] = build_icons_from_lucide_source(args.icons_from.resolve(), assets_root)

    # Always run offline verification after build
    errors = []
    if do_bg:
        errors.extend(verify_backgrounds(assets_root))
    if do_sfx:
        errors.extend(verify_sfx(assets_root))
    if do_icons:
        errors.extend(verify_icons(assets_root))

    summary["passed"] = len(errors) == 0
    summary["errors"] = errors
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        if "backgrounds" in summary:
            bg_total = sum(summary["backgrounds"].values())
            print(f"Built {len(summary['backgrounds'])} backgrounds ({bg_total:,} bytes)")
        if "sfx" in summary:
            print(f"Built {len(summary['sfx'])} SFX WAVs ({summary['sfx_total_bytes']:,} bytes)")
        if "icons" in summary:
            print(
                f"Built {summary['icons']['icon_count']} Lucide icons "
                f"({summary['icons']['lucide_paths.json']:,} bytes)"
            )
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)

    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
