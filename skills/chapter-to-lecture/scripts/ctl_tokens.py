"""Bootstrap-safe stdlib helpers for V6 3-theme design tokens, photometry & vendor pack.

Top-level imports are strictly Python standard library so this module can be safely imported
by ``doctor.py`` (``--preflight`` / ``--full``), ``lint_scene.py``, ``lint_web_scene.py``
(``PostToolUse`` hook under ``uv run --no-project``), ``schemas.py``, ``lecture_kit.py``,
``render_assets.py``, and ``render_scene.py``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Locked V6 3-Theme Identity & Centralized Legacy Denylist (Single Source)
# ---------------------------------------------------------------------------

VALID_THEME_IDS: tuple[str, ...] = (
    "warm_chalkboard",
    "engineering_vellum",
    "editorial_broadsheet",
)
THEME_IDS: tuple[str, ...] = VALID_THEME_IDS
DEFAULT_THEME_ID: str = "warm_chalkboard"

CANONICAL_PLATE_ORDER: tuple[str, ...] = (
    "ref_world_campus",
    "ref_metaphor_object",
    "ref_human_cast",
    "ref_backdrop_texture",
)

# Wave-2 AI-slop anchor (require CIELAB ΔE76 >= 15.0 on theme negative accents)
CLAUDE_TERRACOTTA_HEX: str = "#C15F3C"

# Centralized denylist of permanently removed V4/V5 legacy dark-void presets, plate IDs & hexes.
# Constructed from segments so CI zero-regression greps never self-trigger on raw denylist tokens.
_LEGACY_PRESET_SEGMENTS: tuple[tuple[str, ...], ...] = (("obsidian", "isometric", "minimal"),)
_LEGACY_PLATE_SEGMENTS: tuple[tuple[str, ...], ...] = (
    ("ref", "world", "isometric"),
    ("ref", "human", "silhouette"),
)
REMOVED_LEGACY_PRESETS: frozenset[str] = frozenset("_".join(s) for s in _LEGACY_PRESET_SEGMENTS)
REMOVED_LEGACY_PLATE_IDS: frozenset[str] = frozenset("_".join(s) for s in _LEGACY_PLATE_SEGMENTS)
BANNED_OBSIDIAN_HEXES: frozenset[str] = frozenset(
    f"#{code}"
    for code in (
        "06090F",
        "030509",
        "0B111C",
        "04060A",
        "0D1117",
        "131924",
        "0B0F17",
        "161B22",
        "30363D",
        "05080E",
    )
)
BANNED_OBSIDIAN_ACCENT_HEXES: frozenset[str] = frozenset(
    f"#{code}" for code in ("58C4DD", "FFFF00")
)

REQUIRED_TOKEN_SECTIONS: tuple[str, ...] = (
    "schema_version",
    "surfaces",
    "palette",
    "typography",
    "safe_zones_1080p",
    "easings",
)

SAFE_ZONES_1080P: dict[str, Any] = {
    "width_px": 1920,
    "height_px": 1080,
    "safe_frame": {
        "x": 69,
        "y": 61,
        "w": 1782,
        "h": 864,
    },
    "caption_safe_y_px": 925,
}

STANDARD_EASINGS: dict[str, list[float]] = {
    "in_out_cubic": [0.65, 0.0, 0.35, 1.0],
    "out_cubic": [0.33, 1.0, 0.68, 1.0],
    "in_cubic": [0.32, 0.0, 0.67, 0.0],
    "out_expo": [0.16, 1.0, 0.3, 1.0],
    "out_back": [0.34, 1.35, 0.64, 1.0],
}

ALLOWED_VENDOR_LICENSES: frozenset[str] = frozenset({"MIT", "ISC"})
MAX_VENDOR_PACK_BYTES: int = 3 * 1024 * 1024  # 3.0 MiB hard ceiling
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

_SURFACE_CSS_VAR_MAP: tuple[tuple[str, str], ...] = (
    ("canvas_bg", "--ctl-bg-canvas"),
    ("canvas_center", "--ctl-bg-center"),
    ("canvas_edge", "--ctl-bg-edge"),
    ("surface", "--ctl-surface"),
    ("surface_elevated", "--ctl-surface-elevated"),
    ("surface_code", "--ctl-surface-code"),
    ("border", "--ctl-border"),
    ("border_soft", "--ctl-border-soft"),
    ("surface_code_border", "--ctl-border-code"),
    ("scrim", "--ctl-scrim"),
    ("dark_ink", "--ctl-dark-ink"),
    ("dark_ink_guard", "--ctl-dark-ink"),
    ("text_primary", "--ctl-text-primary"),
    ("code_ink", "--ctl-code-ink"),
    ("text_muted", "--ctl-text-muted"),
    ("text_on_accent", "--ctl-text-on-accent"),
    ("thumb_glow_center", "--ctl-thumb-glow-center"),
    ("thumb_glow_edge", "--ctl-thumb-glow-edge"),
    ("card_bg", "--ctl-card-bg"),
    ("card_bg_elevated", "--ctl-card-bg-elevated"),
    ("card_border", "--ctl-card-border"),
)

_ACCENT_CSS_VAR_MAP: tuple[tuple[str, str], ...] = (
    ("primary", "--ctl-accent-primary"),
    ("secondary", "--ctl-accent-secondary"),
    ("positive", "--ctl-accent-positive"),
    ("warning_ink", "--ctl-accent-warning"),
    ("warning_fill", "--ctl-accent-warning-fill"),
    ("negative", "--ctl-accent-negative"),
    ("tertiary", "--ctl-accent-tertiary"),
    ("orange", "--ctl-accent-orange"),
    ("pink", "--ctl-accent-pink"),
)

_SHORT_PALETTE_CSS_KEYS: tuple[str, ...] = (
    "BLUE",
    "YELLOW",
    "TEAL",
    "GREEN",
    "RED",
    "ORANGE",
    "GOLD",
    "PURPLE",
    "PINK",
    "WHITE",
    "GREY_A",
    "GREY_B",
    "GREY_C",
    "GREY_D",
    "GREY_E",
)

_SERIF_FONT_FAMILIES: frozenset[str] = frozenset({"Source Serif 4", "CMU Serif"})

_VELLUM_KW_RE = re.compile(
    r"\b(?:evals?|systems?|architecture|distributed|compilers?|kernels?|hardware|"
    r"databases?|devops|mlops|software\s+engineering|apis?|infrastructure|debugging|"
    r"backend|microservices?|kubernetes|operating\s+systems?|networking|code-heavy|"
    r"data-intensive|interpreters?)\b",
    re.IGNORECASE,
)
_BROADSHEET_KW_RE = re.compile(
    r"\b(?:economics?|finance|history|law|policy|strategy|business|management|"
    r"biology|medicine|philosophy|sociology|psychology|essays?|biography|design|"
    r"nonfiction|marketing|leadership|politics|culture|humanities)\b",
    re.IGNORECASE,
)
_MATH_THEORY_KW_RE = re.compile(
    r"\b(?:math|mathematics|calculus|linear\s+algebra|probability|statistics|"
    r"statistical|physics|quantum|deep\s+learning|machine\s+learning|neural|"
    r"algorithms?|theory|theorems?|proofs?|topology|optimization|information\s+theory)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Removed-Theme Exception & Guards
# ---------------------------------------------------------------------------


class ObsidianThemeRemovedError(ValueError):
    """Raised when a manifest, workspace, or CLI flag references removed legacy obsidian items."""


def _remediation_command(book_dir: str | Path | None = None) -> str:
    target = str(book_dir) if book_dir is not None else "<book_dir>"
    return (
        f"uv run python skills/chapter-to-lecture/scripts/visual_bible.py "
        f"--book-dir {target} --init-book --theme {DEFAULT_THEME_ID} --force"
    )


def check_not_removed_obsidian_theme(
    value: Any,
    *,
    source: str = "theme",
    book_dir: str | Path | None = None,
) -> None:
    """Raise ``ObsidianThemeRemovedError`` if ``value`` names a removed legacy preset."""
    if isinstance(value, str) and value.strip().lower() in REMOVED_LEGACY_PRESETS:
        valid_str = ", ".join(VALID_THEME_IDS)
        cmd = _remediation_command(book_dir)
        raise ObsidianThemeRemovedError(
            f"{source} specifies permanently removed legacy preset {value.strip()!r}. "
            f"Valid V6 themes are: {valid_str} (default: {DEFAULT_THEME_ID!r}). "
            f"Rebuild cleanly with: {cmd}"
        )


def check_not_removed_plate_id(
    plate_id: Any,
    *,
    book_dir: str | Path | None = None,
) -> None:
    """Raise ``ObsidianThemeRemovedError`` if ``plate_id`` names a removed legacy plate ID."""
    if isinstance(plate_id, str) and plate_id.strip() in REMOVED_LEGACY_PLATE_IDS:
        canonical = ", ".join(CANONICAL_PLATE_ORDER)
        cmd = _remediation_command(book_dir)
        raise ObsidianThemeRemovedError(
            f"Visual Bible references permanently removed legacy plate ID {plate_id.strip()!r}. "
            f"V6 canonical plates are: {canonical}. "
            f"Rebuild cleanly with: {cmd}"
        )


# ---------------------------------------------------------------------------
# Pure-Stdlib Photometry & Anti-Slop Math (WCAG 2.1, APCA-W3 0.0.98G-4g, CIELAB)
# ---------------------------------------------------------------------------


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    """Convert ``#RRGGBB`` hex color string to ``(r, g, b)`` integers in ``0..255``."""
    cleaned = hex_color.strip()
    if not _HEX_COLOR_RE.fullmatch(cleaned):
        raise ValueError(f"Expected #RRGGBB hex color, got {hex_color!r}")
    return (int(cleaned[1:3], 16), int(cleaned[3:5], 16), int(cleaned[5:7], 16))


def _srgb_channel_to_linear(channel_u8: int) -> float:
    s = channel_u8 / 255.0
    if s <= 0.04045:
        return s / 12.92
    return ((s + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    """Compute WCAG 2.1 linearized sRGB relative luminance ``Y`` in ``[0.0, 1.0]``."""
    r, g, b = hex_to_rgb(hex_color)
    return (
        0.2126 * _srgb_channel_to_linear(r)
        + 0.7152 * _srgb_channel_to_linear(g)
        + 0.0722 * _srgb_channel_to_linear(b)
    )


def rec709_gamma_luma(hex_color: str) -> float:
    """Compute gamma-encoded Rec.709 luma matching ``genmedia_assets._rec709_luma``."""
    r, g, b = hex_to_rgb(hex_color)
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def wcag_contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """Compute WCAG 2.1 contrast ratio ``[1.0, 21.0]`` between ``fg_hex`` and ``bg_hex``."""
    l1 = relative_luminance(fg_hex)
    l2 = relative_luminance(bg_hex)
    if l1 < l2:
        l1, l2 = l2, l1
    return (l1 + 0.05) / (l2 + 0.05)


wcag_contrast = wcag_contrast_ratio


def _apca_screen_luminance(hex_color: str) -> float:
    r, g, b = hex_to_rgb(hex_color)
    y = (
        0.2126729 * ((r / 255.0) ** 2.4)
        + 0.7151522 * ((g / 255.0) ** 2.4)
        + 0.0721750 * ((b / 255.0) ** 2.4)
    )
    return y if y >= 0.022 else y + (0.022 - y) ** 1.414


def apca_contrast_lc(fg_hex: str, bg_hex: str) -> float:
    """Compute signed APCA-W3 ``0.0.98G-4g`` lightness contrast ``Lc``.

    Positive ``Lc`` denotes dark text on light background; negative ``Lc`` denotes
    light text on dark background.
    """
    yt = _apca_screen_luminance(fg_hex)
    yb = _apca_screen_luminance(bg_hex)
    if abs(yb - yt) < 0.0005:
        return 0.0
    if yb > yt:
        sapc = (yb**0.56 - yt**0.57) * 1.14
        return 0.0 if sapc < 0.1 else (sapc - 0.027) * 100.0
    sapc = (yb**0.65 - yt**0.62) * 1.14
    return 0.0 if sapc > -0.1 else (sapc + 0.027) * 100.0


apca_lc = apca_contrast_lc


def _hex_to_cielab(hex_color: str) -> tuple[float, float, float]:
    r, g, b = hex_to_rgb(hex_color)
    rl = _srgb_channel_to_linear(r)
    gl = _srgb_channel_to_linear(g)
    bl = _srgb_channel_to_linear(b)
    x = (0.4124564 * rl + 0.3575761 * gl + 0.1804375 * bl) / 0.95047
    y = (0.2126729 * rl + 0.7151522 * gl + 0.0721750 * bl) / 1.00000
    z = (0.0193339 * rl + 0.1191920 * gl + 0.9503041 * bl) / 1.08883

    def _f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.008856 else 7.787 * t + 16.0 / 116.0

    fx, fy, fz = _f(x), _f(y), _f(z)
    return (116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz))


def cielab_delta_e76(hex_a: str, hex_b: str) -> float:
    """Compute CIE76 Euclidean ``ΔE`` color distance in D65 CIELAB space."""
    la, aa, ba = _hex_to_cielab(hex_a)
    lb, ab, bb = _hex_to_cielab(hex_b)
    return math.sqrt((la - lb) ** 2 + (aa - ab) ** 2 + (ba - bb) ** 2)


cielab_de76 = cielab_delta_e76


def _is_valid_hex(val: Any) -> bool:
    return isinstance(val, str) and bool(_HEX_COLOR_RE.fullmatch(val.strip()))


def validate_theme_photometry(theme_dict: Mapping[str, Any]) -> list[str]:
    """Run zero-dependency WCAG 2.1, APCA-W3, CIELAB ΔE76 & polarity coherence checks.

    Returns an empty list on full pass, or human-readable violation strings.
    """
    errors: list[str] = []

    theme_id = theme_dict.get("theme_id")
    if isinstance(theme_id, str) and theme_id.strip().lower() in REMOVED_LEGACY_PRESETS:
        errors.append(f"theme_id {theme_id!r} is permanently removed in V6")
    elif theme_id not in VALID_THEME_IDS:
        errors.append(f"theme_id {theme_id!r} not in {VALID_THEME_IDS}")

    polarity = theme_dict.get("polarity")
    compositing_mode = theme_dict.get("compositing_mode")
    if polarity not in ("dark_matte", "light_paper"):
        errors.append(f"invalid polarity {polarity!r}")
    if compositing_mode not in ("chalk_key", "multiply"):
        errors.append(f"invalid compositing_mode {compositing_mode!r}")

    surfaces = theme_dict.get("surfaces")
    accents = theme_dict.get("accents")
    syntax = theme_dict.get("syntax")
    typography = theme_dict.get("typography")
    baker = theme_dict.get("baker")
    postprod = theme_dict.get("postprod")
    sub_engines = theme_dict.get("sub_engines")

    for section_name, block in (
        ("surfaces", surfaces),
        ("accents", accents),
        ("syntax", syntax),
        ("typography", typography),
        ("baker", baker),
        ("postprod", postprod),
        ("sub_engines", sub_engines),
    ):
        if not isinstance(block, Mapping):
            errors.append(f"missing or invalid mapping section {section_name!r}")
    if errors:
        return errors

    assert isinstance(surfaces, Mapping)
    assert isinstance(accents, Mapping)
    assert isinstance(syntax, Mapping)
    assert isinstance(typography, Mapping)
    assert isinstance(baker, Mapping)
    assert isinstance(postprod, Mapping)
    assert isinstance(sub_engines, Mapping)

    # 1. Polarity, compositing & baker coherence
    if baker.get("compositing_mode") != compositing_mode:
        errors.append(
            f"baker.compositing_mode ({baker.get('compositing_mode')!r}) != "
            f"compositing_mode ({compositing_mode!r})"
        )
    if polarity == "dark_matte":
        if compositing_mode != "chalk_key":
            errors.append("dark_matte polarity requires compositing_mode == 'chalk_key'")
        if baker.get("white_point_normalize") is not False:
            errors.append("dark_matte polarity requires baker.white_point_normalize == False")
        p05_bounds = baker.get("black_floor_p05_bounds")
        if (
            not isinstance(p05_bounds, (list, tuple))
            or len(p05_bounds) != 2
            or float(p05_bounds[0]) >= float(p05_bounds[1])
        ):
            errors.append(
                f"dark_matte polarity requires valid 2-tuple baker.black_floor_p05_bounds, "
                f"got {p05_bounds!r}"
            )
    elif polarity == "light_paper":
        if compositing_mode != "multiply":
            errors.append("light_paper polarity requires compositing_mode == 'multiply'")
        if baker.get("white_point_normalize") is not True:
            errors.append("light_paper polarity requires baker.white_point_normalize == True")
        if baker.get("black_floor_p05_bounds") is not None:
            errors.append("light_paper polarity requires baker.black_floor_p05_bounds == None")
        if sub_engines.get("threejs_grid_blend") != "mix":
            errors.append("light_paper polarity requires sub_engines.threejs_grid_blend == 'mix'")

    # 2. Hard optical bloom ban across all 3 V6 themes (F4)
    if postprod.get("enable_bloom") is not False:
        errors.append("postprod.enable_bloom must be False across all V6 themes")
    if postprod.get("allow_optical_bloom") is not False:
        errors.append("postprod.allow_optical_bloom must be False across all V6 themes")

    # 3. Legacy obsidian hex ban & pure-black Typst inversion guard
    checked_hex_pairs: list[tuple[str, Any]] = [
        *((f"surfaces.{k}", v) for k, v in surfaces.items() if v is not None),
        *((f"accents.{k}", v) for k, v in accents.items() if v is not None),
        *((f"syntax.{k}", v) for k, v in syntax.items() if v is not None),
        ("baker.edge_matte_hex", baker.get("edge_matte_hex")),
        ("postprod.edge_dip_hex", postprod.get("edge_dip_hex")),
        ("sub_engines.threejs_bg_hex", sub_engines.get("threejs_bg_hex")),
        ("sub_engines.threejs_fog_hex", sub_engines.get("threejs_fog_hex")),
    ]
    for field_label, val in checked_hex_pairs:
        if not _is_valid_hex(val):
            errors.append(f"{field_label} must be #RRGGBB hex, got {val!r}")
            continue
        if str(val).strip().upper() in BANNED_OBSIDIAN_HEXES:
            errors.append(f"{field_label} uses banned legacy obsidian hex {val!r}")

    text_primary = str(surfaces.get("text_primary", "")).strip().upper()
    code_ink = str(surfaces.get("code_ink", "")).strip().upper()
    dark_ink_guard = str(surfaces.get("dark_ink_guard", "")).strip().upper()
    if text_primary == "#000000":
        errors.append("surfaces.text_primary must never be #000000 (Typst inversion guard)")
    if code_ink == "#000000":
        errors.append("surfaces.code_ink must never be #000000 (Typst inversion guard)")
    if dark_ink_guard != "#010101":
        errors.append(f"surfaces.dark_ink_guard must be '#010101', got {dark_ink_guard!r}")

    if errors:
        return errors

    core_surfaces: tuple[tuple[str, str], ...] = (
        ("canvas_bg", str(surfaces["canvas_bg"])),
        ("surface", str(surfaces["surface"])),
        ("surface_elevated", str(surfaces["surface_elevated"])),
    )

    # 4. Primary ink on core surfaces (WCAG >= 7.0:1, APCA >= +85 light / -85..-94.5 dark)
    for surf_name, surf_hex in core_surfaces:
        cr = wcag_contrast_ratio(text_primary, surf_hex)
        lc = apca_contrast_lc(text_primary, surf_hex)
        if cr < 7.0:
            errors.append(
                f"text_primary {text_primary} on {surf_name} {surf_hex}: WCAG {cr:.2f} < 7.0"
            )
        if polarity == "light_paper":
            if lc < 85.0:
                errors.append(
                    f"text_primary {text_primary} on {surf_name} {surf_hex}: APCA {lc:+.1f} < +85.0"
                )
        else:
            if lc > -85.0:
                errors.append(
                    f"text_primary {text_primary} on {surf_name} {surf_hex}: APCA {lc:+.1f} > -85.0"
                )
            if abs(lc) > 94.5:
                errors.append(
                    f"text_primary {text_primary} on {surf_name} {surf_hex}: "
                    f"|APCA| {abs(lc):.1f} > 94.5 halation ceiling"
                )

    # 5. Code ink & syntax tokens on surface_code
    surface_code = str(surfaces["surface_code"])
    code_is_dark = relative_luminance(surface_code) < 0.20
    code_cr = wcag_contrast_ratio(code_ink, surface_code)
    code_lc = apca_contrast_lc(code_ink, surface_code)
    if code_cr < 7.0:
        errors.append(
            f"code_ink {code_ink} on surface_code {surface_code}: WCAG {code_cr:.2f} < 7.0"
        )
    if code_is_dark:
        if code_lc > -85.0:
            errors.append(
                f"code_ink {code_ink} on dark surface_code {surface_code}: "
                f"APCA {code_lc:+.1f} > -85.0"
            )
        if abs(code_lc) > 94.5:
            errors.append(
                f"code_ink {code_ink} on dark surface_code {surface_code}: "
                f"|APCA| {abs(code_lc):.1f} > 94.5 halation ceiling"
            )
    else:
        if code_lc < 85.0:
            errors.append(
                f"code_ink {code_ink} on light surface_code {surface_code}: "
                f"APCA {code_lc:+.1f} < +85.0"
            )

    for diff_key in ("diff_add_bg", "diff_del_bg"):
        diff_bg = str(syntax[diff_key])
        d_cr = wcag_contrast_ratio(code_ink, diff_bg)
        d_lc = apca_contrast_lc(code_ink, diff_bg)
        if d_cr < 4.5 or abs(d_lc) < 60.0:
            errors.append(
                f"code_ink {code_ink} on syntax.{diff_key} {diff_bg}: "
                f"WCAG {d_cr:.2f} / APCA {d_lc:+.1f} below floor"
            )

    for syn_key in ("keyword", "function", "string", "number", "comment", "operator", "type_name"):
        syn_hex = str(syntax[syn_key])
        s_cr = wcag_contrast_ratio(syn_hex, surface_code)
        s_lc = apca_contrast_lc(syn_hex, surface_code)
        if s_cr < 4.5:
            errors.append(
                f"syntax.{syn_key} {syn_hex} on surface_code {surface_code}: WCAG {s_cr:.2f} < 4.5"
            )
        if code_is_dark:
            if s_lc > -60.0:
                errors.append(
                    f"syntax.{syn_key} {syn_hex} on dark surface_code {surface_code}: "
                    f"APCA {s_lc:+.1f} > -60.0"
                )
        else:
            if s_lc < 65.0:
                errors.append(
                    f"syntax.{syn_key} {syn_hex} on light surface_code {surface_code}: "
                    f"APCA {s_lc:+.1f} < +65.0"
                )

    # 6. Muted ink & all 8 ink accents on all 3 core surfaces
    ink_accent_pairs: list[tuple[str, str]] = [
        ("text_muted", str(surfaces["text_muted"])),
        *(
            (f"accents.{k}", str(accents[k]))
            for k in (
                "primary",
                "secondary",
                "positive",
                "warning_ink",
                "negative",
                "tertiary",
                "orange",
                "pink",
            )
        ),
    ]
    for tok_name, tok_hex in ink_accent_pairs:
        for surf_name, surf_hex in core_surfaces:
            cr = wcag_contrast_ratio(tok_hex, surf_hex)
            lc = apca_contrast_lc(tok_hex, surf_hex)
            if cr < 4.5:
                errors.append(
                    f"{tok_name} {tok_hex} on {surf_name} {surf_hex}: WCAG {cr:.2f} < 4.5"
                )
            if polarity == "light_paper":
                if lc < 65.0:
                    errors.append(
                        f"{tok_name} {tok_hex} on {surf_name} {surf_hex}: APCA {lc:+.1f} < +65.0"
                    )
            else:
                if lc > -60.0:
                    errors.append(
                        f"{tok_name} {tok_hex} on {surf_name} {surf_hex}: APCA {lc:+.1f} > -60.0"
                    )

    # 7. warning_fill & text_on_accent badge legibility
    warning_fill = str(accents["warning_fill"])
    text_on_accent = str(surfaces["text_on_accent"])
    wf_ink = text_primary if polarity == "light_paper" else text_on_accent
    wf_cr = wcag_contrast_ratio(wf_ink, warning_fill)
    wf_lc = apca_contrast_lc(wf_ink, warning_fill)
    if wf_cr < 4.5 or wf_lc < 65.0:
        errors.append(
            f"warning_fill {warning_fill} with {wf_ink}: "
            f"WCAG {wf_cr:.2f} (need >=4.5) / APCA {wf_lc:+.1f} (need >=+65.0)"
        )

    for badge_key in ("primary", "secondary", "positive", "warning_ink", "negative", "tertiary"):
        badge_bg = str(accents[badge_key])
        b_cr = wcag_contrast_ratio(text_on_accent, badge_bg)
        b_lc = apca_contrast_lc(text_on_accent, badge_bg)
        if b_cr < 4.5 or abs(b_lc) < 60.0:
            errors.append(
                f"text_on_accent {text_on_accent} on accents.{badge_key} {badge_bg}: "
                f"WCAG {b_cr:.2f} / APCA {b_lc:+.1f} below floor"
            )

    # 8. Anti-Wave-2 AI-Slop guards (CIELAB ΔE76 >= 15 vs #C15F3C, sharp radius, no italic kickers)
    neg_hex = str(accents["negative"])
    de_val = cielab_delta_e76(neg_hex, CLAUDE_TERRACOTTA_HEX)
    if de_val < 15.0:
        errors.append(
            f"accents.negative {neg_hex} too close to Wave-2 terracotta {CLAUDE_TERRACOTTA_HEX} "
            f"(CIELAB ΔE76={de_val:.2f} < 15.0)"
        )

    card_radius = sub_engines.get("card_radius_px", sub_engines.get("card_radius_max_px"))
    if not isinstance(card_radius, int) or not (0 <= card_radius <= 6):
        errors.append(f"sub_engines.card_radius_px must be int in 0..6, got {card_radius!r}")

    if typography.get("use_italic_kickers") is not False:
        errors.append("typography.use_italic_kickers must be False")

    return errors


verify_theme_dict_photometry = validate_theme_photometry


# ---------------------------------------------------------------------------
# Pure-Stdlib SFNT `fvar` Variable-Font Detector (Zero fontTools Dependency)
# ---------------------------------------------------------------------------


def _sfnt_offset_has_fvar(raw: bytes, offset: int) -> bool:
    if offset < 0 or offset + 12 > len(raw):
        return False
    _sfnt_version, num_tables, _sr, _es, _rs = struct.unpack_from(">IHHHH", raw, offset)
    dir_start = offset + 12
    for idx in range(num_tables):
        rec_off = dir_start + idx * 16
        if rec_off + 16 > len(raw):
            break
        if raw[rec_off : rec_off + 4] == b"fvar":
            return True
    return False


def ttf_has_fvar_table(font_path: Path | str) -> bool:
    """Return ``True`` if ``font_path`` contains an OpenType ``fvar`` variable-font table.

    Uses pure Python stdlib ``struct`` parsing (safe under ``uv run --no-project``).
    """
    path = Path(font_path)
    raw = path.read_bytes()
    if len(raw) < 12:
        raise ValueError(f"Font file too short to be valid SFNT: {path}")
    tag = raw[:4]
    if tag == b"ttcf":
        if len(raw) < 12:
            return False
        num_fonts = struct.unpack_from(">I", raw, 8)[0]
        for idx in range(num_fonts):
            off_pos = 12 + idx * 4
            if off_pos + 4 > len(raw):
                break
            font_off = struct.unpack_from(">I", raw, off_pos)[0]
            if _sfnt_offset_has_fvar(raw, font_off):
                return True
        return False
    if tag not in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1"):
        raise ValueError(f"Unsupported SFNT header {tag!r} in {path}")
    return _sfnt_offset_has_fvar(raw, 0)


# ---------------------------------------------------------------------------
# Path Resolution & 3-Theme Manifest Loaders
# ---------------------------------------------------------------------------


def _default_plugin_root() -> Path:
    for env_key in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            candidate = Path(env_val).expanduser().resolve()
            if candidate.is_dir():
                return candidate
    return Path(__file__).resolve().parents[3]


def resolve_skill_assets_dir(plugin_root: Path | None = None) -> Path:
    """Resolve ``<PLUGIN_ROOT>/skills/chapter-to-lecture/assets``."""
    root = plugin_root.expanduser().resolve() if plugin_root is not None else _default_plugin_root()
    return root / "skills" / "chapter-to-lecture" / "assets"


def resolve_themes_dir(plugin_root: Path | None = None) -> Path:
    """Resolve ``<PLUGIN_ROOT>/skills/chapter-to-lecture/assets/themes``."""
    return resolve_skill_assets_dir(plugin_root) / "themes"


def resolve_tokens_path(plugin_root: Path | None = None) -> Path:
    """Resolve ``<PLUGIN_ROOT>/skills/chapter-to-lecture/assets/ctl_tokens.json``."""
    return resolve_skill_assets_dir(plugin_root) / "ctl_tokens.json"


def resolve_vendor_dir(plugin_root: Path | None = None) -> Path:
    """Resolve ``<PLUGIN_ROOT>/skills/chapter-to-lecture/assets/vendor``."""
    return resolve_skill_assets_dir(plugin_root) / "vendor"


def _file_hex_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_json_sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _validate_theme_id_string(
    raw_id: str,
    *,
    source: str = "theme_id",
    book_dir: str | Path | None = None,
) -> str:
    cleaned = raw_id.strip()
    check_not_removed_obsidian_theme(cleaned, source=source, book_dir=book_dir)
    if cleaned not in VALID_THEME_IDS:
        valid_str = ", ".join(VALID_THEME_IDS)
        raise ValueError(f"Unsupported {source} {cleaned!r}. Expected one of: {valid_str}")
    return cleaned


def load_theme_dict(
    theme_id: str | None = None,
    *,
    plugin_root: Path | None = None,
) -> dict[str, Any]:
    """Load one of the 3 bundled V6 ``ThemeManifest`` JSONs as a plain dict."""
    resolved_id = (
        _validate_theme_id_string(theme_id, source="theme_id")
        if theme_id is not None and theme_id.strip()
        else DEFAULT_THEME_ID
    )
    theme_path = resolve_themes_dir(plugin_root) / f"{resolved_id}.json"
    if not theme_path.is_file():
        raise FileNotFoundError(f"Bundled theme manifest not found at {theme_path}")
    data = json.loads(theme_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"{theme_path} root must be a JSON object")
    if data.get("theme_id") != resolved_id:
        raise ValueError(f"{theme_path} theme_id={data.get('theme_id')!r} != {resolved_id!r}")
    return data


def _read_json_dict_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None


def resolve_theme_id(
    workspace_or_book_dir: Path | str | None = None,
    *,
    explicit_theme: str | None = None,
) -> str:
    """Resolve the active V6 theme ID using the locked pure-stdlib precedence chain:

      1. ``explicit_theme`` argument (if non-empty)
      2. ``<workspace>/project.json`` -> ``config.theme_id``
      3. ``<book_dir>/visual_bible.json`` -> ``aesthetic_preset``
      4. ``<book_dir>/book_memory.json`` -> ``theme_id``
      5. ``CTL_THEME`` environment variable (when set)
      6. ``DEFAULT_THEME_ID`` (``"warm_chalkboard"``)

    Raises ``ObsidianThemeRemovedError`` immediately if any consulted source references
    a removed legacy preset or removed plate ID.
    """
    if explicit_theme is not None and explicit_theme.strip():
        return _validate_theme_id_string(explicit_theme, source="explicit_theme")

    if workspace_or_book_dir is not None:
        raw_path = Path(workspace_or_book_dir).expanduser().resolve()
        ws_dir = raw_path.parent if raw_path.is_file() else raw_path

        project_data = _read_json_dict_if_exists(ws_dir / "project.json")
        book_dir_candidates: list[Path] = [ws_dir]
        if project_data is not None:
            cfg = project_data.get("config")
            if isinstance(cfg, Mapping):
                proj_theme = cfg.get("theme_id")
                if isinstance(proj_theme, str) and proj_theme.strip():
                    return _validate_theme_id_string(
                        proj_theme,
                        source="project.json config.theme_id",
                        book_dir=ws_dir.parent,
                    )
            bm_rel = project_data.get("book_memory_path")
            if isinstance(bm_rel, str) and bm_rel.strip():
                bm_candidate = (ws_dir / bm_rel).resolve().parent
                if bm_candidate not in book_dir_candidates:
                    book_dir_candidates.append(bm_candidate)
            if ws_dir.parent not in book_dir_candidates:
                book_dir_candidates.append(ws_dir.parent)
        else:
            # Also check parent when passed a chapter dir lacking project.json yet (e.g. 04_scenes)
            if (
                not (ws_dir / "visual_bible.json").is_file()
                and not (ws_dir / "book_memory.json").is_file()
                and ws_dir.parent not in book_dir_candidates
            ):
                book_dir_candidates.append(ws_dir.parent)

        # 3. visual_bible.json -> aesthetic_preset
        for bdir in book_dir_candidates:
            vb_data = _read_json_dict_if_exists(bdir / "visual_bible.json")
            if vb_data is None:
                continue
            ref_plates = vb_data.get("reference_plates")
            if isinstance(ref_plates, Mapping):
                for pid in ref_plates:
                    check_not_removed_plate_id(pid, book_dir=bdir)
            preset = vb_data.get("aesthetic_preset")
            if isinstance(preset, str) and preset.strip():
                return _validate_theme_id_string(
                    preset,
                    source=f"{bdir / 'visual_bible.json'} aesthetic_preset",
                    book_dir=bdir,
                )

        # 4. book_memory.json -> theme_id
        for bdir in book_dir_candidates:
            bm_data = _read_json_dict_if_exists(bdir / "book_memory.json")
            if bm_data is None:
                continue
            bm_theme = bm_data.get("theme_id")
            if isinstance(bm_theme, str) and bm_theme.strip():
                return _validate_theme_id_string(
                    bm_theme,
                    source=f"{bdir / 'book_memory.json'} theme_id",
                    book_dir=bdir,
                )

    env_theme = os.environ.get("CTL_THEME", "").strip()
    if env_theme:
        return _validate_theme_id_string(env_theme, source="CTL_THEME")

    return DEFAULT_THEME_ID


def resolve_theme_dict(
    workspace_or_book_dir: Path | str | None = None,
    *,
    explicit_theme: str | None = None,
    plugin_root: Path | None = None,
) -> dict[str, Any]:
    """Resolve and load the active V6 ``ThemeManifest`` dictionary."""
    theme_id = resolve_theme_id(workspace_or_book_dir, explicit_theme=explicit_theme)
    return load_theme_dict(theme_id, plugin_root=plugin_root)


def theme_sha256(
    theme_or_id: Mapping[str, Any] | str | None = None,
    *,
    plugin_root: Path | None = None,
) -> str:
    """Return canonical ``sha256:<64hex>`` over a ``ThemeManifest`` (excluding ``theme_sha256``)."""
    if isinstance(theme_or_id, Mapping):
        payload = {k: v for k, v in theme_or_id.items() if k != "theme_sha256"}
    else:
        loaded = load_theme_dict(theme_or_id, plugin_root=plugin_root)
        payload = {k: v for k, v in loaded.items() if k != "theme_sha256"}
    return _canonical_json_sha256(payload)


# ---------------------------------------------------------------------------
# Token Compilation (`ctl_tokens.json` v2.0), Hashing & Canonical `/tokens.css`
# ---------------------------------------------------------------------------


def _grey_ramp_for_theme(polarity: str, surfaces: Mapping[str, Any]) -> dict[str, str]:
    if polarity == "dark_matte":
        return {
            "GREY_A": "#E2DED3",
            "GREY_B": str(surfaces["text_muted"]),
            "GREY_C": "#85938B",
            "GREY_D": str(surfaces["border"]),
            "GREY_E": str(surfaces["surface"]),
        }
    return {
        "GREY_A": "#2D3744" if str(surfaces["text_primary"]).upper() == "#1A222D" else "#33302C",
        "GREY_B": str(surfaces["text_muted"]),
        "GREY_C": "#848C94" if str(surfaces["text_primary"]).upper() == "#1A222D" else "#8D867B",
        "GREY_D": str(surfaces["border"]),
        "GREY_E": str(surfaces["surface"]),
    }


def compile_tokens_dict(theme: Mapping[str, Any]) -> dict[str, Any]:
    """Compile a ``ThemeManifest`` dictionary into the canonical v2.0 ``ctl_tokens`` payload."""
    tid = _validate_theme_id_string(str(theme.get("theme_id", "")), source="theme.theme_id")
    polarity = str(theme["polarity"])
    compositing_mode = str(theme["compositing_mode"])
    surfaces_in = theme["surfaces"]
    accents_in = theme["accents"]
    syntax_in = theme["syntax"]
    typo_in = theme["typography"]
    sub_in = theme["sub_engines"]

    surfaces_out: dict[str, str] = {
        "canvas_bg": str(surfaces_in["canvas_bg"]),
        "canvas_center": str(surfaces_in["canvas_center"]),
        "canvas_edge": str(surfaces_in["canvas_edge"]),
        "surface": str(surfaces_in["surface"]),
        "surface_elevated": str(surfaces_in["surface_elevated"]),
        "surface_code": str(surfaces_in["surface_code"]),
        "surface_code_border": str(surfaces_in["surface_code_border"]),
        "border": str(surfaces_in["border"]),
        "border_soft": str(surfaces_in["border_soft"]),
        "scrim": str(surfaces_in["scrim"]),
        "text_primary": str(surfaces_in["text_primary"]),
        "code_ink": str(surfaces_in["code_ink"]),
        "text_muted": str(surfaces_in["text_muted"]),
        "text_on_accent": str(surfaces_in["text_on_accent"]),
        "dark_ink": str(surfaces_in.get("dark_ink_guard", "#010101")),
        "card_bg": str(surfaces_in["surface"]),
        "card_bg_elevated": str(surfaces_in["surface_elevated"]),
        "card_border": str(surfaces_in["border"]),
    }
    if surfaces_in.get("thumb_glow_center"):
        surfaces_out["thumb_glow_center"] = str(surfaces_in["thumb_glow_center"])
    if surfaces_in.get("thumb_glow_edge"):
        surfaces_out["thumb_glow_edge"] = str(surfaces_in["thumb_glow_edge"])

    accents_out: dict[str, str] = {
        "primary": str(accents_in["primary"]),
        "secondary": str(accents_in["secondary"]),
        "positive": str(accents_in["positive"]),
        "warning_ink": str(accents_in["warning_ink"]),
        "warning_fill": str(accents_in["warning_fill"]),
        "negative": str(accents_in["negative"]),
        "tertiary": str(accents_in["tertiary"]),
        "orange": str(accents_in["orange"]),
        "pink": str(accents_in["pink"]),
    }

    greys = _grey_ramp_for_theme(polarity, surfaces_in)
    palette_out: dict[str, str] = {
        "BLUE": accents_out["primary"],
        "YELLOW": accents_out["warning_ink"],
        "TEAL": accents_out["secondary"],
        "GREEN": accents_out["positive"],
        "RED": accents_out["negative"],
        "ORANGE": accents_out["orange"],
        "GOLD": accents_out["warning_fill"],
        "PURPLE": accents_out["tertiary"],
        "PINK": accents_out["pink"],
        "PRIMARY": accents_out["primary"],
        "SECONDARY": accents_out["secondary"],
        "POSITIVE": accents_out["positive"],
        "WARNING": accents_out["warning_ink"],
        "WARNING_FILL": accents_out["warning_fill"],
        "NEGATIVE": accents_out["negative"],
        "TERTIARY": accents_out["tertiary"],
        "WHITE": "#FFFFFF",
        "INK": surfaces_out["text_primary"],
        "MUTED": surfaces_out["text_muted"],
        "GREY_A": greys["GREY_A"],
        "GREY_B": greys["GREY_B"],
        "GREY_C": greys["GREY_C"],
        "GREY_D": greys["GREY_D"],
        "GREY_E": greys["GREY_E"],
        "TEXT_PRIMARY": surfaces_out["text_primary"],
        "TEXT_MUTED": surfaces_out["text_muted"],
        "TEXT_ON_ACCENT": surfaces_out["text_on_accent"],
        "CODE_INK": surfaces_out["code_ink"],
    }

    display_family = str(typo_in["display_serif"])
    serif_family = display_family if display_family in _SERIF_FONT_FAMILIES else "Source Serif 4"
    typography_out: dict[str, Any] = {
        "display": display_family,
        "serif": serif_family,
        "sans": str(typo_in["body_sans"]),
        "mono": str(typo_in["mono_css_family"]),
        "mono_ttf_family": str(typo_in["mono"]),
        "math_font": str(typo_in.get("math_font", "New Computer Modern Math")),
        "thumbnail_display": str(typo_in.get("thumbnail_display_font", "Inter")),
        "min_body_px_1080p": int(typo_in.get("min_body_px_1080p", 24)),
        "min_mono_px_1080p": int(typo_in.get("min_mono_px_1080p", 17)),
    }

    sub_engines_out: dict[str, Any] = {
        "card_chrome": str(sub_in["card_chrome"]),
        "canvas_texture": str(sub_in["canvas_texture"]),
        "code_polarity": str(sub_in["code_polarity"]),
        "card_radius_px": int(sub_in["card_radius_px"]),
        "d2_theme_id": int(sub_in["d2_theme_id"]),
        "d2_sketch": bool(sub_in["d2_sketch"]),
        "mpl_colormap_stops": [str(c) for c in sub_in["mpl_colormap_stops"]],
        "threejs_bg_hex": str(sub_in["threejs_bg_hex"]),
        "threejs_fog_hex": str(sub_in["threejs_fog_hex"]),
        "threejs_grid_blend": str(sub_in["threejs_grid_blend"]),
        "threejs_ambient_hex": str(sub_in["threejs_ambient_hex"]),
        "threejs_key_light_hex": str(sub_in["threejs_key_light_hex"]),
        "threejs_rim_light_hex": str(sub_in["threejs_rim_light_hex"]),
        "relight_ambient_floor": float(sub_in["relight_ambient_floor"]),
        "relight_light_hex": str(sub_in["relight_light_hex"]),
        "relight_specular": float(sub_in["relight_specular"]),
        "thumbnail_strategy": str(sub_in["thumbnail_strategy"]),
    }

    return {
        "schema_version": "2.0",
        "theme_id": tid,
        "display_name": str(theme.get("display_name", tid)),
        "polarity": polarity,
        "compositing_mode": compositing_mode,
        "theme_sha256": theme_sha256(theme),
        "surfaces": surfaces_out,
        "accents": accents_out,
        "palette": palette_out,
        "syntax": {str(k): str(v) for k, v in syntax_in.items()},
        "typography": typography_out,
        "sub_engines": sub_engines_out,
        "safe_zones_1080p": {
            "width_px": SAFE_ZONES_1080P["width_px"],
            "height_px": SAFE_ZONES_1080P["height_px"],
            "safe_frame": dict(SAFE_ZONES_1080P["safe_frame"]),
            "caption_safe_y_px": SAFE_ZONES_1080P["caption_safe_y_px"],
        },
        "easings": {k: list(v) for k, v in STANDARD_EASINGS.items()},
    }


def load_ctl_tokens(
    path: Path | None = None,
    *,
    theme_id: str | None = None,
    workspace: str | Path | None = None,
    plugin_root: Path | None = None,
) -> dict[str, Any]:
    """Load compiled v2.0 design tokens for a theme, workspace, or explicit ``ctl_tokens.json``."""
    if theme_id is not None or workspace is not None:
        theme = resolve_theme_dict(workspace, explicit_theme=theme_id, plugin_root=plugin_root)
        return compile_tokens_dict(theme)

    tokens_path = (
        path.expanduser().resolve() if path is not None else resolve_tokens_path(plugin_root)
    )
    if not tokens_path.is_file():
        raise FileNotFoundError(f"ctl_tokens.json not found at {tokens_path}")
    data = json.loads(tokens_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"{tokens_path} root must be a JSON object")
    missing = [key for key in REQUIRED_TOKEN_SECTIONS if key not in data]
    if missing:
        raise ValueError(f"{tokens_path} missing required sections: {', '.join(missing)}")
    return data


load_tokens = load_ctl_tokens


def tokens_sha256(
    path: Path | None = None,
    *,
    tokens_path: Path | None = None,
    theme_id: str | None = None,
    workspace: str | Path | None = None,
    plugin_root: Path | None = None,
) -> str:
    """Return canonical ``sha256:<64hex>`` digest for ``ctl_tokens.json`` or resolved theme."""
    if theme_id is not None or workspace is not None:
        compiled = load_ctl_tokens(theme_id=theme_id, workspace=workspace, plugin_root=plugin_root)
        return _canonical_json_sha256(compiled)

    chosen = tokens_path if tokens_path is not None else path
    resolved_path = (
        chosen.expanduser().resolve() if chosen is not None else resolve_tokens_path(plugin_root)
    )
    if not resolved_path.is_file():
        raise FileNotFoundError(f"ctl_tokens.json not found at {resolved_path}")
    return f"sha256:{_file_hex_sha256(resolved_path)}"


def _collect_hex_colors_from_mapping(data: Mapping[str, Any]) -> set[str]:
    colors: set[str] = set()
    for section in ("surfaces", "palette", "accents", "syntax"):
        block = data.get(section)
        if isinstance(block, Mapping):
            for val in block.values():
                if isinstance(val, str) and _HEX_COLOR_RE.fullmatch(val.strip()):
                    colors.add(val.strip().upper())
    sub = data.get("sub_engines")
    if isinstance(sub, Mapping):
        for val in sub.values():
            if isinstance(val, str) and _HEX_COLOR_RE.fullmatch(val.strip()):
                colors.add(val.strip().upper())
            elif isinstance(val, (list, tuple)):
                for item in val:
                    if isinstance(item, str) and _HEX_COLOR_RE.fullmatch(item.strip()):
                        colors.add(item.strip().upper())
    return colors


def all_token_hex_colors(
    tokens: Mapping[str, Any] | None = None,
    *,
    theme_id: str | None = None,
    include_all_themes: bool = False,
    plugin_root: Path | None = None,
) -> set[str]:
    """Return normalized uppercase ``#RRGGBB`` hex color set for one or all V6 themes."""
    if include_all_themes:
        combined: set[str] = set()
        for tid in VALID_THEME_IDS:
            compiled = compile_tokens_dict(load_theme_dict(tid, plugin_root=plugin_root))
            combined.update(_collect_hex_colors_from_mapping(compiled))
        return combined

    if tokens is not None:
        if "accents" in tokens and "palette" not in tokens and "sub_engines" in tokens:
            return _collect_hex_colors_from_mapping(compile_tokens_dict(tokens))
        return _collect_hex_colors_from_mapping(tokens)

    if theme_id is not None:
        compiled = compile_tokens_dict(load_theme_dict(theme_id, plugin_root=plugin_root))
        return _collect_hex_colors_from_mapping(compiled)

    return _collect_hex_colors_from_mapping(load_ctl_tokens(plugin_root=plugin_root))


def _fmt_css_float(val: float) -> str:
    fval = float(val)
    if fval.is_integer():
        return str(int(fval))
    return f"{fval:g}"


def render_css_variables(theme: Mapping[str, Any] | None = None) -> str:
    """Render deterministic ``:root { ... }`` CSS custom properties for any V6 theme.

    Accepts either a raw ``ThemeManifest`` dictionary or a compiled v2.0 ``ctl_tokens``
    dictionary, emitting every canonical F3 CSS custom property plus compatibility aliases.
    """
    if theme is None:
        data = load_ctl_tokens()
    elif "accents" in theme and "surfaces" in theme and "safe_zones_1080p" not in theme:
        data = compile_tokens_dict(theme)
    else:
        data = dict(theme)

    surfaces = data.get("surfaces")
    accents = data.get("accents")
    palette = data.get("palette")
    syntax = data.get("syntax")
    typography = data.get("typography")
    sub_engines = data.get("sub_engines")
    safe_zones = data.get("safe_zones_1080p")
    easings = data.get("easings")
    active_theme_id = data.get("theme_id", DEFAULT_THEME_ID)

    lines: list[str] = [
        f"/* Auto-generated V6 design tokens for theme: {active_theme_id} */",
        ":root {",
    ]

    emitted_vars: set[str] = set()

    def _emit(var_name: str, value: str) -> None:
        if var_name not in emitted_vars:
            lines.append(f"  {var_name}: {value};")
            emitted_vars.add(var_name)

    if isinstance(surfaces, Mapping):
        for key, css_var in _SURFACE_CSS_VAR_MAP:
            val = surfaces.get(key)
            if val is not None:
                _emit(css_var, str(val))
        # Ensure compatibility card aliases always emit even on custom surface dicts
        if "surface" in surfaces:
            _emit("--ctl-card-bg", str(surfaces["surface"]))
        if "surface_elevated" in surfaces:
            _emit("--ctl-card-bg-elevated", str(surfaces["surface_elevated"]))
        if "border" in surfaces:
            _emit("--ctl-card-border", str(surfaces["border"]))

    if isinstance(accents, Mapping):
        for key, css_var in _ACCENT_CSS_VAR_MAP:
            val = accents.get(key)
            if val is not None:
                _emit(css_var, str(val))

    if isinstance(palette, Mapping):
        for key in _SHORT_PALETTE_CSS_KEYS:
            if key in palette:
                slug = key.lower().replace("_", "-")
                _emit(f"--ctl-{slug}", str(palette[key]))
        for key, val in palette.items():
            slug = str(key).lower().replace("_", "-")
            _emit(f"--ctl-{slug}", str(val))

    if isinstance(syntax, Mapping):
        for key, val in syntax.items():
            slug = str(key).lower().replace("_", "-")
            _emit(f"--ctl-syntax-{slug}", str(val))

    if isinstance(typography, Mapping):
        display_font = typography.get("display") or typography.get("display_serif")
        serif_font = typography.get("serif")
        sans_font = typography.get("sans") or typography.get("body_sans")
        mono_font = typography.get("mono") or typography.get("mono_css_family")
        if display_font:
            generic = "serif" if str(display_font) in _SERIF_FONT_FAMILIES else "sans-serif"
            _emit("--ctl-font-display", f"'{display_font}', {generic}")
        if serif_font:
            _emit("--ctl-font-serif", f"'{serif_font}', serif")
        elif display_font:
            _emit("--ctl-font-serif", "'Source Serif 4', serif")
        if sans_font:
            _emit("--ctl-font-sans", f"'{sans_font}', sans-serif")
        if mono_font:
            _emit("--ctl-font-mono", f"'{mono_font}', monospace")
        if "min_body_px_1080p" in typography:
            _emit("--ctl-min-body-px", f"{int(typography['min_body_px_1080p'])}px")
        if "min_mono_px_1080p" in typography:
            _emit("--ctl-min-mono-px", f"{int(typography['min_mono_px_1080p'])}px")

    if isinstance(sub_engines, Mapping):
        radius_val = sub_engines.get("card_radius_px", 2)
        _emit("--ctl-card-radius", f"{int(radius_val)}px")

    if "polarity" in data:
        _emit("--ctl-polarity", str(data["polarity"]))
    if "compositing_mode" in data:
        _emit("--ctl-compositing-mode", str(data["compositing_mode"]))

    if isinstance(safe_zones, Mapping):
        safe_frame = safe_zones.get("safe_frame")
        if isinstance(safe_frame, Mapping):
            for axis in ("x", "y", "w", "h"):
                if axis in safe_frame:
                    _emit(f"--ctl-safe-{axis}", f"{int(safe_frame[axis])}px")
        if "caption_safe_y_px" in safe_zones:
            _emit("--ctl-caption-safe-y", f"{int(safe_zones['caption_safe_y_px'])}px")

    if isinstance(easings, Mapping):
        for name, bezier in easings.items():
            if isinstance(bezier, (list, tuple)) and len(bezier) == 4:
                slug = str(name).lower().replace("_", "-")
                coords = ", ".join(_fmt_css_float(float(v)) for v in bezier)
                _emit(f"--ctl-ease-{slug}", f"cubic-bezier({coords})")

    lines.append("}")
    lines.append("")
    lines.append('[data-polarity="light_paper"] .ctl-plate-art {')
    lines.append("  mix-blend-mode: multiply;")
    lines.append("}")
    lines.append('[data-polarity="dark_matte"] .ctl-plate-art {')
    lines.append("  mix-blend-mode: normal;")
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CP-0.5 Deterministic Domain-to-Theme Recommender ($0.00 Pure Stdlib)
# ---------------------------------------------------------------------------


def recommend_theme_for_domain(
    book_title: str = "",
    domain: str = "",
    keywords: Sequence[str] = (),
) -> tuple[str, str]:
    """Deterministically recommend one of the 3 locked V6 themes for CP-0.5 at ``$0.00``.

    Returns ``(theme_id, rationale)`` with ``warm_chalkboard`` as primary default for
    AI/ML theory, mathematics, statistics, physics, and ambiguous/empty inputs.
    """
    domain_norm = domain.strip().lower()
    joined_text = " ".join(
        part for part in (book_title, domain, *(str(k) for k in keywords)) if part
    )

    vellum_hits = len(_VELLUM_KW_RE.findall(joined_text))
    broadsheet_hits = len(_BROADSHEET_KW_RE.findall(joined_text))
    math_theory_hits = len(_MATH_THEORY_KW_RE.findall(joined_text))

    explicit_vellum_domains = {
        "systems",
        "databases",
        "compilers",
        "software_architecture",
        "software_engineering",
        "engineering",
    }
    explicit_broadsheet_domains = {
        "economics_finance",
        "history_law_humanities",
        "biology_chem",
        "economics",
        "business",
        "strategy",
        "history",
        "design",
        "humanities",
        "nonfiction",
    }
    explicit_chalk_domains = {"pure_math", "physics_ee", "math", "physics", "statistics"}

    # Rule 1: Systems, Databases, Compilers, Evals & Code-Heavy Engineering -> engineering_vellum
    if (
        domain_norm in explicit_vellum_domains
        or (domain_norm == "cs_ml_engineering" and vellum_hits >= 1)
        or (
            vellum_hits >= 2
            and domain_norm not in explicit_chalk_domains
            and domain_norm not in explicit_broadsheet_domains
        )
        or (not domain_norm and vellum_hits >= 1 and broadsheet_hits == 0 and math_theory_hits == 0)
    ):
        return (
            "engineering_vellum",
            (
                "Code-heavy systems/engineering signals favor Engineering Vellum "
                "(5mm drafting vellum, dark-inset code panels, and Rotring technical pen diagrams)."
            ),
        )

    # Rule 2: Economics, Business, Strategy, History, Design, General Nonfiction -> editorial_broadsheet
    if domain_norm in explicit_broadsheet_domains or (
        broadsheet_hits >= 1
        and vellum_hits == 0
        and domain_norm not in explicit_chalk_domains
        and domain_norm != "cs_ml_engineering"
    ):
        return (
            "editorial_broadsheet",
            (
                "Humanities, economics, strategy, or editorial nonfiction signals favor "
                "Editorial Broadsheet (warm archival cotton paper, Source Serif 4 & matte gouache)."
            ),
        )

    # Rule 3 (PRIMARY DEFAULT): AI/ML, Math, Stats, Physics, CS Theory, or default/tie
    return (
        DEFAULT_THEME_ID,
        (
            "Warm Chalkboard is the primary V6 default for AI/ML, mathematics, physics, "
            "CS theory, and seminar derivations (matte green-slate + powdery Hagoromo chalk)."
        ),
    )


# ---------------------------------------------------------------------------
# Offline MIT/ISC Vendor Pack Integrity Helpers
# ---------------------------------------------------------------------------


def load_vendor_manifest(vendor_dir: Path | None = None) -> dict[str, Any]:
    """Load and validate ``assets/vendor/manifest.json``."""
    vdir = vendor_dir.expanduser().resolve() if vendor_dir is not None else resolve_vendor_dir()
    manifest_path = vdir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Vendor manifest not found at {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"{manifest_path} root must be a JSON object")
    if not isinstance(data.get("files"), list) or not isinstance(data.get("libraries"), list):
        raise TypeError(f"{manifest_path} must contain 'libraries' and 'files' lists")
    return data


def vendor_sha256(vendor_dir: Path | None = None) -> str:
    """Return deterministic ``sha256:<64hex>`` over ``manifest.json`` and every listed vendor file."""
    vdir = vendor_dir.expanduser().resolve() if vendor_dir is not None else resolve_vendor_dir()
    manifest = load_vendor_manifest(vdir)
    manifest_path = vdir / "manifest.json"

    entries: dict[str, str] = {"manifest.json": _file_hex_sha256(manifest_path)}
    for item in manifest["files"]:
        if not isinstance(item, Mapping) or "path" not in item:
            raise ValueError(f"Invalid vendor manifest file entry: {item!r}")
        rel_path = str(item["path"])
        target = (vdir / rel_path).resolve()
        if not target.is_relative_to(vdir):
            raise ValueError(f"Vendor manifest path escapes vendor directory: {rel_path!r}")
        if not target.is_file():
            raise FileNotFoundError(f"Missing vendored file listed in manifest: {target}")
        entries[rel_path] = _file_hex_sha256(target)

    canonical = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"sha256:{hashlib.sha256(canonical).hexdigest()}"


def web_kit_sha256(vendor_dir: Path | None = None) -> str:
    """Return canonical ``sha256:<64hex>`` over ``assets/vendor/ctl/web_lecture_kit.js``."""
    vdir = vendor_dir.expanduser().resolve() if vendor_dir is not None else resolve_vendor_dir()
    kit_path = vdir / "ctl" / "web_lecture_kit.js"
    if not kit_path.is_file():
        raise FileNotFoundError(f"web_lecture_kit.js not found at {kit_path}")
    return f"sha256:{_file_hex_sha256(kit_path)}"


def verify_vendor_manifest(
    vendor_dir: Path | None = None,
    *,
    max_total_bytes: int = MAX_VENDOR_PACK_BYTES,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify every file, SHA-256 digest, OSI license, LICENSE.txt, and total size cap.

    Returns ``(ok, issues, stats)``.
    """
    vdir = vendor_dir.expanduser().resolve() if vendor_dir is not None else resolve_vendor_dir()
    issues: list[str] = []
    stats: dict[str, Any] = {
        "vendor_dir": str(vdir),
        "library_count": 0,
        "file_count": 0,
        "total_bytes": 0,
    }

    manifest_path = vdir / "manifest.json"
    if not manifest_path.is_file():
        issues.append(f"missing vendor manifest at {manifest_path}")
        return False, issues, stats

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        issues.append(f"invalid vendor manifest.json ({exc})")
        return False, issues, stats

    if not isinstance(manifest, dict):
        issues.append("vendor manifest.json root must be a JSON object")
        return False, issues, stats

    libraries = manifest.get("libraries")
    files = manifest.get("files")
    if not isinstance(libraries, list) or not libraries:
        issues.append("vendor manifest.json missing non-empty 'libraries' list")
    if not isinstance(files, list) or not files:
        issues.append("vendor manifest.json missing non-empty 'files' list")
    if issues:
        return False, issues, stats

    assert isinstance(libraries, list) and isinstance(files, list)
    stats["library_count"] = len(libraries)

    seen_paths: set[str] = set()
    total_bytes = manifest_path.stat().st_size

    # Verify library-level metadata & LICENSE.txt presence
    for lib in libraries:
        if not isinstance(lib, Mapping):
            issues.append(f"invalid library entry in manifest.json: {lib!r}")
            continue
        lib_id = str(lib.get("id") or lib.get("package") or "unknown")
        if "gsap" in lib_id.lower() or "gsap" in str(lib.get("package", "")).lower():
            issues.append(f"forbidden non-OSI library detected: {lib_id}")
        lic = str(lib.get("license", ""))
        if lic not in ALLOWED_VENDOR_LICENSES:
            issues.append(
                f"vendor library {lib_id} license {lic!r} not in {sorted(ALLOWED_VENDOR_LICENSES)}"
            )
        lic_file = lib.get("license_file")
        if not isinstance(lic_file, str) or not lic_file:
            issues.append(f"vendor library {lib_id} missing 'license_file'")
        else:
            lic_path = (vdir / lic_file).resolve()
            if not lic_path.is_relative_to(vdir) or not lic_path.is_file():
                issues.append(f"missing vendor license file {lic_file}")
            elif lic_path.stat().st_size == 0:
                issues.append(f"empty vendor license file {lic_file}")

    # Verify every file entry's path, OSI license, size, and SHA-256 digest
    for entry in files:
        if not isinstance(entry, Mapping):
            issues.append(f"invalid file entry in manifest.json: {entry!r}")
            continue
        rel_path = str(entry.get("path", ""))
        if not rel_path:
            issues.append("vendor file entry missing 'path'")
            continue
        if "gsap" in rel_path.lower():
            issues.append(f"forbidden non-OSI vendor path: {rel_path}")
        if rel_path in seen_paths:
            issues.append(f"duplicate vendor manifest path: {rel_path}")
            continue
        seen_paths.add(rel_path)

        lic = str(entry.get("license", ""))
        if lic not in ALLOWED_VENDOR_LICENSES:
            issues.append(
                f"vendor file {rel_path} license {lic!r} not in {sorted(ALLOWED_VENDOR_LICENSES)}"
            )

        target = (vdir / rel_path).resolve()
        if not target.is_relative_to(vdir):
            issues.append(f"vendor file path escapes vendor root: {rel_path}")
            continue
        if not target.is_file():
            issues.append(f"missing vendor file {rel_path}")
            continue

        actual_bytes = target.stat().st_size
        if actual_bytes == 0:
            issues.append(f"empty vendor file {rel_path}")
            continue
        total_bytes += actual_bytes

        expected_bytes = entry.get("bytes")
        if not isinstance(expected_bytes, int) or expected_bytes != actual_bytes:
            issues.append(
                f"vendor file {rel_path} size {actual_bytes} != manifest {expected_bytes}"
            )

        expected_sha_raw = str(entry.get("sha256", "")).strip().lower()
        expected_sha = expected_sha_raw.removeprefix("sha256:")
        if not _HEX64_RE.fullmatch(expected_sha):
            issues.append(f"vendor file {rel_path} has malformed sha256 {expected_sha_raw!r}")
        else:
            actual_sha = _file_hex_sha256(target)
            if actual_sha != expected_sha:
                issues.append(
                    f"vendor file {rel_path} SHA-256 mismatch "
                    f"(actual={actual_sha[:12]}.. != expected={expected_sha[:12]}..)"
                )

    # Verify required first-party runtime is present in manifest
    if "ctl/web_lecture_kit.js" not in seen_paths:
        issues.append("vendor manifest missing ctl/web_lecture_kit.js")

    # Scan vendor directory on disk for untracked/forbidden files (e.g. gsap or non-.woff2 KaTeX fonts)
    if vdir.is_dir():
        for disk_file in sorted(vdir.rglob("*")):
            if not disk_file.is_file():
                continue
            rel_posix = disk_file.relative_to(vdir).as_posix()
            if rel_posix == "manifest.json":
                continue
            if "gsap" in rel_posix.lower():
                issues.append(f"forbidden GSAP file on disk: {rel_posix}")
            if rel_posix.startswith("katex/fonts/") and not rel_posix.endswith(".woff2"):
                issues.append(f"non-.woff2 KaTeX font bundled: {rel_posix}")
            if rel_posix not in seen_paths:
                issues.append(f"unlisted file in vendor directory: {rel_posix}")

    stats["file_count"] = len(seen_paths)
    stats["total_bytes"] = total_bytes
    if total_bytes > max_total_bytes:
        issues.append(
            f"vendor pack size {total_bytes} B ({total_bytes / (1024 * 1024):.2f} MiB) "
            f"exceeds cap {max_total_bytes} B"
        )

    return len(issues) == 0, issues, stats


__all__ = [
    "ALLOWED_VENDOR_LICENSES",
    "BANNED_OBSIDIAN_ACCENT_HEXES",
    "BANNED_OBSIDIAN_HEXES",
    "CANONICAL_PLATE_ORDER",
    "CLAUDE_TERRACOTTA_HEX",
    "DEFAULT_THEME_ID",
    "MAX_VENDOR_PACK_BYTES",
    "REMOVED_LEGACY_PLATE_IDS",
    "REMOVED_LEGACY_PRESETS",
    "REQUIRED_TOKEN_SECTIONS",
    "SAFE_ZONES_1080P",
    "STANDARD_EASINGS",
    "THEME_IDS",
    "VALID_THEME_IDS",
    "ObsidianThemeRemovedError",
    "all_token_hex_colors",
    "apca_contrast_lc",
    "apca_lc",
    "check_not_removed_obsidian_theme",
    "check_not_removed_plate_id",
    "cielab_de76",
    "cielab_delta_e76",
    "compile_tokens_dict",
    "hex_to_rgb",
    "load_ctl_tokens",
    "load_theme_dict",
    "load_tokens",
    "load_vendor_manifest",
    "rec709_gamma_luma",
    "recommend_theme_for_domain",
    "relative_luminance",
    "render_css_variables",
    "resolve_skill_assets_dir",
    "resolve_theme_dict",
    "resolve_theme_id",
    "resolve_themes_dir",
    "resolve_tokens_path",
    "resolve_vendor_dir",
    "theme_sha256",
    "tokens_sha256",
    "ttf_has_fvar_table",
    "validate_theme_photometry",
    "vendor_sha256",
    "verify_theme_dict_photometry",
    "verify_vendor_manifest",
    "wcag_contrast",
    "wcag_contrast_ratio",
    "web_kit_sha256",
]
