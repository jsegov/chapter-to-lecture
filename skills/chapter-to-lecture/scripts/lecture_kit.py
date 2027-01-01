"""TeX-free ManimCE v0.22.1 helper runtime for ``chapter-to-lecture`` scenes (V6 3-Theme Engine).

Provides:
  1. Dynamic 3-theme hydration (``warm_chalkboard``, ``engineering_vellum``,
     ``editorial_broadsheet``) via ``apply_theme()``, ``active_theme()``,
     ``theme_tokens()``, live ``_C`` / ``PALETTE`` namespaces, ``DARK_INK_GUARD``
     (``#010101``), themed ambient canvas resolvers, bundled static ``.ttf`` font
     registration, ``ProseText``, ``MonoText``, and ``SafeTypstProse``.
  2. ``SafeZone`` geometry constants, ``fit_in_zone()`` legibility floor check,
     and ``StageManager`` (with ``_ctl_is_backdrop`` exemption).
  3. TeX-free wrappers covering all 10 hidden TeX classes in ManimCE v0.22.1:
     ``Formula`` (``tex2typst`` + ``MathTypst``), ``morph_formula``,
     ``SafeDecimal``/``SafeInteger``, ``SafeNumberLine``, ``SafeAxes``,
     ``SafeVariable``, ``SafeMatrix``, ``SafeBraceLabel``, ``SafeBarChart``,
     ``SafeSampleSpace``, ``SafeTitle``, ``SafeBullets``, ``SafeLabeledDot``,
     and ``SafeGraph``.
  4. ``AnchorOverlayCard(ImageMobject)`` with exact 4-corner affine projection,
     ``BICUBIC``-only resampling guard, dual-mode ``multiply`` / ``chalk_key``
     compositing, ``card_group``, and ``swap_cards``.
  5. Pure-Manim ``SafeIcon`` (96 bundled ISC Lucide ``VMobject`` stroke icons,
     zero ``SVGMobject``), theme-native ``CinemaKit`` components (``StageGlow``,
     ``GlassCard``, ``MetricStatCard``, ``CalloutBanner``, HUD-pinned
     ``HeaderBar``, ``EditorialFrame`` with multi-layer ``overlay_layer``,
     unboxed ``ParallaxDiorama``), and kinetic helpers (``Ease``, ``enter``,
     ``exit_mob``, ``stagger_enter``).
  6. ``AudioTimeline`` (with ``words[]`` syllable sync) and
     ``LectureScene(MovingCameraScene)`` with theme-native Ambient Canvas setup,
     frame-quantized sync (``actual_beat_offsets.json``), ``pin_to_hud``,
     ``swap_header``, ``hide_header``, ``load_editorial_frame``,
     ``load_diorama``, ``mount_video_slot`` (with ``FULL_BLEED`` &
     ``bezel=False``), impact-apex ``sfx`` (``sfx_events.json``), and
     plane-aware programmatic bounding-box QA (``geometry_report.json``).
"""

from __future__ import annotations

import contextlib
import copy
import difflib
import json
import math
import os
import re
import sys
import textwrap
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Self

import manimpango
import numpy as np
from manim import (
    DOWN,
    LEFT,
    ORIGIN,
    RIGHT,
    UP,
    UR,
    Animation,
    AnimationGroup,
    Arrow,
    Axes,
    BarChart,
    Brace,
    CapStyleType,
    Circle,
    Circumscribe,
    CurvedArrow,
    DecimalNumber,
    Dot,
    FadeIn,
    FadeOut,
    FadeTransform,
    Graph,
    Group,
    ImageMobject,
    LaggedStart,
    Line,
    LineJointType,
    MathTex,
    MathTypst,
    Mobject,
    MovingCameraScene,
    NumberLine,
    Polygon,
    Rectangle,
    ReplacementTransform,
    RoundedRectangle,
    SampleSpace,
    Succession,
    Text,
    TransformMatchingShapes,
    TransformMatchingTex,
    Typst,
    UpdateFromAlphaFunc,
    ValueTracker,
    VGroup,
    VMobject,
    Wait,
    config,
    linear,
)
from manim.constants import RESAMPLING_ALGORITHMS
from PIL import Image

try:
    import ctl_tokens
except ImportError:  # pragma: no cover - fallback when imported without scripts/ on sys.path
    _scripts_dir = str(Path(__file__).resolve().parent)
    if _scripts_dir not in sys.path:
        sys.path.insert(0, _scripts_dir)
    import ctl_tokens

try:
    from schemas import save_json_atomic
except ImportError:
    from pathlib import Path as _Path

    def save_json_atomic(path: str | _Path, data: Any, *, indent: int = 2) -> _Path:
        target = _Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.tmp.{os.getpid()}")
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, indent=indent, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        return target


# ---------------------------------------------------------------------------
# 1.1 Dynamic V6 3-Theme Hydration, Live _C Palette & Bundled Typography
# ---------------------------------------------------------------------------

ObsidianThemeRemovedError = ctl_tokens.ObsidianThemeRemovedError

DARK_INK: str = "#010101"
DARK_INK_GUARD: str = "#010101"
WHITE: str = "#FFFFFF"

CTL_PLANES: tuple[str, ...] = ("backdrop", "diorama", "scrim", "content", "hud")

PARALLAX_REGISTERED_SHIFT: float = -0.045
PARALLAX_REGISTERED_ZOOM: float = 0.035
PARALLAX_SPATIAL_SHIFT: float = -0.14
PARALLAX_SPATIAL_ZOOM: float = 0.08
PARALLAX_HUD_SHIFT: float = -0.16

AMBIENT_MOOD_NAMES: tuple[str, ...] = ("curiosity", "build", "derivation", "resolution")
AMBIENT_MOOD_FILES: dict[str, str] = {}

SFX_CUE_NAMES: frozenset[str] = frozenset(
    {
        "whoosh_in",
        "whoosh_out",
        "tick_soft",
        "pop_reveal",
        "bloom_formula",
        "chime_ponder",
        "thud_alert",
        "lock_click",
    }
)
_SFX_PRIORITY_CUES: frozenset[str] = frozenset({"chime_ponder", "bloom_formula", "thud_alert"})
_SFX_SWELL_CUES: frozenset[str] = frozenset({"whoosh_in", "whoosh_out", "bloom_formula"})
_SFX_IMPACT_CUES: frozenset[str] = frozenset(
    {"thud_alert", "lock_click", "pop_reveal", "tick_soft"}
)
SFX_SWELL_LEAD_S: float = -0.08
SFX_REFRACTORY_S: float = 0.450

# Dynamically hydrated module-level theme globals (initialized by apply_theme() below)
_ACTIVE_THEME: dict[str, Any] = {}
_ACTIVE_TOKENS: dict[str, Any] = {}

CANVAS_BG: str = "#19231F"
CANVAS_CENTER: str = "#202D28"
CANVAS_EDGE: str = "#121A17"
SURFACE_BG: str = "#202D28"
SURFACE_ELEVATED: str = "#25342E"
SURFACE_CODE: str = "#131B18"
SCRIM_BG: str = "#111815"
DIM_SCRIM_BG: str = "#111815"
CARD_BG: str = "#202D28"
CARD_BG_ELEVATED: str = "#25342E"
CARD_BORDER: str = "#465C52"
BORDER_SOFT: str = "#34463E"
TEXT_PRIMARY: str = "#F2EDE2"
TEXT_MUTED: str = "#BCC2B7"
TEXT_ON_ACCENT: str = "#19231F"
CODE_INK: str = "#F0EBE0"
INK: str = "#F2EDE2"

BLUE_C: str = "#93D2EC"
YELLOW_C: str = "#F2CF6D"
TEAL_C: str = "#7AD8C5"
GREEN_C: str = "#8DD4A0"
RED_C: str = "#FAA99B"
ORANGE_C: str = "#F5B878"
GOLD_C: str = "#F2CF6D"
PURPLE_C: str = "#CBB3EB"
PINK_C: str = "#EFA9CE"
PRIMARY_C: str = "#93D2EC"
SECONDARY_C: str = "#7AD8C5"
POSITIVE_C: str = "#8DD4A0"
WARNING_C: str = "#F2CF6D"
WARNING_FILL_C: str = "#F2CF6D"
NEGATIVE_C: str = "#FAA99B"
TERTIARY_C: str = "#CBB3EB"
GREY_A: str = "#E2DED3"
GREY_B: str = "#BCC2B7"
GREY_C: str = "#85938B"
GREY_D: str = "#465C52"
GREY_E: str = "#202D28"

PALETTE: dict[str, str] = {}


class _C:
    """Live theme-hydrated semantic & slot color namespace updated in-place by ``apply_theme()``."""

    BLACK = CANVAS_BG
    CANVAS_BG = CANVAS_BG
    CANVAS_CENTER = CANVAS_CENTER
    CANVAS_EDGE = CANVAS_EDGE
    SURFACE = SURFACE_BG
    SURFACE_ELEVATED = SURFACE_ELEVATED
    SURFACE_CODE = SURFACE_CODE
    SCRIM_BG = SCRIM_BG
    SCRIM = SCRIM_BG
    CARD_BG = CARD_BG
    CARD_BG_ELEVATED = CARD_BG_ELEVATED
    CARD_BORDER = CARD_BORDER
    BORDER = CARD_BORDER
    BORDER_SOFT = BORDER_SOFT
    DARK_INK = DARK_INK
    DARK_INK_GUARD = DARK_INK_GUARD
    INK = TEXT_PRIMARY
    TEXT = TEXT_PRIMARY
    TEXT_PRIMARY = TEXT_PRIMARY
    MUTED = TEXT_MUTED
    TEXT_MUTED = TEXT_MUTED
    TEXT_ON_ACCENT = TEXT_ON_ACCENT
    CODE_INK = CODE_INK
    PRIMARY = PRIMARY_C
    SECONDARY = SECONDARY_C
    POSITIVE = POSITIVE_C
    WARNING = WARNING_C
    WARNING_INK = WARNING_C
    WARNING_FILL = WARNING_FILL_C
    NEGATIVE = NEGATIVE_C
    TERTIARY = TERTIARY_C
    BLUE = BLUE_C
    YELLOW = YELLOW_C
    TEAL = TEAL_C
    GREEN = GREEN_C
    RED = RED_C
    ORANGE = ORANGE_C
    GOLD = GOLD_C
    PURPLE = PURPLE_C
    PINK = PINK_C
    WHITE = WHITE
    GREY_A = GREY_A
    GREY_B = GREY_B
    GREY_C = GREY_C
    GREY_D = GREY_D
    GREY_E = GREY_E


def _blend_hex(hex_a: str, hex_b: str, weight_b: float) -> str:
    ra, ga, ba = ctl_tokens.hex_to_rgb(hex_a)
    rb, gb, bb = ctl_tokens.hex_to_rgb(hex_b)
    w = max(0.0, min(1.0, float(weight_b)))
    r = round(ra * (1.0 - w) + rb * w)
    g = round(ga * (1.0 - w) + gb * w)
    b = round(ba * (1.0 - w) + bb * w)
    return f"#{r:02X}{g:02X}{b:02X}"


def resolve_ambient_backdrop_filename(
    theme_id: str | None = None,
    mood: str = "curiosity",
) -> str:
    """Return canonical ``<theme_id>_<mood>.png`` filename for a V6 theme & mood."""
    tid = theme_id or str(_ACTIVE_THEME.get("theme_id") or ctl_tokens.DEFAULT_THEME_ID)
    ctl_tokens.check_not_removed_obsidian_theme(tid, source="theme_id")
    if tid not in ctl_tokens.VALID_THEME_IDS:
        raise ValueError(
            f"Unsupported theme_id {tid!r}; expected one of {ctl_tokens.VALID_THEME_IDS}"
        )
    mood_key = mood.strip().lower()
    if mood_key not in AMBIENT_MOOD_NAMES:
        raise ValueError(f"Unsupported mood {mood!r}; expected one of {AMBIENT_MOOD_NAMES}")
    return f"{tid}_{mood_key}.png"


def active_theme() -> dict[str, Any]:
    """Return a copy of the currently active V6 ``ThemeManifest`` dictionary."""
    if not _ACTIVE_THEME:
        apply_theme(os.environ.get("CTL_THEME") or ctl_tokens.DEFAULT_THEME_ID)
    return copy.deepcopy(_ACTIVE_THEME)


def theme_tokens() -> dict[str, Any]:
    """Return a copy of the compiled v2.0 ``ctl_tokens`` dictionary for the active V6 theme."""
    if not _ACTIVE_TOKENS:
        apply_theme(os.environ.get("CTL_THEME") or ctl_tokens.DEFAULT_THEME_ID)
    return copy.deepcopy(_ACTIVE_TOKENS)


def apply_theme(
    theme_or_id: str | Mapping[str, Any] | None = None,
    *,
    workspace: str | Path | None = None,
) -> dict[str, Any]:
    """Hydrate module globals, ``_C``, ``PALETTE``, ``AMBIENT_MOOD_FILES`` & ``config.background_color``."""
    global _ACTIVE_THEME, _ACTIVE_TOKENS
    global CANVAS_BG, CANVAS_CENTER, CANVAS_EDGE, SURFACE_BG, SURFACE_ELEVATED, SURFACE_CODE
    global SCRIM_BG, DIM_SCRIM_BG, CARD_BG, CARD_BG_ELEVATED, CARD_BORDER, BORDER_SOFT
    global TEXT_PRIMARY, TEXT_MUTED, TEXT_ON_ACCENT, CODE_INK, INK
    global BLUE_C, YELLOW_C, TEAL_C, GREEN_C, RED_C, ORANGE_C, GOLD_C, PURPLE_C, PINK_C
    global PRIMARY_C, SECONDARY_C, POSITIVE_C, WARNING_C, WARNING_FILL_C, NEGATIVE_C, TERTIARY_C
    global GREY_A, GREY_B, GREY_C, GREY_D, GREY_E

    if isinstance(theme_or_id, Mapping):
        ctl_tokens.check_not_removed_obsidian_theme(
            theme_or_id.get("theme_id"),
            source="apply_theme",
        )
        theme_dict = copy.deepcopy(dict(theme_or_id))
    else:
        explicit = (
            theme_or_id.strip() if isinstance(theme_or_id, str) and theme_or_id.strip() else None
        )
        theme_dict = ctl_tokens.resolve_theme_dict(workspace, explicit_theme=explicit)

    compiled = ctl_tokens.compile_tokens_dict(theme_dict)
    _ACTIVE_THEME = theme_dict
    _ACTIVE_TOKENS = compiled

    surf = compiled["surfaces"]
    acc = compiled["accents"]
    pal = compiled["palette"]
    tid = str(compiled["theme_id"])
    polarity = str(compiled["polarity"])

    CANVAS_BG = str(surf["canvas_bg"])
    CANVAS_CENTER = str(surf["canvas_center"])
    CANVAS_EDGE = str(surf["canvas_edge"])
    SURFACE_BG = str(surf["surface"])
    SURFACE_ELEVATED = str(surf["surface_elevated"])
    SURFACE_CODE = str(surf["surface_code"])
    SCRIM_BG = str(surf["scrim"])
    DIM_SCRIM_BG = SCRIM_BG
    CARD_BG = str(surf["card_bg"])
    CARD_BG_ELEVATED = str(surf["card_bg_elevated"])
    CARD_BORDER = str(surf["card_border"])
    BORDER_SOFT = str(surf["border_soft"])
    TEXT_PRIMARY = str(surf["text_primary"])
    TEXT_MUTED = str(surf["text_muted"])
    TEXT_ON_ACCENT = str(surf["text_on_accent"])
    CODE_INK = str(surf["code_ink"])
    INK = TEXT_PRIMARY

    PRIMARY_C = str(acc["primary"])
    SECONDARY_C = str(acc["secondary"])
    POSITIVE_C = str(acc["positive"])
    WARNING_C = str(acc["warning_ink"])
    WARNING_FILL_C = str(acc["warning_fill"])
    NEGATIVE_C = str(acc["negative"])
    TERTIARY_C = str(acc["tertiary"])

    BLUE_C = PRIMARY_C
    YELLOW_C = WARNING_C
    TEAL_C = SECONDARY_C
    GREEN_C = POSITIVE_C
    RED_C = NEGATIVE_C
    ORANGE_C = str(acc["orange"])
    GOLD_C = WARNING_FILL_C
    PURPLE_C = TERTIARY_C
    PINK_C = str(acc["pink"])

    GREY_A = str(pal["GREY_A"])
    GREY_B = str(pal["GREY_B"])
    GREY_C = str(pal["GREY_C"])
    GREY_D = str(pal["GREY_D"])
    GREY_E = str(pal["GREY_E"])

    # Update _C class attributes in place so existing `from lecture_kit import _C` sees live colors
    _C.BLACK = CANVAS_BG
    _C.CANVAS_BG = CANVAS_BG
    _C.CANVAS_CENTER = CANVAS_CENTER
    _C.CANVAS_EDGE = CANVAS_EDGE
    _C.SURFACE = SURFACE_BG
    _C.SURFACE_ELEVATED = SURFACE_ELEVATED
    _C.SURFACE_CODE = SURFACE_CODE
    _C.SCRIM_BG = SCRIM_BG
    _C.SCRIM = SCRIM_BG
    _C.CARD_BG = CARD_BG
    _C.CARD_BG_ELEVATED = CARD_BG_ELEVATED
    _C.CARD_BORDER = CARD_BORDER
    _C.BORDER = CARD_BORDER
    _C.BORDER_SOFT = BORDER_SOFT
    _C.DARK_INK = DARK_INK
    _C.DARK_INK_GUARD = DARK_INK_GUARD
    _C.INK = TEXT_PRIMARY
    _C.TEXT = TEXT_PRIMARY
    _C.TEXT_PRIMARY = TEXT_PRIMARY
    _C.MUTED = TEXT_MUTED
    _C.TEXT_MUTED = TEXT_MUTED
    _C.TEXT_ON_ACCENT = TEXT_ON_ACCENT
    _C.CODE_INK = CODE_INK
    _C.PRIMARY = PRIMARY_C
    _C.SECONDARY = SECONDARY_C
    _C.POSITIVE = POSITIVE_C
    _C.WARNING = WARNING_C
    _C.WARNING_INK = WARNING_C
    _C.WARNING_FILL = WARNING_FILL_C
    _C.NEGATIVE = NEGATIVE_C
    _C.TERTIARY = TERTIARY_C
    _C.BLUE = BLUE_C
    _C.YELLOW = YELLOW_C
    _C.TEAL = TEAL_C
    _C.GREEN = GREEN_C
    _C.RED = RED_C
    _C.ORANGE = ORANGE_C
    _C.GOLD = GOLD_C
    _C.PURPLE = PURPLE_C
    _C.PINK = PINK_C
    _C.WHITE = WHITE
    _C.GREY_A = GREY_A
    _C.GREY_B = GREY_B
    _C.GREY_C = GREY_C
    _C.GREY_D = GREY_D
    _C.GREY_E = GREY_E

    # Compute theme-coherent tint/shade ramps dynamically from active theme accents
    light_pole = TEXT_PRIMARY if polarity == "dark_matte" else CANVAS_BG
    dark_pole = CANVAS_BG if polarity == "dark_matte" else TEXT_PRIMARY
    ramps: dict[str, str] = {}
    for slot_name, base_hex in (
        ("BLUE", BLUE_C),
        ("YELLOW", YELLOW_C),
        ("TEAL", TEAL_C),
        ("GREEN", GREEN_C),
        ("RED", RED_C),
        ("GOLD", GOLD_C),
        ("PURPLE", PURPLE_C),
    ):
        ramps[f"{slot_name}_A"] = _blend_hex(base_hex, light_pole, 0.42)
        ramps[f"{slot_name}_B"] = _blend_hex(base_hex, light_pole, 0.22)
        ramps[f"{slot_name}_C"] = base_hex
        ramps[f"{slot_name}_D"] = _blend_hex(base_hex, dark_pole, 0.22)
        ramps[f"{slot_name}_E"] = _blend_hex(base_hex, dark_pole, 0.42)

    PALETTE.clear()
    PALETTE.update(pal)
    PALETTE.update(ramps)
    PALETTE.update(
        {
            "BLACK": CANVAS_BG,
            "CANVAS_BG": CANVAS_BG,
            "SURFACE": SURFACE_BG,
            "SURFACE_ELEVATED": SURFACE_ELEVATED,
            "SURFACE_CODE": SURFACE_CODE,
            "SCRIM_BG": SCRIM_BG,
            "CARD_BG": CARD_BG,
            "CARD_BG_ELEVATED": CARD_BG_ELEVATED,
            "CARD_BORDER": CARD_BORDER,
            "DARK_INK": DARK_INK,
            "DARK_INK_GUARD": DARK_INK_GUARD,
        }
    )

    AMBIENT_MOOD_FILES.clear()
    for mood_key in AMBIENT_MOOD_NAMES:
        AMBIENT_MOOD_FILES[mood_key] = f"{tid}_{mood_key}.png"

    config.background_color = CANVAS_BG
    return copy.deepcopy(_ACTIVE_THEME)


# Import-time hydration (defaults to warm_chalkboard #19231F or CTL_THEME env var)
apply_theme(os.environ.get("CTL_THEME") or ctl_tokens.DEFAULT_THEME_ID)

_FONTS_REGISTERED: bool = False
_PURE_BLACK_TYPST_RE = re.compile(
    r"""fill\s*:\s*black\b|rgb\(\s*["']#000(?:000)?["']\s*\)""",
    re.IGNORECASE,
)


def resolve_assets_root() -> Path:
    """Resolve bundled ``assets/`` via ``CTL_PLUGIN_ROOT`` -> ``PLUGIN_ROOT`` -> repo."""
    for env_var in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        root = os.environ.get(env_var)
        if root:
            candidate = Path(root) / "assets"
            if candidate.is_dir():
                return candidate
    return Path(__file__).resolve().parents[3] / "assets"


def resolve_backgrounds_dir() -> Path:
    """Resolve bundled ``assets/backgrounds`` directory for themed V6 Ambient Canvases."""
    return resolve_assets_root() / "backgrounds"


def resolve_icons_path() -> Path:
    """Resolve bundled ``assets/icons/lucide_paths.json`` Lucide vector manifest."""
    return resolve_assets_root() / "icons" / "lucide_paths.json"


def resolve_fonts_dir() -> Path:
    """Resolve bundled ``assets/fonts`` via ``CTL_PLUGIN_ROOT`` -> ``PLUGIN_ROOT`` -> repo."""
    return resolve_assets_root() / "fonts"


def register_bundled_fonts() -> list[str]:
    """Idempotently register all bundled static ``.ttf`` fonts with ManimPango."""
    global _FONTS_REGISTERED
    fonts_dir = resolve_fonts_dir()
    registered: list[str] = []
    if not fonts_dir.is_dir():
        return registered
    for ttf in sorted(fonts_dir.glob("*.ttf")):
        if not _FONTS_REGISTERED:
            manimpango.register_font(str(ttf))
        registered.append(ttf.name)
    _FONTS_REGISTERED = True
    return registered


def _resolve_pango_font(preferred: str, fallback: str = "sans-serif") -> str:
    register_bundled_fonts()
    avail = manimpango.list_fonts()
    if preferred in avail:
        return preferred
    return fallback


def _active_display_font() -> str:
    typo = _ACTIVE_THEME.get("typography") or {}
    return str(typo.get("display_serif") or "Source Serif 4")


def _active_body_font() -> str:
    typo = _ACTIVE_THEME.get("typography") or {}
    return str(typo.get("body_sans") or "Inter")


def _active_mono_font() -> str:
    typo = _ACTIVE_THEME.get("typography") or {}
    preferred = str(typo.get("mono") or "JetBrains Mono NL")
    return _resolve_pango_font(preferred, fallback="monospace")


def load_symbol_palette(storyboard_or_path: str | Path | dict[str, Any]) -> dict[str, str]:
    """Extract ``{symbol: hex}`` mapping from a ``director_storyboard.json`` dict or path."""
    if isinstance(storyboard_or_path, dict):
        data = storyboard_or_path
    else:
        data = json.loads(Path(storyboard_or_path).read_text(encoding="utf-8"))
    raw = data.get("symbol_palette", {})
    out: dict[str, str] = {}
    if isinstance(raw, dict):
        for sym, entry in raw.items():
            if isinstance(entry, dict) and isinstance(entry.get("hex"), str):
                out[sym] = entry["hex"]
            elif isinstance(entry, str):
                out[sym] = entry
    return out


def _sanitize_typst_color(color: str) -> str:
    return (
        DARK_INK_GUARD if str(color).strip().lower() in ("#000000", "#000", "black") else str(color)
    )


def _guard_typst_dark_ink(source: str) -> str:
    """Rewrite literal ``#000000`` / ``black`` ink in Typst markup to ``#010101``."""

    def _repl(match: re.Match[str]) -> str:
        tok = match.group(0)
        if tok.lower().startswith("fill"):
            return f'fill: rgb("{DARK_INK_GUARD}")'
        return f'rgb("{DARK_INK_GUARD}")'

    return _PURE_BLACK_TYPST_RE.sub(_repl, source)


class _CMUText(Text):
    """Internal ``Text`` subclass inheriting active V6 theme ink and display font for numeric ticks."""

    def __init__(self, text: str, font: str | None = None, **kwargs: Any) -> None:
        register_bundled_fonts()
        kwargs.setdefault("disable_ligatures", False)
        kwargs.setdefault("color", _C.INK)
        resolved_font = font or _active_display_font()
        super().__init__(str(text), font=resolved_font, **kwargs)


def ProseText(
    text: str,
    font_size: float = 34,
    color: str | None = None,
    font: str | None = None,
    backstroke: bool = False,
    backstroke_width: float = 4.0,
    **kwargs: Any,
) -> Text:
    """Construct Manim ``Text`` with active V6 theme typography, ink, and canvas-matched halo."""
    register_bundled_fonts()
    kwargs.setdefault("disable_ligatures", False)
    resolved_color = color if color is not None else _C.INK
    resolved_font = font if font is not None else _active_display_font()
    mob = Text(str(text), font_size=font_size, color=resolved_color, font=resolved_font, **kwargs)
    if backstroke:
        mob.set_background_stroke(color=_C.CANVAS_BG, width=backstroke_width)
    return mob


def MonoText(
    text: str,
    font_size: float = 26,
    color: str | None = None,
    font: str | None = None,
    **kwargs: Any,
) -> Text:
    """Construct Manim ``Text`` with active V6 theme monospace (``JetBrains Mono NL`` / ``IBM Plex Mono``)."""
    register_bundled_fonts()
    kwargs.setdefault("disable_ligatures", False)
    resolved_color = color if color is not None else _C.INK
    resolved_font = (
        _resolve_pango_font(font, fallback="monospace") if font is not None else _active_mono_font()
    )
    return Text(str(text), font_size=font_size, color=resolved_color, font=resolved_font, **kwargs)


def SafeTypstProse(
    markup: str,
    width_pt: float = 360.0,
    font_size_pt: float = 14.0,
    color: str | None = None,
    font: str | None = None,
    **kwargs: Any,
) -> Typst:
    """Render short wrapped Typst callouts/pills with bundled fonts and ``DARK_INK_GUARD`` auto-guard."""
    register_bundled_fonts()
    resolved_color = color if color is not None else _C.INK
    resolved_font = font if font is not None else _active_display_font()
    safe_color = _sanitize_typst_color(resolved_color)
    safe_markup = _guard_typst_dark_ink(markup)
    fonts_dir = resolve_fonts_dir()
    typst_code = (
        f"#set page(width: {width_pt}pt, height: auto, margin: 0pt, fill: none)\n"
        f'#set text(font: "{resolved_font}", size: {font_size_pt}pt, fill: rgb("{safe_color}"))\n'
        f"{safe_markup}"
    )
    font_paths = kwargs.pop("font_paths", [str(fonts_dir)] if fonts_dir.is_dir() else None)
    return Typst(typst_code, color=safe_color, font_paths=font_paths, **kwargs)


# ---------------------------------------------------------------------------
# 1.2 Safe Zones, fit_in_zone() & StageManager
# ---------------------------------------------------------------------------


class LayoutLegibilityError(ValueError):
    """Raised by ``fit_in_zone(..., strict=True)`` when text falls below legibility floor."""


@dataclass(frozen=True)
class SafeZone:
    """Named rectangular safe layout zone in Manim world coordinates (14.222 x 8.0)."""

    name: str
    x_min: float
    x_max: float
    y_min: float
    y_max: float

    @property
    def width(self) -> float:
        return self.x_max - self.x_min

    @property
    def height(self) -> float:
        return self.y_max - self.y_min

    @property
    def center(self) -> np.ndarray:
        return np.array([(self.x_min + self.x_max) / 2.0, (self.y_min + self.y_max) / 2.0, 0.0])

    def as_rect(self, **kwargs: Any) -> Rectangle:
        return Rectangle(width=self.width, height=self.height, **kwargs).move_to(self.center)


SAFE_FRAME = SafeZone("SAFE_FRAME", -6.60, 6.60, -2.85, 3.55)
TOP_HEADER = SafeZone("TOP_HEADER", -6.50, 6.50, 2.95, 3.60)
MAIN_STAGE = SafeZone("MAIN_STAGE", -6.40, 6.40, -2.75, 2.75)
LEFT_ZONE = SafeZone("LEFT_ZONE", -6.40, -0.25, -2.75, 2.75)
RIGHT_ZONE = SafeZone("RIGHT_ZONE", 0.25, 6.40, -2.75, 2.75)
EQUATION_DOCK = SafeZone("EQUATION_DOCK", -6.40, 6.40, 1.80, 2.85)
LOWER_STAGE = SafeZone("LOWER_STAGE", -6.40, 6.40, -2.75, 1.65)
BOTTOM_CAPTION_SAFE = SafeZone("BOTTOM_CAPTION_SAFE", -7.11, 7.11, -4.00, -2.90)
FULL_BLEED = SafeZone("FULL_BLEED", -7.1111, 7.1111, -4.00, 4.00)


class _FillOpacityTween(Animation):
    """Non-blocking fill-opacity tween that never suspends parallax or HUD updaters."""

    def __init__(
        self,
        mobject: VMobject,
        target_opacity: float,
        *,
        run_time: float = 0.4,
        rate_func: Callable[[float], float] | None = None,
        introducer: bool = False,
        **kwargs: Any,
    ) -> None:
        self._target_opacity = max(0.0, min(1.0, float(target_opacity)))
        self._start_opacity = float(mobject.get_fill_opacity())
        if rate_func is not None:
            kwargs["rate_func"] = rate_func
        super().__init__(
            mobject,
            run_time=run_time,
            introducer=introducer,
            suspend_mobject_updating=False,
            **kwargs,
        )

    def begin(self) -> None:
        self._start_opacity = float(self.mobject.get_fill_opacity())
        super().begin()

    def interpolate_mobject(self, alpha: float) -> None:
        t = float(self.rate_func(alpha))
        op = self._start_opacity + (self._target_opacity - self._start_opacity) * t
        self.mobject.set_fill(opacity=max(0.0, min(1.0, op)))


class _ImageOpacityTween(Animation):
    """Non-blocking ``ImageMobject`` opacity tween that preserves concurrent parallax updaters."""

    def __init__(
        self,
        mobject: ImageMobject,
        target_opacity: float,
        *,
        run_time: float = 0.65,
        rate_func: Callable[[float], float] | None = None,
        **kwargs: Any,
    ) -> None:
        self._target_opacity = max(0.0, min(1.0, float(target_opacity)))
        self._start_opacity = float(getattr(mobject, "_ctl_layer_opacity", 1.0))
        if rate_func is not None:
            kwargs["rate_func"] = rate_func
        super().__init__(
            mobject,
            run_time=run_time,
            suspend_mobject_updating=False,
            **kwargs,
        )

    def begin(self) -> None:
        self._start_opacity = float(getattr(self.mobject, "_ctl_layer_opacity", 1.0))
        super().begin()

    def interpolate_mobject(self, alpha: float) -> None:
        t = float(self.rate_func(alpha))
        op = max(
            0.0, min(1.0, self._start_opacity + (self._target_opacity - self._start_opacity) * t)
        )
        self.mobject.set_opacity(op)
        self.mobject._ctl_layer_opacity = op


def _effective_text_height(mobj: Mobject) -> float | None:
    if isinstance(mobj, (Text, Typst, MathTypst)):
        return float(mobj.height)
    heights: list[float] = []
    for sub in mobj.get_family():
        if sub is mobj:
            continue
        if isinstance(sub, (Text, Typst, MathTypst)) and sub.height > 0:
            heights.append(float(sub.height))
    return min(heights) if heights else None


def fit_in_zone(
    mobj: Mobject,
    zone: SafeZone,
    buff: float = 0.15,
    min_height_floor: float = 0.22,
    allow_upscale: bool = False,
    strict: bool = False,
    scene: LectureScene | None = None,
) -> Mobject:
    """Scale ``mobj`` uniformly into ``zone``, center it, and verify legibility floor."""
    max_w = max(0.1, zone.width - 2.0 * buff)
    max_h = max(0.1, zone.height - 2.0 * buff)
    w = max(float(mobj.width), 1e-6)
    h = max(float(mobj.height), 1e-6)
    scale = min(max_w / w, max_h / h)
    if not allow_upscale:
        scale = min(scale, 1.0)
    if scale != 1.0:
        mobj.scale(scale)
    mobj.move_to(zone.center)

    eff_h = _effective_text_height(mobj)
    if eff_h is not None and eff_h < min_height_floor:
        msg = (
            f"Mobject in zone `{zone.name}` shrank to glyph height {eff_h:.3f} "
            f"< min_height_floor={min_height_floor:.2f}; split across beats instead of micro-shrinking."
        )
        if strict:
            raise LayoutLegibilityError(msg)
        if scene is not None and hasattr(scene, "_geometry_warnings"):
            scene._geometry_warnings.append(
                {
                    "code": "LEGIBILITY_FLOOR_WARNING",
                    "severity": "WARNING",
                    "zone": zone.name,
                    "height": round(eff_h, 4),
                    "min_height_floor": min_height_floor,
                    "message": msg,
                }
            )
    return mobj


class StageManager:
    """Named stage-object registry for clean beat clearing, dimming, continuity, and HUD badges."""

    def __init__(self, scene: MovingCameraScene) -> None:
        self.scene = scene
        self._registry: dict[str, Mobject] = {}
        self._rack_focus_scrim: Rectangle | None = None

    def register(
        self,
        name: str,
        mobj: Mobject,
        zone: SafeZone | None = None,
        ignore_overlap: bool = False,
    ) -> Mobject:
        mobj._ctl_name = name
        if ignore_overlap:
            mobj._ctl_ignore_overlap = True
        if zone is not None:
            fit_in_zone(
                mobj,
                zone,
                scene=self.scene if isinstance(self.scene, LectureScene) else None,
            )
        self._registry[name] = mobj
        return mobj

    def _resolve_one(self, target: str | Mobject) -> Mobject:
        if isinstance(target, str):
            mob = self._registry.get(target)
            if mob is None:
                avail = ", ".join(sorted(self._registry)) or "<none>"
                raise KeyError(f"Unknown stage object {target!r} (registered: {avail})")
            return mob
        return target

    def _resolve_ids(self, targets: Sequence[str | Mobject]) -> set[int]:
        ids: set[int] = set()
        for t in targets:
            if isinstance(t, str):
                mob = self._registry.get(t)
                if mob is not None:
                    ids.add(id(mob))
            else:
                ids.add(id(t))
        return ids

    def clear_except(
        self,
        *keep: str | Mobject,
        run_time: float = 0.5,
        clear_backdrops: bool = False,
    ) -> AnimationGroup | None:
        keep_ids = self._resolve_ids(keep)
        cam_frame = getattr(getattr(self.scene, "camera", None), "frame", None)
        if cam_frame is not None:
            keep_ids.add(id(cam_frame))
        to_fade: list[Mobject] = []
        for mob in list(self.scene.mobjects):
            if id(mob) in keep_ids or isinstance(mob, ValueTracker):
                continue
            if not clear_backdrops and getattr(mob, "_ctl_is_backdrop", False):
                keep_ids.add(id(mob))
                continue
            to_fade.append(mob)
        if self._rack_focus_scrim is not None and self._rack_focus_scrim in to_fade:
            self._rack_focus_scrim = None
        for name, mob in list(self._registry.items()):
            if id(mob) not in keep_ids:
                if not clear_backdrops and getattr(mob, "_ctl_is_backdrop", False):
                    continue
                self._registry.pop(name, None)
        if not to_fade:
            return None
        return AnimationGroup(*(FadeOut(m) for m in to_fade), run_time=run_time)

    def dim_except(
        self,
        *focus: str | Mobject,
        opacity: float = 0.25,
        run_time: float = 0.4,
    ) -> AnimationGroup | None:
        focus_ids = self._resolve_ids(focus)
        anims: list[Animation] = []
        for mob in self._registry.values():
            if id(mob) in focus_ids or mob not in self.scene.mobjects:
                continue
            anims.append(mob.animate.set_opacity(opacity))
        return AnimationGroup(*anims, run_time=run_time) if anims else None

    def dock(
        self,
        name_or_mob: str | Mobject,
        *,
        zone: SafeZone = EQUATION_DOCK,
        scale: float = 0.58,
        run_time: float = 0.6,
        buff: float = 0.12,
        rate_func: Callable[[float], float] | None = None,
    ) -> Animation:
        """Object-permanence shrink-and-glide into ``zone`` (default ``EQUATION_DOCK``)."""
        mob = self._resolve_one(name_or_mob)
        max_w = max(0.2, zone.width - 2.0 * float(buff))
        max_h = max(0.2, zone.height - 2.0 * float(buff))
        cur_w = max(float(mob.width), 1e-6)
        cur_h = max(float(mob.height), 1e-6)
        eff_scale = min(float(scale), max_w / cur_w, max_h / cur_h)
        rf = rate_func if rate_func is not None else Ease.in_out_cubic
        return (
            mob.animate(run_time=float(run_time), rate_func=rf)
            .scale(eff_scale)
            .move_to(zone.center)
            .build()
        )

    def rack_focus(
        self,
        *keep: str | Mobject,
        scrim_opacity: float = 0.52,
        scrim_color: str | None = None,
        run_time: float = 0.45,
    ) -> AnimationGroup:
        """Insert a ``_ctl_plane='scrim'`` dimming backdrop behind ``keep`` targets without wiping them."""
        resolved_scrim = scrim_color if scrim_color is not None else _C.SCRIM_BG
        keep_mobs: list[Mobject] = []
        for target in keep:
            if isinstance(target, str):
                mob = self._registry.get(target)
                if mob is not None:
                    keep_mobs.append(mob)
            else:
                keep_mobs.append(target)

        scrim_z = 10.0
        for mob in keep_mobs:
            if float(mob.z_index) <= scrim_z:
                mob.set_z_index(scrim_z + 1.0)

        cam_frame = getattr(getattr(self.scene, "camera", None), "frame", None)
        cam_c = cam_frame.get_center() if cam_frame is not None else ORIGIN
        scrim = self._rack_focus_scrim
        introducer = False
        if scrim is None or scrim not in self.scene.mobjects:
            scrim = Rectangle(
                width=FULL_BLEED.width * 1.5,
                height=FULL_BLEED.height * 1.5,
                fill_color=resolved_scrim,
                fill_opacity=0.0,
                stroke_width=0.0,
            ).move_to(cam_c)
            scrim.set_z_index(scrim_z)
            scrim._ctl_plane = "scrim"
            scrim._ctl_is_dim_mask = True
            scrim._ctl_ignore_overlap = True
            scrim._ctl_name = "__rack_focus_scrim__"
            self._rack_focus_scrim = scrim
            introducer = True
        else:
            scrim.set_fill(color=resolved_scrim)
            scrim.move_to(cam_c)
            scrim.set_z_index(scrim_z)

        tween = _FillOpacityTween(
            scrim,
            float(scrim_opacity),
            run_time=float(run_time),
            rate_func=Ease.in_out_cubic,
            introducer=introducer,
        )
        return AnimationGroup(tween, run_time=float(run_time))

    def handoff(
        self,
        old_name: str,
        new_mob: Mobject,
        *,
        style: Literal["morph", "match"] = "morph",
        run_time: float = 0.8,
        new_name: str | None = None,
        zone: SafeZone | None = None,
    ) -> Animation:
        """Continuity transform replacing registered ``old_name`` with ``new_mob`` cleanly."""
        if style not in ("morph", "match"):
            raise ValueError(f"Unknown handoff style {style!r}; expected 'morph' or 'match'")
        old_mob = self._resolve_one(old_name)
        if zone is not None:
            fit_in_zone(
                new_mob,
                zone,
                scene=self.scene if isinstance(self.scene, LectureScene) else None,
            )
        target_name = new_name or old_name
        if target_name != old_name:
            self._registry.pop(old_name, None)
        new_mob._ctl_name = getattr(new_mob, "_ctl_name", None) or target_name
        self._registry[target_name] = new_mob

        has_raster = any(
            isinstance(sub, ImageMobject) for sub in (*old_mob.get_family(), *new_mob.get_family())
        )
        if has_raster or not (isinstance(old_mob, VMobject) and isinstance(new_mob, VMobject)):
            return FadeTransform(old_mob, new_mob, run_time=float(run_time))
        if style == "match":
            return TransformMatchingShapes(old_mob, new_mob, run_time=float(run_time))
        return ReplacementTransform(old_mob, new_mob, run_time=float(run_time))

    def badge(
        self,
        text: str,
        color: str | None = None,
        corner: np.ndarray = UR,
    ) -> VGroup:
        """Render a compact themed pill badge pinned inside ``TOP_HEADER``."""
        resolved_color = color if color is not None else _C.WARNING
        lbl = ProseText(text, font_size=22, color=resolved_color, font=_active_body_font())
        pill = RoundedRectangle(
            width=lbl.width + 0.36,
            height=max(0.42, lbl.height + 0.18),
            corner_radius=0.06,
            fill_color=_C.CARD_BG_ELEVATED,
            fill_opacity=0.95,
            stroke_color=resolved_color,
            stroke_width=2.0,
        )
        lbl.move_to(pill.get_center())
        grp = VGroup(pill, lbl)
        if corner[0] >= 0:
            x_pos = TOP_HEADER.x_max - grp.width / 2.0 - 0.1
        else:
            x_pos = TOP_HEADER.x_min + grp.width / 2.0 + 0.1
        grp.move_to(np.array([x_pos, TOP_HEADER.center[1], 0.0]))
        grp._ctl_name = f"badge:{text}"
        grp._ctl_plane = "hud"
        return grp


def stage_clear_except(
    scene: MovingCameraScene,
    *keep: str | Mobject,
    run_time: float = 0.5,
) -> AnimationGroup | None:
    """Module-level convenience wrapper around ``StageManager.clear_except``."""
    stage = getattr(scene, "stage", None)
    if isinstance(stage, StageManager):
        return stage.clear_except(*keep, run_time=run_time)
    return StageManager(scene).clear_except(*keep, run_time=run_time)


# ---------------------------------------------------------------------------
# 1.3 TeX-Free Math & Plot Wrappers (All 10 Hidden TeX Classes)
# ---------------------------------------------------------------------------


class FormulaCompileError(RuntimeError):
    """Raised when ``Formula`` fails LaTeX->Typst conversion or Typst compilation."""


_LABEL_SUFFIX_RE = re.compile(r"^(.*)\s+:\s*([A-Za-z_][A-Za-z0-9_-]*)\s*$", re.DOTALL)
_LATEX_HINT_RE = re.compile(r"\\|\^\{|_\{")


def _needs_tex2typst(segment: str) -> bool:
    return bool(_LATEX_HINT_RE.search(segment))


def _split_top_double_brace_groups(expr: str) -> tuple[str, list[tuple[str, str, str | None]]]:
    """Replace top-level ``{{ inner : label }}`` or ``{{ inner }}`` spans with placeholders."""
    out: list[str] = []
    groups: list[tuple[str, str, str | None]] = []
    i = 0
    n = len(expr)
    while i < n:
        if expr[i : i + 2] == "{{" and not (i + 2 < n and expr[i + 2] == "{"):
            j = i + 2
            depth = 1
            single_depth = 0
            found_close = -1
            while j < n:
                if expr[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if expr[j : j + 2] == "{{" and not (j + 2 < n and expr[j + 2] == "{"):
                    depth += 1
                    j += 2
                    continue
                if expr[j : j + 2] == "}}" and single_depth == 0:
                    depth -= 1
                    if depth == 0:
                        found_close = j
                        break
                    j += 2
                    continue
                if expr[j] == "{":
                    single_depth += 1
                elif expr[j] == "}" and single_depth > 0:
                    single_depth -= 1
                j += 1
            if found_close != -1:
                inner = expr[i + 2 : found_close]
                m = _LABEL_SUFFIX_RE.match(inner)
                body = m.group(1).strip() if m else inner.strip()
                label = m.group(2) if m else None
                token = f"CTLGRP{len(groups)}"
                groups.append((token, body, label))
                out.append(rf"\text{{{token}}}")
                i = found_close + 2
                continue
        out.append(expr[i])
        i += 1
    return "".join(out), groups


def translate_formula_to_typst(expr: str) -> str:
    """Convert LaTeX math (preserving ``{{ inner : label }}`` groups) to Typst math syntax."""
    import tex2typst

    stripped = expr.strip()
    if not stripped:
        raise FormulaCompileError("Formula expression cannot be empty.")

    template, groups = _split_top_double_brace_groups(stripped)
    plain_outer = re.sub(r"\\text\{CTLGRP\d+\}", "", template)

    if _needs_tex2typst(plain_outer):
        try:
            converted = tex2typst.tex2typst(template)
        except Exception as exc:
            raise FormulaCompileError(f"tex2typst failed on LaTeX input {expr!r}: {exc}") from exc
    else:
        converted = re.sub(r"\\text\{(CTLGRP\d+)\}", r'"\1"', template)

    for token, body, label in groups:
        translated_body = translate_formula_to_typst(body)
        grp_str = (
            f"{{{{ {translated_body} : {label} }}}}" if label else f"{{{{ {translated_body} }}}}"
        )
        converted = re.sub(rf'"?{re.escape(token)}"?(?!\d)', lambda _, _g=grp_str: _g, converted)

    return _guard_typst_dark_ink(converted)


def _strip_group_delimiters_for_latex(expr: str) -> str:
    template, groups = _split_top_double_brace_groups(expr.strip())
    result = template
    for token, body, _label in groups:
        result = result.replace(rf"\text{{{token}}}", _strip_group_delimiters_for_latex(body))
    return result


def Formula(
    expr: str,
    color_map: dict[str, str] | None = None,
    engine: str | None = None,
    font_size: float = 44,
    backstroke: bool = False,
    color: str | None = None,
    **kwargs: Any,
) -> MathTypst | MathTex:
    """TeX-free math expression via ``tex2typst`` + ``MathTypst`` (opt-in ``engine='latex'``)."""
    register_bundled_fonts()
    resolved_color = color if color is not None else _C.INK
    chosen = (engine or os.environ.get("CTL_MATH_ENGINE", "typst")).strip().lower()
    if chosen == "latex":
        mob: MathTypst | MathTex = MathTex(
            _strip_group_delimiters_for_latex(expr),
            font_size=font_size,
            color=resolved_color,
            **kwargs,
        )
        mob._formula_engine = "latex"
        mob._raw_expr = expr
        if backstroke:
            mob.set_background_stroke(color=_C.CANVAS_BG, width=4.0)
        return mob

    typst_expr = translate_formula_to_typst(expr)
    safe_color = _sanitize_typst_color(resolved_color)
    fonts_dir = resolve_fonts_dir()
    font_paths = kwargs.pop("font_paths", [str(fonts_dir)] if fonts_dir.is_dir() else None)
    try:
        mob = MathTypst(
            typst_expr,
            font_size=font_size,
            color=safe_color,
            font_paths=font_paths,
            **kwargs,
        )
    except Exception as exc:
        raise FormulaCompileError(
            f"MathTypst failed.\n  Original input: {expr!r}\n  Translated Typst: {typst_expr!r}\n  Error: {exc}"
        ) from exc

    if color_map:
        for key, hex_val in color_map.items():
            mob.select(key).set_color(_sanitize_typst_color(hex_val))
    if backstroke:
        mob.set_background_stroke(color=_C.CANVAS_BG, width=4.0)
    mob._formula_engine = "typst"
    mob._raw_expr = expr
    mob._typst_source = typst_expr
    return mob


class _FormulaMorphGroup(AnimationGroup):
    """AnimationGroup that swaps ``eq1`` cleanly for ``eq2`` after part-by-part transforms."""

    def __init__(
        self, eq1: Mobject, eq2: Mobject, animations: list[Animation], **kwargs: Any
    ) -> None:
        self._eq1 = eq1
        self._eq2 = eq2
        super().__init__(*animations, **kwargs)

    def _setup_scene(self, scene: Any) -> None:
        scene.remove(self._eq1)
        super()._setup_scene(scene)

    def clean_up_from_scene(self, scene: Any) -> None:
        super().clean_up_from_scene(scene)
        scene.remove(self._eq1)
        for anim in self.animations:
            scene.remove(anim.mobject)
            if hasattr(anim, "target_mobject") and anim.target_mobject is not None:
                scene.remove(anim.target_mobject)
        scene.add(self._eq2)


def morph_formula(
    eq1: MathTypst | MathTex,
    eq2: MathTypst | MathTex,
    key_map: dict[str, str] | None = None,
    path_arc: float = -0.17,
    lag_ratio: float = 0.03,
    run_time: float = 1.2,
) -> Animation:
    """Morph between two ``Formula`` mobjects using ``{{ expr : label }}`` groups."""
    if isinstance(eq1, MathTex) and isinstance(eq2, MathTex):
        return TransformMatchingTex(
            eq1,
            eq2,
            key_map=key_map or {},
            path_arc=path_arc,
            run_time=run_time,
        )

    aliases1 = getattr(eq1, "_label_aliases", {})
    aliases2 = getattr(eq2, "_label_aliases", {})
    labels1 = [k for k in aliases1 if not k.startswith("_grp-")]
    labels2 = [k for k in aliases2 if not k.startswith("_grp-")]

    pairs: list[tuple[str, str]] = []
    used1: set[str] = set()
    used2: set[str] = set()
    for src, dst in (key_map or {}).items():
        if src in aliases1 and dst in aliases2:
            pairs.append((src, dst))
            used1.add(src)
            used2.add(dst)
    for lbl in labels1:
        if lbl not in used1 and lbl in labels2 and lbl not in used2:
            pairs.append((lbl, lbl))
            used1.add(lbl)
            used2.add(lbl)

    if not pairs:
        return TransformMatchingShapes(eq1, eq2, path_arc=path_arc, run_time=run_time)

    anims: list[Animation] = []
    matched_src_ids: set[int] = set()
    matched_dst_ids: set[int] = set()
    for src, dst in pairs:
        src_grp = eq1.select(src)
        dst_grp = eq2.select(dst)
        matched_src_ids.update(id(s) for s in src_grp.submobjects)
        matched_dst_ids.update(id(s) for s in dst_grp.submobjects)
        anims.append(ReplacementTransform(src_grp.copy(), dst_grp.copy(), path_arc=path_arc))

    unmatched_src = VGroup(*(s.copy() for s in eq1.submobjects if id(s) not in matched_src_ids))
    unmatched_dst = VGroup(*(s.copy() for s in eq2.submobjects if id(s) not in matched_dst_ids))
    if len(unmatched_src) > 0:
        anims.append(FadeOut(unmatched_src))
    if len(unmatched_dst) > 0:
        anims.append(FadeIn(unmatched_dst))

    return _FormulaMorphGroup(eq1, eq2, anims, lag_ratio=lag_ratio, run_time=run_time)


class SafeDecimal(VGroup):
    """TeX-free ``DecimalNumber`` wrapper forcing ``mob_class=Text`` and safe ``unit``."""

    def __init__(
        self,
        number: float = 0.0,
        num_decimal_places: int = 2,
        unit: str | None = None,
        font_size: float = 36,
        color: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        resolved_color = color if color is not None else _C.INK
        kwargs.pop("mob_class", None)
        kwargs.pop("unit", None)
        self.decimal = DecimalNumber(
            number,
            num_decimal_places=num_decimal_places,
            mob_class=_CMUText,
            font_size=font_size,
            color=resolved_color,
            **kwargs,
        )
        self.add(self.decimal)
        self.unit_mob: Text | None = None
        if unit:
            self.unit_mob = ProseText(unit, font_size=font_size * 0.85, color=resolved_color)
            self.unit_mob.next_to(self.decimal, RIGHT, buff=0.06)
            self.add(self.unit_mob)

    @property
    def number(self) -> float:
        return float(self.decimal.number)

    def get_value(self) -> float:
        return float(self.decimal.get_value())

    def set_value(self, number: float) -> Self:
        self.decimal.set_value(number)
        if self.unit_mob is not None:
            self.unit_mob.next_to(self.decimal, RIGHT, buff=0.06)
        return self


def SafeInteger(
    number: float = 0,
    unit: str | None = None,
    font_size: float = 36,
    color: str | None = None,
    **kwargs: Any,
) -> SafeDecimal:
    """TeX-free ``Integer`` wrapper delegating to ``SafeDecimal(..., num_decimal_places=0)``."""
    kwargs.pop("num_decimal_places", None)
    return SafeDecimal(
        number=round(float(number)),
        num_decimal_places=0,
        unit=unit,
        font_size=font_size,
        color=color if color is not None else _C.INK,
        **kwargs,
    )


class SafeNumberLine(NumberLine):
    """TeX-free ``NumberLine`` with bundled ``ProseText`` labels and ``.add_band()``."""

    def __init__(
        self,
        x_range: Sequence[float] | None = None,
        length: float = 10.0,
        include_numbers: bool = True,
        font_size: float = 28,
        color: str | None = None,
        stroke_width: float = 2.5,
        **kwargs: Any,
    ) -> None:
        register_bundled_fonts()
        kwargs["label_constructor"] = _CMUText
        super().__init__(
            x_range=x_range,
            length=length,
            include_numbers=include_numbers,
            font_size=font_size,
            color=color if color is not None else _C.MUTED,
            stroke_width=stroke_width,
            **kwargs,
        )

    def add_labels(
        self,
        dict_values: dict[float, str | float | Mobject],
        direction: np.ndarray | None = None,
        buff: float | None = None,
        font_size: float | None = None,
        label_constructor: type[Any] | None = None,
    ) -> Self:
        return super().add_labels(
            dict_values,
            direction=direction,
            buff=buff,
            font_size=font_size,
            label_constructor=label_constructor or _CMUText,
        )

    def add_band(
        self,
        a: float,
        b: float,
        color: str,
        label: str | None = None,
        opacity: float = 0.35,
        height: float = 0.28,
    ) -> VGroup:
        """Highlight an interval ``[a, b]`` on the line (e.g. Landis & Koch κ bands)."""
        p_a = self.n2p(a)
        p_b = self.n2p(b)
        width = max(abs(float(p_b[0] - p_a[0])), 0.02)
        band = Rectangle(
            width=width,
            height=height,
            fill_color=color,
            fill_opacity=opacity,
            stroke_width=0,
        ).move_to((p_a + p_b) / 2.0)
        group = VGroup(band)
        if label:
            lbl = ProseText(label, font_size=20, color=color, font=_active_body_font())
            lbl.next_to(band, UP, buff=0.10)
            group.add(lbl)
        self.add(group)
        return group


class SafeAxes(Axes):
    """TeX-free ``Axes`` routing tick numbers and axis/graph labels away from ``MathTex``."""

    def __init__(
        self,
        x_range: Sequence[float] | None = None,
        y_range: Sequence[float] | None = None,
        x_length: float = 9.0,
        y_length: float = 4.6,
        tips: bool = False,
        **kwargs: Any,
    ) -> None:
        register_bundled_fonts()
        axis_cfg = dict(kwargs.pop("axis_config", None) or {})
        axis_cfg.setdefault("label_constructor", _CMUText)
        axis_cfg.setdefault("color", _C.MUTED)
        x_cfg = dict(kwargs.pop("x_axis_config", None) or {})
        x_cfg.setdefault("label_constructor", _CMUText)
        y_cfg = dict(kwargs.pop("y_axis_config", None) or {})
        y_cfg.setdefault("label_constructor", _CMUText)
        super().__init__(
            x_range=x_range,
            y_range=y_range,
            x_length=x_length,
            y_length=y_length,
            tips=tips,
            axis_config=axis_cfg,
            x_axis_config=x_cfg,
            y_axis_config=y_cfg,
            **kwargs,
        )

    @staticmethod
    def _make_label(
        label: float | str | Mobject, *, is_math: bool = False, color: str | None = None
    ) -> Mobject:
        if isinstance(label, Mobject):
            return label
        resolved_color = color if color is not None else _C.INK
        text = str(label)
        if is_math or _needs_tex2typst(text):
            return Formula(text, font_size=30, color=resolved_color)
        return ProseText(text, font_size=26, color=resolved_color)

    def get_x_axis_label(
        self,
        label: float | str | Mobject,
        edge: np.ndarray = UR,
        direction: np.ndarray = UR,
        buff: float = 0.1,
        is_math: bool = False,
        **kwargs: Any,
    ) -> Mobject:
        mob = self._make_label(label, is_math=is_math)
        return super().get_x_axis_label(mob, edge=edge, direction=direction, buff=buff, **kwargs)

    def get_y_axis_label(
        self,
        label: float | str | Mobject,
        edge: np.ndarray = UR,
        direction: np.ndarray = UP * 0.5 + RIGHT,
        buff: float = 0.1,
        is_math: bool = False,
        **kwargs: Any,
    ) -> Mobject:
        mob = self._make_label(label, is_math=is_math)
        return super().get_y_axis_label(mob, edge=edge, direction=direction, buff=buff, **kwargs)

    def get_graph_label(
        self,
        graph: Any,
        label: float | str | Mobject = "f(x)",
        x_val: float | None = None,
        direction: Sequence[float] = RIGHT,
        buff: float = 0.25,
        color: Any = None,
        dot: bool = False,
        dot_config: dict[str, Any] | None = None,
        is_math: bool = False,
    ) -> Mobject:
        col = color or graph.get_color()
        mob = self._make_label(label, is_math=is_math, color=str(col))
        return super().get_graph_label(
            graph,
            label=mob,
            x_val=x_val,
            direction=direction,
            buff=buff,
            color=col,
            dot=dot,
            dot_config=dot_config,
        )

    def get_T_label(
        self,
        x_val: float,
        graph: Any,
        label: float | str | Mobject | None = None,
        label_color: Any = None,
        **kwargs: Any,
    ) -> VGroup:
        mob = (
            self._make_label(label, color=str(label_color or _C.INK)) if label is not None else None
        )
        return super().get_T_label(x_val, graph, label=mob, label_color=label_color, **kwargs)


class SafeVariable(VGroup):
    """TeX-free ``Variable`` replacement exposing ``.tracker``, ``.value``, and ``.label``."""

    def __init__(
        self,
        var: float,
        label: str | Mobject,
        num_decimal_places: int = 2,
        is_math: bool = True,
        color: str | None = None,
        label_color: str | None = None,
        font_size: float = 36,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        resolved_color = color if color is not None else _C.WARNING
        resolved_label_color = label_color if label_color is not None else _C.INK
        self.tracker = ValueTracker(float(var))
        if isinstance(label, Mobject):
            self.label: Mobject = label
        elif is_math:
            self.label = Formula(label, font_size=font_size, color=resolved_label_color)
        else:
            self.label = ProseText(label, font_size=font_size * 0.85, color=resolved_label_color)
        self.equals = ProseText("=", font_size=font_size * 0.85, color=resolved_label_color)
        self.value = SafeDecimal(
            var,
            num_decimal_places=num_decimal_places,
            font_size=font_size,
            color=resolved_color,
            **kwargs,
        )
        self.add(self.label, self.equals, self.value)
        self.arrange(RIGHT, buff=0.14)
        self.value.add_updater(lambda m: m.set_value(self.tracker.get_value()))


class SafeMatrix(VGroup):
    """TeX-free matrix grid with pure Cairo vector brackets, ``.get_entry()`` & ``.cell_rect()``."""

    def __init__(
        self,
        entries: Sequence[Sequence[Any]],
        h_buff: float = 1.0,
        v_buff: float = 0.7,
        bracket_color: str | None = None,
        is_math: bool = False,
        font_size: float = 32,
        color: str | None = None,
    ) -> None:
        super().__init__()
        resolved_bracket = bracket_color if bracket_color is not None else _C.MUTED
        resolved_color = color if color is not None else _C.INK
        self._rows: list[list[Mobject]] = []
        n_rows = len(entries)
        n_cols = max((len(r) for r in entries), default=0)
        grid = VGroup()
        for r_idx, row in enumerate(entries):
            row_mobs: list[Mobject] = []
            for c_idx, val in enumerate(row):
                if isinstance(val, Mobject):
                    cell = val
                elif is_math:
                    cell = Formula(str(val), font_size=font_size, color=resolved_color)
                else:
                    cell = ProseText(str(val), font_size=font_size, color=resolved_color)
                cell.move_to(np.array([c_idx * h_buff, -r_idx * v_buff, 0.0]))
                row_mobs.append(cell)
                grid.add(cell)
            self._rows.append(row_mobs)
        grid.center()
        self.grid = grid

        half_h = max(grid.height / 2.0 + 0.18, 0.45) if n_rows else 0.45
        half_w = max(grid.width / 2.0 + 0.25, 0.45) if n_cols else 0.45
        tip = 0.16
        left_bracket = VMobject(color=resolved_bracket, stroke_width=3.0).set_points_as_corners(
            [
                np.array([-half_w + tip, half_h, 0.0]),
                np.array([-half_w, half_h, 0.0]),
                np.array([-half_w, -half_h, 0.0]),
                np.array([-half_w + tip, -half_h, 0.0]),
            ]
        )
        right_bracket = VMobject(color=resolved_bracket, stroke_width=3.0).set_points_as_corners(
            [
                np.array([half_w - tip, half_h, 0.0]),
                np.array([half_w, half_h, 0.0]),
                np.array([half_w, -half_h, 0.0]),
                np.array([half_w - tip, -half_h, 0.0]),
            ]
        )
        self.brackets = VGroup(left_bracket, right_bracket)
        self.add(self.brackets, self.grid)

    def get_entry(self, row: int, col: int) -> Mobject:
        return self._rows[row][col]

    def get_entries(self) -> VGroup:
        return self.grid

    def cell_rect(
        self,
        row: int,
        col: int,
        color: str | None = None,
        buff: float = 0.12,
        stroke_width: float = 3.0,
    ) -> RoundedRectangle:
        resolved_color = color if color is not None else _C.WARNING
        cell = self.get_entry(row, col)
        rect = RoundedRectangle(
            width=cell.width + 2.0 * buff,
            height=cell.height + 2.0 * buff,
            corner_radius=0.04,
            stroke_color=resolved_color,
            stroke_width=stroke_width,
            fill_opacity=0.0,
        ).move_to(cell.get_center())
        rect._ctl_ignore_overlap = True
        return rect


class SafeBraceLabel(VGroup):
    """TeX-free ``Brace`` + label wrapper (never calls ``Brace.get_text`` / ``Tex``)."""

    def __init__(
        self,
        mobj: Mobject,
        label: str | Mobject,
        direction: np.ndarray = DOWN,
        is_math: bool = False,
        color: str | None = None,
        buff: float = 0.12,
        font_size: float = 30,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        resolved_color = color if color is not None else _C.INK
        self.brace = Brace(mobj, direction=direction, color=resolved_color, **kwargs)
        if isinstance(label, Mobject):
            self.label: Mobject = label
        elif is_math:
            self.label = Formula(label, font_size=font_size, color=resolved_color)
        else:
            self.label = ProseText(label, font_size=font_size, color=resolved_color)
        self.label.next_to(self.brace, direction, buff=buff)
        self.add(self.brace, self.label)


class SafeBarChart(BarChart):
    """TeX-free ``BarChart`` supporting discrete semantic ``bar_colors``."""

    def __init__(
        self,
        values: Sequence[float],
        bar_names: Sequence[str] | None = None,
        y_range: Sequence[float] | None = None,
        x_length: float | None = 8.0,
        y_length: float | None = 4.2,
        bar_colors: Iterable[str] | None = None,
        **kwargs: Any,
    ) -> None:
        register_bundled_fonts()
        self._discrete_bar_colors = list(
            bar_colors
            or [_C.PRIMARY, _C.SECONDARY, _C.POSITIVE, _C.WARNING_FILL, _C.ORANGE, _C.NEGATIVE]
        )
        x_cfg = dict(kwargs.pop("x_axis_config", None) or {})
        x_cfg.setdefault("label_constructor", _CMUText)
        x_cfg.setdefault("color", _C.MUTED)
        y_cfg = dict(kwargs.pop("y_axis_config", None) or {})
        y_cfg.setdefault("label_constructor", _CMUText)
        y_cfg.setdefault("color", _C.MUTED)
        super().__init__(
            values=list(values),
            bar_names=list(bar_names) if bar_names is not None else None,
            y_range=y_range,
            x_length=x_length,
            y_length=y_length,
            bar_colors=self._discrete_bar_colors,
            x_axis_config=x_cfg,
            y_axis_config=y_cfg,
            **kwargs,
        )

    def _update_colors(self) -> None:
        palette = self._discrete_bar_colors
        for idx, bar in enumerate(self.bars):
            col = palette[idx % len(palette)]
            bar.set_color(col)

    def get_bar_labels(
        self,
        color: Any = None,
        font_size: float = 24,
        buff: float = 0.25,
        label_constructor: type[Any] | None = None,
    ) -> VGroup:
        return super().get_bar_labels(
            color=color if color is not None else _C.INK,
            font_size=font_size,
            buff=buff,
            label_constructor=label_constructor or _CMUText,
        )


class SafeSampleSpace(SampleSpace):
    """TeX-free ``SampleSpace`` subclass overriding all ``Tex``/``MathTex`` label builders."""

    def __init__(self, height: float = 4.0, width: float = 4.0, **kwargs: Any) -> None:
        super().__init__(height=height, width=width, **kwargs)

    def add_title(self, title: str = "Sample space", buff: float = 0.25) -> Self:
        title_mob = ProseText(title, font_size=28, color=_C.INK)
        if title_mob.width > self.width:
            title_mob.scale_to_fit_width(self.width)
        title_mob.next_to(self, UP, buff=buff)
        self.title = title_mob
        self.add(title_mob)
        return self

    def get_division_along_dimension(
        self,
        p_list: float | Iterable[float],
        dim: int,
        colors: Sequence[Any],
        vect: np.ndarray,
    ) -> VGroup:
        p_list_complete = self.complete_p_list(p_list)
        color_list = list(colors)
        last_point = self.get_edge_center(-vect)
        parts = VGroup()
        for idx, factor in enumerate(p_list_complete):
            col = color_list[idx % len(color_list)]
            part = SafeSampleSpace()
            part.set_fill(col, 1)
            part.replace(self, stretch=True)
            part.stretch(factor, dim)
            part.move_to(last_point, -vect)
            last_point = part.get_edge_center(vect)
            parts.add(part)
        return parts

    def get_subdivision_braces_and_labels(
        self,
        parts: VGroup,
        labels: list[str | Mobject],
        direction: np.ndarray,
        buff: float = 0.12,
        min_num_quads: int = 1,
        is_math: bool = False,
    ) -> VGroup:
        _ = min_num_quads
        label_mobs = VGroup()
        braces = VGroup()
        for label, part in zip(labels, parts, strict=False):
            brace = Brace(part, direction, buff=buff, color=_C.INK)
            if isinstance(label, Mobject):
                label_mob = label
            elif is_math or _needs_tex2typst(str(label)):
                label_mob = Formula(str(label), font_size=28, color=_C.INK)
            else:
                label_mob = ProseText(str(label), font_size=24, color=_C.INK)
            label_mob.scale(self.default_label_scale_val)
            label_mob.next_to(brace, direction, buff)
            braces.add(brace)
            label_mobs.add(label_mob)
        parts.braces = braces
        parts.labels = label_mobs
        return VGroup(braces, label_mobs)


def SafeTitle(
    text: str,
    color: str | None = None,
    font_size: float = 36,
    underline_color: str | None = None,
    **kwargs: Any,
) -> VGroup:
    """TeX-free title + thin underline placed inside ``TOP_HEADER``."""
    resolved_color = color if color is not None else _C.INK
    resolved_underline = underline_color if underline_color is not None else _C.CARD_BORDER
    heading = ProseText(text, font_size=font_size, color=resolved_color, **kwargs)
    line = Line(
        np.array([-TOP_HEADER.width / 2.0 + 0.3, 0.0, 0.0]),
        np.array([TOP_HEADER.width / 2.0 - 0.3, 0.0, 0.0]),
        color=resolved_underline,
        stroke_width=1.5,
    )
    line.next_to(heading, DOWN, buff=0.10)
    grp = VGroup(heading, line)
    fit_in_zone(grp, TOP_HEADER, buff=0.05)
    grp._ctl_name = f"title:{text[:24]}"
    return grp


def SafeBullets(
    *items: str,
    font_size: float = 28,
    color: str | None = None,
    bullet: str = "•",
    buff: float = 0.28,
    **kwargs: Any,
) -> VGroup:
    """TeX-free aligned bullet list (keep <= 4 concise items)."""
    resolved_color = color if color is not None else _C.INK
    rows = VGroup(
        *(
            ProseText(f"{bullet}  {item}", font_size=font_size, color=resolved_color, **kwargs)
            for item in items
        )
    )
    rows.arrange(DOWN, aligned_edge=LEFT, buff=buff)
    return rows


def SafeLabeledDot(
    label: str,
    radius: float = 0.32,
    color: str | None = None,
    label_color: str | None = None,
    font_size: float = 24,
    **kwargs: Any,
) -> VGroup:
    """TeX-free labeled dot with crisp readable sizing (no giant norm-radius bloat)."""
    resolved_color = color if color is not None else _C.PRIMARY
    resolved_label_color = label_color if label_color is not None else _C.TEXT_ON_ACCENT
    dot = Circle(
        radius=radius,
        fill_color=resolved_color,
        fill_opacity=1.0,
        stroke_color=_C.CANVAS_BG,
        stroke_width=1.5,
        **kwargs,
    )
    txt = ProseText(
        str(label), font_size=font_size, color=resolved_label_color, font=_active_body_font()
    )
    if txt.width > radius * 1.65:
        txt.scale_to_fit_width(radius * 1.65)
    txt.move_to(dot.get_center())
    return VGroup(dot, txt)


def SafeGraph(
    vertices: Sequence[Any],
    edges: Sequence[tuple[Any, Any]],
    layout: str | dict[Any, Any] = "spring",
    vertex_color: str | None = None,
    edge_color: str | None = None,
    label_color: str | None = None,
    **kwargs: Any,
) -> Graph:
    """TeX-free ``Graph`` for compact <=5-node diagrams using ``ProseText`` labels."""
    resolved_vertex = vertex_color if vertex_color is not None else _C.PRIMARY
    resolved_edge = edge_color if edge_color is not None else _C.MUTED
    resolved_label = label_color if label_color is not None else _C.TEXT_ON_ACCENT
    body_font = _active_body_font()
    labels = kwargs.pop(
        "labels",
        {
            v: ProseText(str(v), font_size=22, color=resolved_label, font=body_font)
            for v in vertices
        },
    )
    vertex_config = dict(kwargs.pop("vertex_config", None) or {})
    vertex_config.setdefault("fill_color", resolved_vertex)
    vertex_config.setdefault("radius", 0.32)
    edge_config = dict(kwargs.pop("edge_config", None) or {})
    edge_config.setdefault("stroke_color", resolved_edge)
    return Graph(
        list(vertices),
        list(edges),
        labels=labels,
        layout=layout,
        vertex_config=vertex_config,
        edge_config=edge_config,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 1.4 AnchorOverlayCard(ImageMobject) & Safe Grouping Helpers
# ---------------------------------------------------------------------------

_BANNED_RESAMPLING_STRS = frozenset({"lanczos", "antialias"})
_BANNED_RESAMPLING_INTS = frozenset(
    {
        int(getattr(Image.Resampling, "LANCZOS", 1)),
        int(getattr(Image, "LANCZOS", 1)),
    }
)


def _validate_resampling(resampling_algorithm: int | str) -> int:
    if isinstance(resampling_algorithm, str):
        key = resampling_algorithm.strip().lower()
        if key in _BANNED_RESAMPLING_STRS:
            raise ValueError(
                "LANCZOS/ANTIALIAS resampling is forbidden (crashes Pillow PERSPECTIVE in ManimCE); use BICUBIC."
            )
        if key not in RESAMPLING_ALGORITHMS:
            raise ValueError(f"Unsupported resampling algorithm: {resampling_algorithm!r}")
        return int(RESAMPLING_ALGORITHMS[key])
    val = int(resampling_algorithm)
    if val in _BANNED_RESAMPLING_INTS:
        raise ValueError(
            "LANCZOS/ANTIALIAS resampling is forbidden (crashes Pillow PERSPECTIVE in ManimCE); use BICUBIC."
        )
    return val


def _image_has_transparent_border(
    raw_arr: np.ndarray,
    *,
    pad: int = 4,
    alpha_thresh: int = 16,
) -> bool:
    """Return True if an RGBA array already has transparent outer ``pad``-px perimeter."""
    if raw_arr.ndim != 3 or raw_arr.shape[2] < 4:
        return False
    h, w = raw_arr.shape[0], raw_arr.shape[1]
    p = max(1, min(int(pad), h, w))
    max_border_alpha = max(
        int(raw_arr[:p, :, 3].max()),
        int(raw_arr[-p:, :, 3].max()),
        int(raw_arr[:, :p, 3].max()),
        int(raw_arr[:, -p:, 3].max()),
    )
    return max_border_alpha < alpha_thresh


def _bfs_exterior_mask(bg_mask: np.ndarray) -> np.ndarray:
    """4-connected exterior flood fill using stdlib ``collections.deque`` (zero ``scipy``)."""
    h, w = bg_mask.shape
    visited = np.zeros((h, w), dtype=bool)
    if h == 0 or w == 0:
        return visited
    q: deque[tuple[int, int]] = deque()
    for x in range(w):
        if bg_mask[0, x] and not visited[0, x]:
            visited[0, x] = True
            q.append((0, x))
        if bg_mask[h - 1, x] and not visited[h - 1, x]:
            visited[h - 1, x] = True
            q.append((h - 1, x))
    for y in range(1, h - 1):
        if bg_mask[y, 0] and not visited[y, 0]:
            visited[y, 0] = True
            q.append((y, 0))
        if bg_mask[y, w - 1] and not visited[y, w - 1]:
            visited[y, w - 1] = True
            q.append((y, w - 1))

    while q:
        cy, cx = q.popleft()
        if cy > 0 and bg_mask[cy - 1, cx] and not visited[cy - 1, cx]:
            visited[cy - 1, cx] = True
            q.append((cy - 1, cx))
        if cy + 1 < h and bg_mask[cy + 1, cx] and not visited[cy + 1, cx]:
            visited[cy + 1, cx] = True
            q.append((cy + 1, cx))
        if cx > 0 and bg_mask[cy, cx - 1] and not visited[cy, cx - 1]:
            visited[cy, cx - 1] = True
            q.append((cy, cx - 1))
        if cx + 1 < w and bg_mask[cy, cx + 1] and not visited[cy, cx + 1]:
            visited[cy, cx + 1] = True
            q.append((cy, cx + 1))
    return visited


def extract_chalk_key_rgba(
    raw_arr: np.ndarray,
    target_bg_rgb: tuple[int, int, int] | None = None,
    *,
    d_lo: float = 10.0,
    d_hi: float = 28.0,
) -> np.ndarray:
    """Pure-NumPy + stdlib ``deque`` exterior-aware chalk-alpha extraction (zero ``scipy``)."""
    if target_bg_rgb is None:
        target_bg_rgb = ctl_tokens.hex_to_rgb(_C.CANVAS_BG)
    rgb = raw_arr[..., :3].astype(np.float32)
    h, w, _ = rgb.shape
    pad = max(4, min(16, min(h, w) // 16 if min(h, w) >= 64 else min(h, w) // 4 or 1))
    border = np.concatenate(
        [
            rgb[:pad].reshape(-1, 3),
            rgb[-pad:].reshape(-1, 3),
            rgb[:, :pad].reshape(-1, 3),
            rgb[:, -pad:].reshape(-1, 3),
        ],
        axis=0,
    )
    bg_med = np.median(border, axis=0)
    dist = np.linalg.norm(rgb - bg_med[None, None, :], axis=2)

    # Exterior-only 4-connected BFS mask at 2x downsample (~3ms at 1080p); interior dark regions
    # (hair, eyes, dark green coats) disconnected from the frame edge stay 100% opaque.
    step = 2 if min(h, w) >= 64 else 1
    small_bg = dist[::step, ::step] <= float(d_hi)
    ext_small = _bfs_exterior_mask(small_bg)
    if step > 1:
        ext_mask = np.repeat(np.repeat(ext_small, step, axis=0), step, axis=1)[:h, :w]
    else:
        ext_mask = ext_small

    t = np.clip((dist - float(d_lo)) / max(float(d_hi) - float(d_lo), 1.0), 0.0, 1.0)
    smooth_a = t * t * (3.0 - 2.0 * t)
    alpha = np.where(ext_mask, smooth_a, 1.0)

    # Preserve truly dark ink/strokes (luma < bg_luma - 7) even near borders
    luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    bg_luma = float(0.299 * bg_med[0] + 0.587 * bg_med[1] + 0.114 * bg_med[2])
    alpha = np.maximum(alpha, np.clip((bg_luma - 7.0 - luma) / 10.0, 0.0, 1.0))

    # L6 superellipse perimeter feather (r: 0.90 -> 1.00) guarantees 0.00 border seam
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = (xx / max(w - 1, 1) - 0.5) * 2.0
    ny = (yy / max(h - 1, 1) - 0.5) * 2.0
    r = (np.abs(nx) ** 6 + np.abs(ny) ** 6) ** (1.0 / 6.0)
    edge_a = 1.0 - np.clip((r - 0.90) / 0.10, 0.0, 1.0)
    alpha *= edge_a * edge_a * (3.0 - 2.0 * edge_a)

    # Shift semi-transparent powdery chalk edges cleanly toward active canvas_bg
    target = np.array(target_bg_rgb, dtype=np.float32)
    out_rgb = np.clip(
        rgb + (target - bg_med)[None, None, :] * (1.0 - alpha[..., None]),
        0.0,
        255.0,
    )
    in_a = (raw_arr[..., 3].astype(np.float32) / 255.0) if raw_arr.shape[2] >= 4 else 1.0
    out_a = np.clip(alpha * in_a * 255.0, 0.0, 255.0)
    return np.dstack([out_rgb, out_a]).astype(np.uint8)


_extract_chalk_key_rgba = extract_chalk_key_rgba


def composite_multiply_rgba(dst_arr: np.ndarray, src_rgba: np.ndarray) -> np.ndarray:
    """Exact 8-line NumPy Porter-Duff multiply over opaque paper backdrop (``#FFFFFF -> 0.0`` seam)."""
    dst_f = np.asarray(dst_arr[..., :3], dtype=np.float32) / 255.0
    src_f = np.asarray(src_rgba, dtype=np.float32) / 255.0
    a_s = (
        src_f[..., 3:4]
        if src_f.shape[2] >= 4
        else np.ones(src_f.shape[:2] + (1,), dtype=np.float32)
    )
    out_rgb = dst_f * (1.0 - a_s + a_s * src_f[..., :3])
    out_u8 = np.clip(np.rint(out_rgb * 255.0), 0.0, 255.0).astype(np.uint8)
    if dst_arr.shape[2] >= 4:
        out = np.empty_like(dst_arr, dtype=np.uint8)
        out[..., :3] = out_u8
        out[..., 3] = 255
        return out
    return out_u8


class AnchorOverlayCard(ImageMobject):
    """Build-time 3x RGBA PNG card with exact 4-corner affine anchor, route & dual-mode blend."""

    def __init__(
        self,
        image_path: str | Path,
        anchors_path: str | Path | None = None,
        zone: SafeZone | None = None,
        buff: float = 0.15,
        blend_mode: Literal["auto", "alpha", "multiply", "chalk_key"] = "auto",
        **kwargs: Any,
    ) -> None:
        if "resampling_algorithm" in kwargs:
            _validate_resampling(kwargs["resampling_algorithm"])
        img_path = Path(image_path)
        super().__init__(str(img_path), **kwargs)
        self.set_resampling_algorithm(RESAMPLING_ALGORITHMS["bicubic"])

        resolved_anchors = (
            Path(anchors_path)
            if anchors_path is not None
            else img_path.with_suffix(".anchors.json")
        )
        self.anchors_manifest: dict[str, Any] = {}
        self.anchors: dict[str, dict[str, float]] = {}
        self.routes: dict[str, list[list[float]]] = {}
        if resolved_anchors.is_file():
            self.anchors_manifest = json.loads(resolved_anchors.read_text(encoding="utf-8"))
            self.anchors = dict(self.anchors_manifest.get("anchors", {}))
            self.routes = dict(self.anchors_manifest.get("routes", {}))
        self._ctl_name = self.anchors_manifest.get("asset_id") or img_path.stem
        self._ctl_blend_mode: str = self._resolve_blend_mode(blend_mode)

        if zone is not None:
            fit_in_zone(self, zone, buff=buff)

    def _resolve_blend_mode(
        self,
        blend_mode: Literal["auto", "alpha", "multiply", "chalk_key"],
    ) -> str:
        mode = str(blend_mode).strip().lower()
        if mode in ("alpha", "multiply", "chalk_key"):
            return mode
        if mode != "auto":
            raise ValueError(
                f"Unsupported blend_mode {blend_mode!r}; expected 'auto', 'alpha', 'multiply', or 'chalk_key'"
            )
        manifest_bm = str(self.anchors_manifest.get("blend_mode", "")).strip().lower()
        if manifest_bm in ("alpha", "multiply", "chalk_key"):
            return manifest_bm
        producer = str(self.anchors_manifest.get("producer", "")).strip().lower()
        if producer in ("html_card", "d2_diagram", "mpl_chart", "icon_emblem", "html_motion"):
            return "alpha"
        raw_arr = self.get_pixel_array()
        if _image_has_transparent_border(raw_arr):
            return "alpha"
        if producer in ("editorial_plate", "normal_relight", "omni_video"):
            return str(_ACTIVE_THEME.get("compositing_mode") or "chalk_key")
        return "alpha"

    def set_resampling_algorithm(self, resampling_algorithm: int | str) -> Self:
        """Enforce BICUBIC-compatible resampling, rejecting LANCZOS/ANTIALIAS at runtime."""
        validated = _validate_resampling(resampling_algorithm)
        return super().set_resampling_algorithm(validated)

    def point_at(self, u: float, v: float) -> np.ndarray:
        """Exact 4-corner affine projection from normalized ``[0, 1]^2`` (top-left origin)."""
        p_ul = self.points[0]
        p_ur = self.points[1]
        p_dl = self.points[2]
        return p_ul + float(u) * (p_ur - p_ul) + float(v) * (p_dl - p_ul)

    def _get_anchor_box(self, name: str) -> dict[str, float]:
        if name not in self.anchors:
            avail = ", ".join(sorted(self.anchors)) or "<none>"
            raise KeyError(
                f"Unknown anchor {name!r} on card {self._ctl_name!r} (available: {avail})"
            )
        return self.anchors[name]

    def _card_basis(self) -> tuple[np.ndarray, np.ndarray, float, float, float]:
        p_ul, p_ur, p_dl = self.points[0], self.points[1], self.points[2]
        vec_u = p_ur - p_ul
        vec_v = p_dl - p_ul
        len_u = float(np.linalg.norm(vec_u[:2]))
        len_v = float(np.linalg.norm(vec_v[:2]))
        angle = math.atan2(float(vec_u[1]), float(vec_u[0]))
        return vec_u, vec_v, len_u, len_v, angle

    def anchor_rect(
        self,
        name: str,
        buff: float = 0.04,
        color: str | None = None,
        stroke_width: float = 3.0,
        corner_radius: float = 0.06,
        fill_opacity: float = 0.0,
        **kwargs: Any,
    ) -> RoundedRectangle:
        """Return a crisp border aligned exactly to normalized anchor ``name``."""
        resolved_color = color if color is not None else _C.WARNING
        box = self._get_anchor_box(name)
        _, _, len_u, len_v, angle = self._card_basis()
        center = self.point_at(box["x"] + box["w"] / 2.0, box["y"] + box["h"] / 2.0)
        rect = RoundedRectangle(
            width=max(box["w"] * len_u + 2.0 * buff, 0.05),
            height=max(box["h"] * len_v + 2.0 * buff, 0.05),
            corner_radius=corner_radius,
            stroke_color=resolved_color,
            stroke_width=stroke_width,
            fill_color=resolved_color,
            fill_opacity=fill_opacity,
            **kwargs,
        )
        if abs(angle) > 1e-9:
            rect.rotate(angle)
        rect.move_to(center)
        rect._ctl_ignore_overlap = True
        rect._ctl_parent_card = self
        return rect

    def spotlight(
        self,
        name: str | list[str],
        color: str | None = None,
        dim_opacity: float | None = None,
        buff: float = 0.04,
        border_width: float = 3.0,
        z_index: float = 5.0,
    ) -> VGroup:
        """Return a 4-quadrant theme-native scrim mask bounded to the card + crisp highlight border."""
        resolved_color = color if color is not None else _C.WARNING
        if dim_opacity is None:
            resolved_dim_op = 0.55 if _ACTIVE_THEME.get("polarity") == "light_paper" else 0.65
        else:
            resolved_dim_op = float(dim_opacity)

        names = [name] if isinstance(name, str) else list(name)
        boxes = [self._get_anchor_box(n) for n in names]
        _, _, len_u, len_v, angle = self._card_basis()
        du = buff / max(len_u, 1e-6)
        dv = buff / max(len_v, 1e-6)
        u0 = max(0.0, min(b["x"] for b in boxes) - du)
        v0 = max(0.0, min(b["y"] for b in boxes) - dv)
        u1 = min(1.0, max(b["x"] + b["w"] for b in boxes) + du)
        v1 = min(1.0, max(b["y"] + b["h"] for b in boxes) + dv)

        def _quad(qa: float, qb: float, qc: float, qd: float) -> Polygon | None:
            if qc - qa <= 1e-6 or qd - qb <= 1e-6:
                return None
            return Polygon(
                self.point_at(qa, qb),
                self.point_at(qc, qb),
                self.point_at(qc, qd),
                self.point_at(qa, qd),
                fill_color=_C.SCRIM_BG,
                fill_opacity=resolved_dim_op,
                stroke_width=0.0,
            )

        parts: list[Mobject] = []
        for quad in (
            _quad(0.0, 0.0, 1.0, v0),
            _quad(0.0, v1, 1.0, 1.0),
            _quad(0.0, v0, u0, v1),
            _quad(u1, v0, 1.0, v1),
        ):
            if quad is not None:
                parts.append(quad)

        center = self.point_at((u0 + u1) / 2.0, (v0 + v1) / 2.0)
        border = RoundedRectangle(
            width=max((u1 - u0) * len_u, 0.05),
            height=max((v1 - v0) * len_v, 0.05),
            corner_radius=0.04,
            stroke_color=resolved_color,
            stroke_width=border_width,
            fill_opacity=0.0,
        )
        if abs(angle) > 1e-9:
            border.rotate(angle)
        border.move_to(center)
        parts.append(border)

        grp = VGroup(*parts)
        grp.set_z_index(z_index)
        grp._ctl_ignore_overlap = True
        grp._ctl_is_dim_mask = True
        grp._ctl_parent_card = self
        return grp

    def arrow_to(
        self,
        anchor_name: str,
        target_mobj: Mobject,
        side: np.ndarray = RIGHT,
        target_side: np.ndarray = LEFT,
        color: str | None = None,
        curved: bool = True,
        angle: float = -0.35,
        buff: float = 0.12,
        **kwargs: Any,
    ) -> VMobject:
        """Draw a ``CurvedArrow``/``Arrow`` from anchor edge directly to a Manim mobject."""
        resolved_color = color if color is not None else _C.PRIMARY
        box = self._get_anchor_box(anchor_name)
        u = box["x"] + box["w"] * (0.5 + 0.5 * float(side[0]))
        v = box["y"] + box["h"] * (0.5 - 0.5 * float(side[1]))
        start = self.point_at(u, v)
        end = target_mobj.get_edge_center(target_side)
        if curved:
            arrow: VMobject = CurvedArrow(start, end, angle=angle, color=resolved_color, **kwargs)
        else:
            arrow = Arrow(start, end, buff=buff, color=resolved_color, **kwargs)
        arrow._ctl_ignore_overlap = True
        arrow._ctl_parent_card = self
        return arrow

    def camera_zoom_to(
        self,
        anchor_name: str,
        camera_frame: Mobject,
        pad_factor: float = 1.35,
        min_frame_width: float = 3.2,
    ) -> Animation:
        """Return a ``MovingCameraScene`` zoom keeping the full 16:9 anchor above the caption band."""
        box = self._get_anchor_box(anchor_name)
        _, _, len_u, len_v, _ = self._card_basis()
        anchor_w = box["w"] * len_u
        anchor_h = box["h"] * len_v
        aspect = float(config.frame_width) / float(config.frame_height)
        target_w = min(
            float(config.frame_width),
            max(
                min_frame_width,
                anchor_w * pad_factor,
                (anchor_h * pad_factor / 0.84) * aspect,
            ),
        )
        target_h = target_w / aspect
        center = self.point_at(box["x"] + box["w"] / 2.0, box["y"] + box["h"] / 2.0)
        # Shift camera slightly down so zoomed anchor sits centered in the upper 86% safe band
        shifted = center - np.array([0.0, 0.07 * target_h, 0.0])
        return camera_frame.animate.set(width=target_w).move_to(shifted)

    def route_mobject(
        self,
        edge_id: str,
        color: str | None = None,
        stroke_width: float = 4.0,
    ) -> VMobject:
        """Project D2 ``routes[edge_id]`` normalized polyline into world-space ``VMobject``."""
        resolved_color = color if color is not None else _C.WARNING
        if edge_id not in self.routes:
            avail = ", ".join(sorted(self.routes)) or "<none>"
            raise KeyError(
                f"Unknown route {edge_id!r} on card {self._ctl_name!r} (available: {avail})"
            )
        pts = [self.point_at(pt[0], pt[1]) for pt in self.routes[edge_id]]
        mob = VMobject(color=resolved_color, stroke_width=stroke_width)
        if len(pts) >= 2:
            mob.set_points_as_corners(pts)
        mob._ctl_ignore_overlap = True
        mob._ctl_parent_card = self
        return mob

    def trace_route(
        self,
        edge_id: str,
        *,
        color: str | None = None,
        dot_color: str | None = None,
        stroke_width: float = 4.5,
        dot_radius: float = 0.10,
        run_time: float = 1.5,
        rate_func: Any = linear,
        z_index: float | None = None,
    ) -> tuple[VMobject, Dot, AnimationGroup]:
        """Trace a D2 route polyline with exact 90° corners and an arc-length-locked leading dot.

        Returns ``(route, dot, anim)`` ready for ``self.play(anim)``. Both ``route`` and
        ``dot`` are tagged ``_ctl_ignore_overlap = True`` and ``_ctl_parent_card = self``,
        layered cleanly above the card via ``z_index``, and introduced into the scene
        automatically (``introducer=True``) without requiring prior ``self.add(...)``.
        """
        resolved_color = color if color is not None else _C.WARNING
        if edge_id not in self.routes:
            avail = ", ".join(sorted(self.routes)) or "<none>"
            raise KeyError(
                f"Unknown route {edge_id!r} on card {self._ctl_name!r} (available: {avail})"
            )

        raw_pts = [self.point_at(pt[0], pt[1]) for pt in self.routes[edge_id]]
        # Deduplicate consecutive identical vertices so Cairo never gets zero-length segments
        pts: list[np.ndarray] = []
        for pt in raw_pts:
            arr = np.array(pt, dtype=float)
            if not pts or float(np.linalg.norm(arr - pts[-1])) > 1e-9:
                pts.append(arr)
        if len(pts) < 2:
            raise ValueError(
                f"Route {edge_id!r} on card {self._ctl_name!r} requires >= 2 distinct points "
                f"(got {len(raw_pts)})."
            )

        seg_lens = [float(np.linalg.norm(pts[i + 1] - pts[i])) for i in range(len(pts) - 1)]
        total_len = sum(seg_lens)
        cum_lens = [0.0]
        for sl in seg_lens:
            cum_lens.append(cum_lens[-1] + sl)

        def _slice_at(alpha: float) -> tuple[list[np.ndarray], np.ndarray]:
            a = max(0.0, min(1.0, float(alpha)))
            if a <= 0.0 or total_len <= 1e-9:
                return [pts[0], pts[0]], pts[0]
            if a >= 1.0:
                return pts, pts[-1]
            target = a * total_len
            for idx, sl in enumerate(seg_lens):
                if target <= cum_lens[idx + 1] or idx == len(seg_lens) - 1:
                    t = (target - cum_lens[idx]) / sl if sl > 1e-9 else 1.0
                    tip = pts[idx] + t * (pts[idx + 1] - pts[idx])
                    return pts[: idx + 1] + [tip], tip
            return pts, pts[-1]

        base_z = float(z_index) if z_index is not None else float(self.z_index) + 1.0
        route = VMobject(color=resolved_color, stroke_width=stroke_width)
        route.set_points_as_corners(pts)
        route.set_z_index(base_z)
        route._ctl_ignore_overlap = True
        route._ctl_parent_card = self

        dot = Dot(point=pts[0].copy(), radius=dot_radius, color=dot_color or resolved_color)
        dot.set_z_index(base_z + 0.1)
        dot._ctl_ignore_overlap = True
        dot._ctl_parent_card = self

        def _update_route(mob: VMobject, alpha: float) -> None:
            partial, _ = _slice_at(alpha)
            mob.set_points_as_corners(partial)

        def _update_dot(mob: Dot, alpha: float) -> None:
            _, tip = _slice_at(alpha)
            mob.move_to(tip)

        anim = AnimationGroup(
            UpdateFromAlphaFunc(route, _update_route, rate_func=rate_func, introducer=True),
            UpdateFromAlphaFunc(dot, _update_dot, rate_func=rate_func, introducer=True),
            run_time=run_time,
        )
        return route, dot, anim


def card_group(*mobs: Mobject) -> Group:
    """Group ``AnchorOverlayCard`` and ``VMobject`` callouts safely (never ``VGroup``)."""
    return Group(*mobs)


def swap_cards(old_card: Mobject, new_card: Mobject, run_time: float = 0.8) -> FadeTransform:
    """Cross-fade between two cards safely (avoids ``Transform`` shape assertions)."""
    return FadeTransform(old_card, new_card, run_time=run_time)


# ---------------------------------------------------------------------------
# 1.4b Pure-Manim SafeIcon (96 Bundled ISC Lucide VMobjects — ZERO SVGMobject)
# ---------------------------------------------------------------------------

_LUCIDE_CACHE: dict[str, Any] | None = None
_LUCIDE_CACHE_PATH: Path | None = None

_LUCIDE_ALIASES: dict[str, str] = {
    "check-circle": "check-circle-2",
    "alert": "alert-triangle",
    "warning": "alert-triangle",
    "funnel": "filter",
    "code": "code-2",
    "bar-chart": "bar-chart-3",
    "building": "building-2",
    "git-commit": "git-commit-horizontal",
}

_SVG_NUM_RE = re.compile(r"[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?")
_SVG_CMD_CHARS = frozenset("MmLlHhVvCcSsQqTtAaZz")


def _load_lucide_manifest() -> dict[str, Any]:
    """Load and cache ``assets/icons/lucide_paths.json`` once per resolved path."""
    global _LUCIDE_CACHE, _LUCIDE_CACHE_PATH
    path = resolve_icons_path().resolve()
    if _LUCIDE_CACHE is not None and _LUCIDE_CACHE_PATH == path:
        return _LUCIDE_CACHE
    if not path.is_file():
        raise FileNotFoundError(f"Bundled Lucide icon manifest not found at {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    _LUCIDE_CACHE = data
    _LUCIDE_CACHE_PATH = path
    return data


def list_icons() -> list[str]:
    """Return sorted names of all bundled Lucide icons in ``assets/icons/lucide_paths.json``."""
    manifest = _load_lucide_manifest()
    icons = manifest.get("icons") or {}
    return sorted(icons.keys())


class _SvgPathScanner:
    """Strict SVG 1.1 path scanner supporting compact arc flags and tightly packed floats."""

    def __init__(self, d: str) -> None:
        self.d = d
        self.n = len(d)
        self.pos = 0

    def skip_sep(self) -> None:
        while self.pos < self.n and self.d[self.pos] in " \t\r\n,":
            self.pos += 1

    def eof(self) -> bool:
        self.skip_sep()
        return self.pos >= self.n

    def peek_cmd(self) -> str | None:
        self.skip_sep()
        if self.pos < self.n and self.d[self.pos] in _SVG_CMD_CHARS:
            return self.d[self.pos]
        return None

    def read_cmd(self) -> str:
        self.skip_sep()
        ch = self.d[self.pos]
        self.pos += 1
        return ch

    def has_number(self) -> bool:
        self.skip_sep()
        if self.pos >= self.n:
            return False
        ch = self.d[self.pos]
        return ch.isdigit() or ch in "+-."

    def read_number(self) -> float:
        self.skip_sep()
        m = _SVG_NUM_RE.match(self.d, self.pos)
        if m is None:
            raise ValueError(f"Expected SVG number at offset {self.pos} in path {self.d!r}")
        self.pos = m.end()
        return float(m.group(0))

    def read_flag(self) -> int:
        self.skip_sep()
        if self.pos >= self.n or self.d[self.pos] not in ("0", "1"):
            raise ValueError(
                f"Expected SVG arc flag ('0' or '1') at offset {self.pos} in path {self.d!r}"
            )
        val = int(self.d[self.pos])
        self.pos += 1
        return val


def _svg_vec_angle(ux: float, uy: float, vx: float, vy: float) -> float:
    dot = ux * vx + uy * vy
    mag = math.hypot(ux, uy) * math.hypot(vx, vy)
    if mag <= 1e-12:
        return 0.0
    cos_val = max(-1.0, min(1.0, dot / mag))
    ang = math.acos(cos_val)
    if ux * vy - uy * vx < 0.0:
        ang = -ang
    return ang


def _arc_to_cubic_beziers(
    x1: float,
    y1: float,
    rx: float,
    ry: float,
    x_rot_deg: float,
    large_arc: int,
    sweep: int,
    x2: float,
    y2: float,
) -> list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]]:
    """Convert SVG elliptical arc to exact cubic Bézier segments (W3C SVG F.6.5/F.6.6)."""
    if abs(x2 - x1) < 1e-9 and abs(y2 - y1) < 1e-9:
        return []
    rx = abs(rx)
    ry = abs(ry)
    if rx < 1e-9 or ry < 1e-9:
        # Degenerate arc -> straight line represented as cubic
        p1 = (x1 + (x2 - x1) / 3.0, y1 + (y2 - y1) / 3.0)
        p2 = (x1 + 2.0 * (x2 - x1) / 3.0, y1 + 2.0 * (y2 - y1) / 3.0)
        return [(p1, p2, (x2, y2))]

    phi = math.radians(x_rot_deg)
    cos_p = math.cos(phi)
    sin_p = math.sin(phi)

    dx2 = (x1 - x2) / 2.0
    dy2 = (y1 - y2) / 2.0
    x1p = cos_p * dx2 + sin_p * dy2
    y1p = -sin_p * dx2 + cos_p * dy2

    # F.6.6.3 Ensure radii are large enough
    rx_sq = rx * rx
    ry_sq = ry * ry
    x1p_sq = x1p * x1p
    y1p_sq = y1p * y1p
    lam = x1p_sq / rx_sq + y1p_sq / ry_sq
    if lam > 1.0:
        s = math.sqrt(lam)
        rx *= s
        ry *= s
        rx_sq = rx * rx
        ry_sq = ry * ry

    num = max(0.0, rx_sq * ry_sq - rx_sq * y1p_sq - ry_sq * x1p_sq)
    den = rx_sq * y1p_sq + ry_sq * x1p_sq
    coef = math.sqrt(num / den) if den > 1e-12 else 0.0
    if large_arc == sweep:
        coef = -coef
    cxp = coef * (rx * y1p / ry)
    cyp = coef * (-ry * x1p / rx)

    cx = cos_p * cxp - sin_p * cyp + (x1 + x2) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y1 + y2) / 2.0

    ux = (x1p - cxp) / rx
    uy = (y1p - cyp) / ry
    vx = (-x1p - cxp) / rx
    vy = (-y1p - cyp) / ry

    theta1 = _svg_vec_angle(1.0, 0.0, ux, uy)
    dtheta = _svg_vec_angle(ux, uy, vx, vy)
    if sweep == 0 and dtheta > 0.0:
        dtheta -= 2.0 * math.pi
    elif sweep == 1 and dtheta < 0.0:
        dtheta += 2.0 * math.pi

    n_segs = max(1, math.ceil(abs(dtheta) / (math.pi / 2.0)))
    seg_d = dtheta / n_segs
    alpha = (4.0 / 3.0) * math.tan(seg_d / 4.0)

    def _map_pt(px: float, py: float) -> tuple[float, float]:
        sx = rx * px
        sy = ry * py
        return (cos_p * sx - sin_p * sy + cx, sin_p * sx + cos_p * sy + cy)

    cubics: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]] = []
    for k in range(n_segs):
        t0 = theta1 + k * seg_d
        t1 = t0 + seg_d
        c0, s0 = math.cos(t0), math.sin(t0)
        c1, s1 = math.cos(t1), math.sin(t1)
        h1 = _map_pt(c0 - alpha * s0, s0 + alpha * c0)
        h2 = _map_pt(c1 + alpha * s1, s1 - alpha * c1)
        end_p = (x2, y2) if k == n_segs - 1 else _map_pt(c1, s1)
        cubics.append((h1, h2, end_p))
    return cubics


def _build_svg_path_vmobject(
    d: str,
    pt_fn: Callable[[float, float], np.ndarray],
    style_kwargs: dict[str, Any],
) -> VMobject:
    """Compile an SVG ``d`` attribute string into a native Manim ``VMobject``."""
    vm = VMobject(**style_kwargs)
    scanner = _SvgPathScanner(d)
    cx, cy = 0.0, 0.0
    sx, sy = 0.0, 0.0
    last_cubic: tuple[float, float] | None = None
    last_quad: tuple[float, float] | None = None
    prev_cmd = ""
    cmd = ""

    while not scanner.eof():
        next_cmd = scanner.peek_cmd()
        if next_cmd is not None:
            cmd = scanner.read_cmd()
        elif not cmd:
            raise ValueError(f"SVG path must begin with a command: {d!r}")

        if cmd in ("M", "m"):
            x = scanner.read_number()
            y = scanner.read_number()
            if cmd == "m":
                cx += x
                cy += y
            else:
                cx, cy = x, y
            sx, sy = cx, cy
            vm.start_new_path(pt_fn(cx, cy))
            last_cubic = None
            last_quad = None
            prev_cmd = cmd
            # Implicit subsequent coordinate pairs behave as L/l
            cmd = "l" if cmd == "m" else "L"
        elif cmd in ("L", "l"):
            x = scanner.read_number()
            y = scanner.read_number()
            if cmd == "l":
                cx += x
                cy += y
            else:
                cx, cy = x, y
            vm.add_line_to(pt_fn(cx, cy))
            last_cubic = None
            last_quad = None
            prev_cmd = cmd
        elif cmd in ("H", "h"):
            x = scanner.read_number()
            cx = cx + x if cmd == "h" else x
            vm.add_line_to(pt_fn(cx, cy))
            last_cubic = None
            last_quad = None
            prev_cmd = cmd
        elif cmd in ("V", "v"):
            y = scanner.read_number()
            cy = cy + y if cmd == "v" else y
            vm.add_line_to(pt_fn(cx, cy))
            last_cubic = None
            last_quad = None
            prev_cmd = cmd
        elif cmd in ("C", "c"):
            x1 = scanner.read_number()
            y1 = scanner.read_number()
            x2 = scanner.read_number()
            y2 = scanner.read_number()
            x = scanner.read_number()
            y = scanner.read_number()
            if cmd == "c":
                x1, y1 = cx + x1, cy + y1
                x2, y2 = cx + x2, cy + y2
                x, y = cx + x, cy + y
            vm.add_cubic_bezier_curve_to(pt_fn(x1, y1), pt_fn(x2, y2), pt_fn(x, y))
            last_cubic = (x2, y2)
            last_quad = None
            cx, cy = x, y
            prev_cmd = cmd
        elif cmd in ("S", "s"):
            if prev_cmd in ("C", "c", "S", "s") and last_cubic is not None:
                x1 = 2.0 * cx - last_cubic[0]
                y1 = 2.0 * cy - last_cubic[1]
            else:
                x1, y1 = cx, cy
            x2 = scanner.read_number()
            y2 = scanner.read_number()
            x = scanner.read_number()
            y = scanner.read_number()
            if cmd == "s":
                x2, y2 = cx + x2, cy + y2
                x, y = cx + x, cy + y
            vm.add_cubic_bezier_curve_to(pt_fn(x1, y1), pt_fn(x2, y2), pt_fn(x, y))
            last_cubic = (x2, y2)
            last_quad = None
            cx, cy = x, y
            prev_cmd = cmd
        elif cmd in ("Q", "q"):
            qx = scanner.read_number()
            qy = scanner.read_number()
            x = scanner.read_number()
            y = scanner.read_number()
            if cmd == "q":
                qx, qy = cx + qx, cy + qy
                x, y = cx + x, cy + y
            h1x = cx + (2.0 / 3.0) * (qx - cx)
            h1y = cy + (2.0 / 3.0) * (qy - cy)
            h2x = x + (2.0 / 3.0) * (qx - x)
            h2y = y + (2.0 / 3.0) * (qy - y)
            vm.add_cubic_bezier_curve_to(pt_fn(h1x, h1y), pt_fn(h2x, h2y), pt_fn(x, y))
            last_quad = (qx, qy)
            last_cubic = None
            cx, cy = x, y
            prev_cmd = cmd
        elif cmd in ("T", "t"):
            if prev_cmd in ("Q", "q", "T", "t") and last_quad is not None:
                qx = 2.0 * cx - last_quad[0]
                qy = 2.0 * cy - last_quad[1]
            else:
                qx, qy = cx, cy
            x = scanner.read_number()
            y = scanner.read_number()
            if cmd == "t":
                x, y = cx + x, cy + y
            h1x = cx + (2.0 / 3.0) * (qx - cx)
            h1y = cy + (2.0 / 3.0) * (qy - cy)
            h2x = x + (2.0 / 3.0) * (qx - x)
            h2y = y + (2.0 / 3.0) * (qy - y)
            vm.add_cubic_bezier_curve_to(pt_fn(h1x, h1y), pt_fn(h2x, h2y), pt_fn(x, y))
            last_quad = (qx, qy)
            last_cubic = None
            cx, cy = x, y
            prev_cmd = cmd
        elif cmd in ("A", "a"):
            rx = scanner.read_number()
            ry = scanner.read_number()
            x_rot = scanner.read_number()
            large_arc = scanner.read_flag()
            sweep = scanner.read_flag()
            x = scanner.read_number()
            y = scanner.read_number()
            if cmd == "a":
                x, y = cx + x, cy + y
            for h1, h2, end_p in _arc_to_cubic_beziers(
                cx, cy, rx, ry, x_rot, large_arc, sweep, x, y
            ):
                vm.add_cubic_bezier_curve_to(
                    pt_fn(h1[0], h1[1]),
                    pt_fn(h2[0], h2[1]),
                    pt_fn(end_p[0], end_p[1]),
                )
            last_cubic = None
            last_quad = None
            cx, cy = x, y
            prev_cmd = cmd
        elif cmd in ("Z", "z"):
            if math.hypot(cx - sx, cy - sy) > 1e-9:
                vm.add_line_to(pt_fn(sx, sy))
            cx, cy = sx, sy
            last_cubic = None
            last_quad = None
            prev_cmd = cmd
            cmd = ""
        else:
            raise ValueError(f"Unsupported SVG path command {cmd!r} in {d!r}")

    return vm


def _parse_svg_points(raw: Any) -> list[tuple[float, float]]:
    if isinstance(raw, str):
        nums = [float(m.group(0)) for m in _SVG_NUM_RE.finditer(raw)]
        return [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
    return [(float(p[0]), float(p[1])) for p in raw]


def _build_lucide_primitive(
    prim: dict[str, Any],
    pt_fn: Callable[[float, float], np.ndarray],
    scale: float,
    style_kwargs: dict[str, Any],
) -> VMobject:
    ptype = str(prim["type"]).lower()
    if ptype == "path":
        return _build_svg_path_vmobject(str(prim["d"]), pt_fn, style_kwargs)
    if ptype == "line":
        vm = VMobject(**style_kwargs)
        vm.start_new_path(pt_fn(float(prim["x1"]), float(prim["y1"])))
        vm.add_line_to(pt_fn(float(prim["x2"]), float(prim["y2"])))
        return vm
    if ptype in ("polyline", "polygon"):
        pts = _parse_svg_points(prim["points"])
        corners = [pt_fn(x, y) for x, y in pts]
        if ptype == "polygon" and len(corners) >= 2:
            corners.append(corners[0])
        vm = VMobject(**style_kwargs)
        if len(corners) >= 2:
            vm.set_points_as_corners(corners)
        return vm
    if ptype == "circle":
        mob: VMobject = Circle(radius=max(float(prim["r"]) * scale, 1e-4), **style_kwargs)
        mob.move_to(pt_fn(float(prim["cx"]), float(prim["cy"])))
        return mob
    if ptype == "ellipse":
        rx = max(float(prim["rx"]) * scale, 1e-4)
        ry = max(float(prim["ry"]) * scale, 1e-4)
        mob = Circle(radius=1.0, **style_kwargs)
        mob.stretch(rx, 0)
        mob.stretch(ry, 1)
        mob.move_to(pt_fn(float(prim["cx"]), float(prim["cy"])))
        return mob
    if ptype == "rect":
        w = max(float(prim["width"]) * scale, 1e-4)
        h = max(float(prim["height"]) * scale, 1e-4)
        rx_raw = float(prim.get("rx", 0.0) or 0.0)
        cr = min(rx_raw, float(prim["width"]) / 2.0, float(prim["height"]) / 2.0) * scale
        if cr > 1e-5:
            mob = RoundedRectangle(width=w, height=h, corner_radius=cr, **style_kwargs)
        else:
            mob = Rectangle(width=w, height=h, **style_kwargs)
        cx = float(prim["x"]) + float(prim["width"]) / 2.0
        cy = float(prim["y"]) + float(prim["height"]) / 2.0
        mob.move_to(pt_fn(cx, cy))
        return mob
    raise ValueError(f"Unsupported Lucide primitive type: {ptype!r}")


def SafeIcon(
    name: str,
    *,
    color: str | None = None,
    size: float = 0.42,
    stroke_width: float = 2.4,
    opacity: float = 1.0,
) -> VGroup:
    """Construct a pure-Manim ``VMobject`` vector icon from bundled Lucide stroke paths.

    Uses zero ``SVGMobject`` calls (100% ``CTL006``-clean, zero ``IMAGE_BUDGET`` slots,
    supports ``Create()`` animation and ``.animate.set_color()``).
    """
    resolved_color = color if color is not None else _C.INK
    manifest = _load_lucide_manifest()
    icons: dict[str, Any] = manifest.get("icons") or {}
    key = name.strip().lower().replace("_", "-")
    key = _LUCIDE_ALIASES.get(key, key)
    if key not in icons:
        all_keys = sorted(icons.keys())
        matches = difflib.get_close_matches(key, all_keys, n=5)
        sample = ", ".join(matches if matches else all_keys[:8])
        label = "Close matches" if matches else "Sample available icons"
        raise KeyError(f"Unknown SafeIcon {name!r}. {label}: {sample}")

    vb = manifest.get("viewBox") or [0, 0, 24, 24]
    vb_x, vb_y, vb_w, vb_h = (float(vb[0]), float(vb[1]), float(vb[2]), float(vb[3]))
    cx0 = vb_x + vb_w / 2.0
    cy0 = vb_y + vb_h / 2.0
    scale = float(size) / max(vb_w, vb_h, 1e-6)

    def _pt(x: float, y: float) -> np.ndarray:
        return np.array([(x - cx0) * scale, (cy0 - y) * scale, 0.0])

    style_kwargs: dict[str, Any] = {
        "fill_opacity": 0.0,
        "stroke_color": resolved_color,
        "stroke_width": stroke_width,
        "stroke_opacity": opacity,
        "joint_type": LineJointType.ROUND,
        "cap_style": CapStyleType.ROUND,
    }
    parts = [
        _build_lucide_primitive(prim, _pt, scale, style_kwargs)
        for prim in icons[key].get("primitives", [])
    ]
    grp = VGroup(*parts)
    grp._ctl_name = f"icon:{key}"
    return grp


# ---------------------------------------------------------------------------
# 1.4c Theme-Native CinemaKit Components & Kinetic Choreography
# ---------------------------------------------------------------------------


class Ease:
    """Curated broadcast motion-design easing functions (``t in [0, 1] -> float``)."""

    @staticmethod
    def out_cubic(t: float) -> float:
        return 1.0 - (1.0 - t) ** 3

    @staticmethod
    def in_cubic(t: float) -> float:
        return t**3

    @staticmethod
    def out_expo(t: float) -> float:
        return 1.0 if t >= 1.0 else 1.0 - (2.0 ** (-10.0 * t))

    @staticmethod
    def out_back(t: float) -> float:
        # Damped subtle ~1.035x settle (c1=1.15, crisp editorial feel)
        c1 = 1.15
        c3 = c1 + 1.0
        return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)

    @staticmethod
    def in_out_cubic(t: float) -> float:
        return 4.0 * (t**3) if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0

    @staticmethod
    def snap(t: float) -> float:
        return 1.0 - (1.0 - t) ** 4


def enter(
    mob: Mobject,
    direction: np.ndarray = UP * 0.18,
    *,
    scale: float = 0.97,
    run_time: float = 0.45,
    rate_func: Callable[[float], float] = Ease.out_cubic,
) -> Animation:
    """Broadcast kinetic entrance combining subtle directional glide + micro-scale settle."""
    return FadeIn(mob, shift=direction, scale=scale, run_time=run_time, rate_func=rate_func)


def exit_mob(
    mob: Mobject,
    direction: np.ndarray = DOWN * 0.14,
    *,
    scale: float = 0.98,
    run_time: float = 0.30,
    rate_func: Callable[[float], float] = Ease.in_cubic,
) -> Animation:
    """Broadcast kinetic exit combining crisp directional departure + micro-scale."""
    return FadeOut(mob, shift=direction, scale=scale, run_time=run_time, rate_func=rate_func)


def stagger_enter(
    mobs: Sequence[Mobject],
    *,
    lag_ratio: float = 0.12,
    direction: np.ndarray = UP * 0.18,
    scale: float = 0.97,
    run_time: float = 0.60,
    rate_func: Callable[[float], float] = Ease.out_cubic,
) -> LaggedStart:
    """Staggered kinetic entrance across a sequence of cards or visual elements."""
    return LaggedStart(
        *(enter(m, direction=direction, scale=scale, rate_func=rate_func) for m in mobs),
        lag_ratio=lag_ratio,
        run_time=run_time,
    )


def StageGlow(
    radius: float = 2.6,
    color: str | None = None,
    peak_opacity: float = 0.14,
    rings: int = 5,
    z_index: float = -10.0,
) -> VGroup:
    """Lightweight concentric translucent Cairo ambient wash (zero ``IMAGE_BUDGET`` slots)."""
    resolved_color = color if color is not None else _C.PRIMARY
    eff_peak = float(peak_opacity)
    if _ACTIVE_THEME.get("polarity") == "light_paper":
        eff_peak = min(eff_peak, 0.08)
    n_rings = max(1, int(rings))
    norm = max(n_rings * 0.35, 1.0)
    circles: list[Circle] = []
    # Draw outer-to-inner for clean compositing
    for i in range(n_rings - 1, -1, -1):
        r_i = float(radius) * (i + 1) / n_rings
        op_i = eff_peak * ((1.0 - i / n_rings) ** 1.8) / norm
        circles.append(
            Circle(
                radius=r_i,
                fill_color=resolved_color,
                fill_opacity=op_i,
                stroke_width=0.0,
            )
        )
    grp = VGroup(*circles)
    grp.set_z_index(z_index)
    grp._ctl_is_backdrop = True
    grp._ctl_ignore_overlap = True
    grp._ctl_name = f"stage_glow:{resolved_color}"
    return grp


def _build_glass_box_layers(
    width: float,
    height: float,
    *,
    corner_radius: float,
    fill_color: str,
    fill_opacity: float,
    border_color: str,
    accent_color: str,
    glow: bool,
    border_width: float = 1.6,
) -> tuple[RoundedRectangle, VMobject | None, RoundedRectangle, VMobject]:
    """Construct theme-native card chrome (``chalk_outline`` / ``vellum_drafting`` / ``editorial_paper``).

    Returns ``(bg, depth_or_none, border, top_rule)`` with zero neon halos and zero white sheen.
    """
    _ = glow  # V6 disables neon double-stroke halos across all 3 themes
    sub_engines = _ACTIVE_THEME.get("sub_engines") or {}
    chrome_mode = str(sub_engines.get("card_chrome") or "chalk_outline")

    max_cr_by_mode = {
        "chalk_outline": 0.08,
        "vellum_drafting": 0.04,
        "editorial_paper": 0.02,
    }
    cr_cap = max_cr_by_mode.get(chrome_mode, 0.08)
    cr = min(float(corner_radius), cr_cap, width / 2.0 - 0.01, height / 2.0 - 0.01)
    cr = max(0.02, cr)

    if chrome_mode == "vellum_drafting":
        eff_fill_opacity = max(float(fill_opacity), 0.98)
        eff_border_w = min(float(border_width), 1.4)
        bg = RoundedRectangle(
            width=width,
            height=height,
            corner_radius=cr,
            fill_color=fill_color,
            fill_opacity=eff_fill_opacity,
            stroke_width=0.0,
        )
        depth_layer: VMobject | None = RoundedRectangle(
            width=width,
            height=height,
            corner_radius=cr,
            fill_color=_C.INK,
            fill_opacity=0.06,
            stroke_width=0.0,
        ).shift(np.array([0.04, -0.05, 0.0]))
        depth_layer.set_z_index(-0.1)
        depth_layer._ctl_ignore_overlap = True
        border = RoundedRectangle(
            width=width,
            height=height,
            corner_radius=cr,
            fill_opacity=0.0,
            stroke_color=border_color,
            stroke_width=eff_border_w,
        )
        top_rule: VMobject = VMobject()
        top_rule._ctl_ignore_overlap = True
        return bg, depth_layer, border, top_rule

    if chrome_mode == "editorial_paper":
        eff_fill_opacity = max(float(fill_opacity), 0.98)
        eff_border_w = min(float(border_width), 1.2)
        bg = RoundedRectangle(
            width=width,
            height=height,
            corner_radius=cr,
            fill_color=fill_color,
            fill_opacity=eff_fill_opacity,
            stroke_width=0.0,
        )
        depth_layer = RoundedRectangle(
            width=width,
            height=height,
            corner_radius=cr,
            fill_color=_C.INK,
            fill_opacity=0.05,
            stroke_width=0.0,
        ).shift(np.array([0.03, -0.04, 0.0]))
        depth_layer.set_z_index(-0.1)
        depth_layer._ctl_ignore_overlap = True
        border = RoundedRectangle(
            width=width,
            height=height,
            corner_radius=cr,
            fill_opacity=0.0,
            stroke_color=border_color,
            stroke_width=eff_border_w,
        )
        rule_half_w = max(0.05, width / 2.0 - cr)
        top_rule = Line(
            np.array([-rule_half_w, height / 2.0 - 0.015, 0.0]),
            np.array([rule_half_w, height / 2.0 - 0.015, 0.0]),
            stroke_color=accent_color or _C.INK,
            stroke_opacity=0.95,
            stroke_width=2.0,
        )
        top_rule._ctl_ignore_overlap = True
        return bg, depth_layer, border, top_rule

    # Default: chalk_outline (warm_chalkboard) — dry matte slate surface, zero neon halo
    eff_fill_opacity = max(float(fill_opacity), 0.96)
    bg = RoundedRectangle(
        width=width,
        height=height,
        corner_radius=cr,
        fill_color=fill_color,
        fill_opacity=eff_fill_opacity,
        stroke_width=0.0,
    )
    border = RoundedRectangle(
        width=width,
        height=height,
        corner_radius=cr,
        fill_opacity=0.0,
        stroke_color=border_color,
        stroke_width=border_width,
    )
    hairline_half_w = max(0.05, width / 2.0 - cr)
    top_rule = Line(
        np.array([-hairline_half_w, height / 2.0 - 0.015, 0.0]),
        np.array([hairline_half_w, height / 2.0 - 0.015, 0.0]),
        stroke_color=_C.INK,
        stroke_opacity=0.08,
        stroke_width=1.0,
    )
    top_rule._ctl_ignore_overlap = True
    return bg, None, border, top_rule


_build_card_chrome_layers = _build_glass_box_layers


class GlassCard(VGroup):
    """Theme-native broadcast card with accent rule and ``CTL015``-safe index-0 ``self.bg``."""

    def __init__(
        self,
        title: str,
        body: str | Mobject | Sequence[str] | None = None,
        *,
        icon: str | Mobject | None = None,
        eyebrow: str | None = None,
        accent_color: str | None = None,
        width: float = 3.8,
        height: float | None = None,
        corner_radius: float = 0.08,
        fill_color: str | None = None,
        fill_opacity: float = 0.96,
        border_color: str | None = None,
        accent_edge: Literal["top", "left", "none"] = "top",
        glow: bool = False,
        title_font_size: float = 26,
        body_font_size: float = 21,
        font: str | None = None,
        padding: float = 0.28,
    ) -> None:
        super().__init__()
        resolved_accent = accent_color if accent_color is not None else _C.PRIMARY
        resolved_fill = fill_color if fill_color is not None else _C.CARD_BG
        resolved_border = border_color if border_color is not None else _C.CARD_BORDER
        body_font = _active_body_font()
        resolved_font = font if font is not None else body_font
        self._accent_color = resolved_accent
        inner_w = max(0.8, float(width) - 2.0 * float(padding))

        rows: list[Mobject] = []
        self.eyebrow_mob: Mobject | None = None
        if eyebrow:
            eb = ProseText(eyebrow.upper(), font_size=15, color=resolved_accent, font=body_font)
            if eb.width > inner_w:
                eb.scale_to_fit_width(inner_w)
            self.eyebrow_mob = eb
            rows.append(eb)

        title_kwargs: dict[str, Any] = {}
        if resolved_font in ("Inter", "IBM Plex Sans", "Source Serif 4"):
            title_kwargs["weight"] = "SEMIBOLD"
        title_mob = ProseText(
            title, font_size=title_font_size, color=_C.INK, font=resolved_font, **title_kwargs
        )
        self.title_mob: Mobject = title_mob

        header_parts: list[Mobject] = []
        self.icon_mob: Mobject | None = None
        if icon is not None:
            ic_mob = (
                SafeIcon(icon, color=resolved_accent, size=0.32) if isinstance(icon, str) else icon
            )
            self.icon_mob = ic_mob
            header_parts.append(ic_mob)
        header_parts.append(title_mob)
        header_row = VGroup(*header_parts).arrange(RIGHT, buff=0.14, aligned_edge=ORIGIN)
        if header_row.width > inner_w:
            header_row.scale_to_fit_width(inner_w)
        rows.append(header_row)

        self.body_mob: Mobject | None = None
        if body is not None:
            if isinstance(body, Mobject):
                b_mob = body
                if b_mob.width > inner_w:
                    b_mob.scale_to_fit_width(inner_w)
            elif isinstance(body, str):
                wrap_chars = max(14, int(inner_w * 9.5))
                wrapped_lines: list[str] = []
                for para in body.splitlines():
                    if not para.strip():
                        continue
                    wrapped_lines.extend(textwrap.wrap(para, width=wrap_chars) or [para])
                line_mobs = [
                    ProseText(ln, font_size=body_font_size, color=_C.MUTED, font=resolved_font)
                    for ln in wrapped_lines
                ]
                b_mob = VGroup(*line_mobs).arrange(DOWN, aligned_edge=LEFT, buff=0.08)
                if b_mob.width > inner_w:
                    b_mob.scale_to_fit_width(inner_w)
            else:
                wrap_chars = max(14, int(inner_w * 8.8))
                item_mobs: list[Mobject] = []
                for item in body:
                    lines = textwrap.wrap(str(item), width=wrap_chars) or [str(item)]
                    text_str = "\n".join([f"•  {lines[0]}"] + [f"   {ln}" for ln in lines[1:]])
                    item_mobs.append(
                        ProseText(
                            text_str, font_size=body_font_size, color=_C.MUTED, font=resolved_font
                        )
                    )
                b_mob = VGroup(*item_mobs).arrange(DOWN, aligned_edge=LEFT, buff=0.10)
                if b_mob.width > inner_w:
                    b_mob.scale_to_fit_width(inner_w)
            self.body_mob = b_mob
            rows.append(b_mob)

        self.content = VGroup(*rows).arrange(DOWN, aligned_edge=LEFT, buff=0.14)
        box_h = max(
            float(height or 0.0),
            float(self.content.height)
            + 2.0 * float(padding)
            + (0.08 if accent_edge == "top" else 0.0),
        )

        self.bg, self.glow, self.border, self.sheen = _build_card_chrome_layers(
            float(width),
            box_h,
            corner_radius=corner_radius,
            fill_color=resolved_fill,
            fill_opacity=fill_opacity,
            border_color=resolved_border,
            accent_color=resolved_accent,
            glow=glow,
        )

        self.accent_bar: RoundedRectangle | None = None
        if accent_edge == "top":
            self.accent_bar = RoundedRectangle(
                width=float(width) * 0.42,
                height=0.045,
                corner_radius=0.02,
                fill_color=resolved_accent,
                fill_opacity=0.95,
                stroke_width=0.0,
            ).move_to(np.array([0.0, box_h / 2.0 - 0.0225, 0.0]))
        elif accent_edge == "left":
            bar_h = max(0.2, box_h - 2.0 * min(corner_radius, box_h / 3.0))
            self.accent_bar = RoundedRectangle(
                width=0.055,
                height=bar_h,
                corner_radius=0.02,
                fill_color=resolved_accent,
                fill_opacity=0.95,
                stroke_width=0.0,
            ).move_to(np.array([-float(width) / 2.0 + 0.04, 0.0, 0.0]))

        left_pad = float(padding) + (0.06 if accent_edge == "left" else 0.0)
        self.content.move_to(
            np.array(
                [
                    -float(width) / 2.0 + left_pad + self.content.width / 2.0,
                    -0.02 if accent_edge == "top" else 0.0,
                    0.0,
                ]
            )
        )

        # Strict z-order: self.bg MUST sit at index 0 for CTL015 container detection
        self.add(self.bg)
        if self.glow is not None:
            self.add(self.glow)
        self.add(self.border, self.sheen)
        if self.accent_bar is not None:
            self.add(self.accent_bar)
        self.add(self.content)
        self._ctl_name = f"glass_card:{title[:24]}"

    def pulse_border(self, color: str | None = None, run_time: float = 0.6) -> Animation:
        """Return a ``CTL015``-clean border circumscribe pulse around ``self.border``."""
        return Circumscribe(
            self.border,
            color=color or self._accent_color,
            fade_out=True,
            run_time=run_time,
        )


class MetricStatCard(VGroup):
    """Theme-native hero KPI card featuring oversized tabular numeral + eyebrow + optional delta."""

    def __init__(
        self,
        value: str | float,
        label: str = "",
        *,
        eyebrow: str | None = None,
        delta: str | None = None,
        delta_color: str | None = None,
        icon: str | Mobject | None = None,
        accent_color: str | None = None,
        width: float = 3.2,
        height: float | None = None,
        corner_radius: float = 0.08,
        value_font_size: float = 44,
        label_font_size: float = 21,
        num_decimal_places: int | None = None,
        unit: str | None = None,
        glow: bool = False,
    ) -> None:
        super().__init__()
        resolved_accent = accent_color if accent_color is not None else _C.WARNING
        body_font = _active_body_font()
        self._accent_color = resolved_accent
        padding = 0.26
        inner_w = max(0.8, float(width) - 2.0 * padding)

        rows: list[Mobject] = []
        self.eyebrow_mob: Mobject | None = None
        self.icon_mob: Mobject | None = None

        if eyebrow or icon is not None:
            top_items: list[Mobject] = []
            if eyebrow:
                eb = ProseText(eyebrow.upper(), font_size=14, color=_C.MUTED, font=body_font)
                self.eyebrow_mob = eb
                top_items.append(eb)
            if icon is not None:
                ic = (
                    SafeIcon(icon, color=resolved_accent, size=0.30)
                    if isinstance(icon, str)
                    else icon
                )
                self.icon_mob = ic
                top_items.append(ic)
            top_row = VGroup(*top_items)
            if len(top_items) == 2:
                max_eb_w = max(0.5, inner_w - top_items[1].width - 0.16)
                if top_items[0].width > max_eb_w:
                    top_items[0].scale_to_fit_width(max_eb_w)
                top_items[0].move_to(
                    np.array([-inner_w / 2.0 + top_items[0].width / 2.0, 0.0, 0.0])
                )
                top_items[1].move_to(np.array([inner_w / 2.0 - top_items[1].width / 2.0, 0.0, 0.0]))
            else:
                if top_row.width > inner_w:
                    top_row.scale_to_fit_width(inner_w)
                top_row.move_to(np.array([-inner_w / 2.0 + top_row.width / 2.0, 0.0, 0.0]))
            rows.append(top_row)

        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and num_decimal_places is not None
        ):
            val_mob: Mobject = SafeDecimal(
                float(value),
                num_decimal_places=num_decimal_places,
                unit=unit,
                font_size=value_font_size,
                color=resolved_accent,
            )
            self._backed_decimal: SafeDecimal | None = val_mob
        else:
            val_text = f"{value}{unit}" if unit else str(value)
            val_mob = ProseText(
                val_text,
                font_size=value_font_size,
                color=resolved_accent,
                font=body_font,
                weight="BOLD",
            )
            self._backed_decimal = None
        if val_mob.width > inner_w:
            val_mob.scale_to_fit_width(inner_w)
        self.value_mob: Mobject = val_mob
        rows.append(val_mob)

        self.label_mob: Mobject | None = None
        self.delta_mob: Mobject | None = None
        bottom_parts: list[Mobject] = []
        if label:
            lbl = ProseText(label, font_size=label_font_size, color=_C.INK, font=body_font)
            self.label_mob = lbl
            bottom_parts.append(lbl)
        if delta:
            d_col = delta_color or _C.POSITIVE
            d_txt = ProseText(delta, font_size=15, color=d_col, font=body_font, weight="SEMIBOLD")
            d_pill = RoundedRectangle(
                width=d_txt.width + 0.22,
                height=max(0.28, d_txt.height + 0.12),
                corner_radius=0.04,
                fill_color=_C.CARD_BG_ELEVATED,
                fill_opacity=0.96,
                stroke_color=d_col,
                stroke_width=1.4,
            )
            d_txt.move_to(d_pill.get_center())
            d_grp = VGroup(d_pill, d_txt)
            self.delta_mob = d_grp
            bottom_parts.append(d_grp)
        if bottom_parts:
            bottom_row = VGroup(*bottom_parts).arrange(RIGHT, buff=0.14, aligned_edge=ORIGIN)
            if bottom_row.width > inner_w:
                bottom_row = VGroup(*bottom_parts).arrange(DOWN, aligned_edge=LEFT, buff=0.10)
                if bottom_row.width > inner_w:
                    bottom_row.scale_to_fit_width(inner_w)
            rows.append(bottom_row)

        self.content = VGroup(*rows).arrange(DOWN, aligned_edge=LEFT, buff=0.14)
        box_h = max(float(height or 0.0), float(self.content.height) + 2.0 * padding + 0.08)

        self.bg, self.glow, self.border, self.sheen = _build_card_chrome_layers(
            float(width),
            box_h,
            corner_radius=corner_radius,
            fill_color=_C.CARD_BG,
            fill_opacity=0.96,
            border_color=_C.CARD_BORDER,
            accent_color=resolved_accent,
            glow=glow,
        )
        self.accent_bar = RoundedRectangle(
            width=float(width) * 0.42,
            height=0.045,
            corner_radius=0.02,
            fill_color=resolved_accent,
            fill_opacity=0.95,
            stroke_width=0.0,
        ).move_to(np.array([0.0, box_h / 2.0 - 0.0225, 0.0]))

        self.content.move_to(
            np.array([-float(width) / 2.0 + padding + self.content.width / 2.0, -0.02, 0.0])
        )

        self.add(self.bg)
        if self.glow is not None:
            self.add(self.glow)
        self.add(self.border, self.sheen, self.accent_bar, self.content)
        self._ctl_name = f"metric_card:{(label or str(value))[:24]}"

    def set_value(self, number: float) -> Self:
        """Update numeric value when constructed with ``num_decimal_places``."""
        if self._backed_decimal is None:
            raise TypeError(
                "MetricStatCard.set_value() requires numeric value + num_decimal_places"
            )
        self._backed_decimal.set_value(number)
        return self

    def pulse_border(self, color: str | None = None, run_time: float = 0.6) -> Animation:
        return Circumscribe(
            self.border,
            color=color or self._accent_color,
            fade_out=True,
            run_time=run_time,
        )


class CalloutBanner(VGroup):
    """Wide theme-native takeaway/callout banner with crisp left accent rail and optional icon."""

    def __init__(
        self,
        text: str,
        *,
        icon: str | Mobject | None = None,
        eyebrow: str | None = None,
        subtitle: str | None = None,
        accent_color: str | None = None,
        width: float | None = None,
        max_width: float = 11.6,
        corner_radius: float = 0.08,
        font_size: float = 30,
        font: str | None = None,
        glow: bool = False,
    ) -> None:
        super().__init__()
        resolved_accent = accent_color if accent_color is not None else _C.WARNING
        resolved_font = font if font is not None else _active_display_font()
        body_font = _active_body_font()
        self._accent_color = resolved_accent
        pad_x = 0.34
        pad_y = 0.24
        rail_w = 0.08
        avail_text_w = max(
            1.5, float(width or max_width) - 2.0 * pad_x - rail_w - (0.64 if icon else 0.0)
        )

        text_rows: list[Mobject] = []
        self.eyebrow_mob: Mobject | None = None
        if eyebrow:
            eb = ProseText(eyebrow.upper(), font_size=15, color=resolved_accent, font=body_font)
            if eb.width > avail_text_w:
                eb.scale_to_fit_width(avail_text_w)
            self.eyebrow_mob = eb
            text_rows.append(eb)

        main_mob = ProseText(text, font_size=font_size, color=_C.INK, font=resolved_font)
        if main_mob.width > avail_text_w:
            main_mob.scale_to_fit_width(avail_text_w)
        self.text_mob: Mobject = main_mob
        text_rows.append(main_mob)

        self.subtitle_mob: Mobject | None = None
        if subtitle:
            sub = ProseText(subtitle, font_size=20, color=_C.MUTED, font=body_font)
            if sub.width > avail_text_w:
                sub.scale_to_fit_width(avail_text_w)
            self.subtitle_mob = sub
            text_rows.append(sub)

        text_col = VGroup(*text_rows).arrange(DOWN, aligned_edge=LEFT, buff=0.09)

        content_parts: list[Mobject] = []
        self.icon_mob: Mobject | None = None
        if icon is not None:
            ic = SafeIcon(icon, color=resolved_accent, size=0.44) if isinstance(icon, str) else icon
            self.icon_mob = ic
            content_parts.append(ic)
        content_parts.append(text_col)
        self.content = VGroup(*content_parts).arrange(RIGHT, buff=0.22, aligned_edge=ORIGIN)

        natural_w = float(self.content.width) + 2.0 * pad_x + rail_w + 0.14
        box_w = float(width) if width is not None else min(float(max_width), max(3.6, natural_w))
        if self.content.width > box_w - 2.0 * pad_x - rail_w:
            self.content.scale_to_fit_width(max(1.0, box_w - 2.0 * pad_x - rail_w))
        box_h = max(0.95, float(self.content.height) + 2.0 * pad_y)

        self.bg, self.glow, self.border, self.sheen = _build_card_chrome_layers(
            box_w,
            box_h,
            corner_radius=corner_radius,
            fill_color=_C.CARD_BG,
            fill_opacity=0.96,
            border_color=_C.CARD_BORDER,
            accent_color=resolved_accent,
            glow=glow,
        )
        rail_h = max(0.25, box_h - 2.0 * min(corner_radius, box_h / 3.0))
        self.accent_rail = RoundedRectangle(
            width=rail_w,
            height=rail_h,
            corner_radius=0.02,
            fill_color=resolved_accent,
            fill_opacity=0.98,
            stroke_width=0.0,
        ).move_to(np.array([-box_w / 2.0 + rail_w / 2.0 + 0.04, 0.0, 0.0]))

        self.content.move_to(
            np.array([-box_w / 2.0 + rail_w + pad_x + self.content.width / 2.0, 0.0, 0.0])
        )

        self.add(self.bg)
        if self.glow is not None:
            self.add(self.glow)
        self.add(self.border, self.sheen, self.accent_rail, self.content)
        self._ctl_name = f"callout:{text[:24]}"

    def pulse_border(self, color: str | None = None, run_time: float = 0.6) -> Animation:
        return Circumscribe(
            self.border,
            color=color or self._accent_color,
            fade_out=True,
            run_time=run_time,
        )


class HeaderBar(VGroup):
    """Editorial top header bar pinned strictly inside ``TOP_HEADER`` & ``SAFE_FRAME``."""

    def __init__(
        self,
        title: str,
        *,
        act_label: str | None = None,
        step_index: int | None = None,
        step_total: int | None = None,
        accent_color: str | None = None,
        badge_text: str | None = None,
        badge_color: str | None = None,
        font_size: float = 32,
        font: str | None = None,
        hud_pinned: bool = True,
    ) -> None:
        super().__init__()
        resolved_accent = accent_color if accent_color is not None else _C.PRIMARY
        resolved_font = font if font is not None else _active_display_font()
        body_font = _active_body_font()
        x_left = -6.40
        x_right = 6.40
        rule_y = 2.98
        row_y = 3.28

        self.rule = Line(
            np.array([x_left, rule_y, 0.0]),
            np.array([x_right, rule_y, 0.0]),
            stroke_color=_C.CARD_BORDER,
            stroke_opacity=0.75,
            stroke_width=1.2,
        )

        # Right-side chrome (badge or segmented step track)
        self.badge_mob: VGroup | None = None
        self.progress_mob: VGroup | None = None
        right_edge_limit = x_right

        if badge_text:
            b_col = badge_color or resolved_accent
            b_lbl = ProseText(
                badge_text, font_size=18, color=b_col, font=body_font, weight="SEMIBOLD"
            )
            b_pill = RoundedRectangle(
                width=b_lbl.width + 0.30,
                height=min(0.40, max(0.32, b_lbl.height + 0.14)),
                corner_radius=0.04,
                fill_color=_C.CARD_BG_ELEVATED,
                fill_opacity=0.95,
                stroke_color=b_col,
                stroke_width=1.6,
            )
            b_lbl.move_to(b_pill.get_center())
            self.badge_mob = VGroup(b_pill, b_lbl)
            self.badge_mob.move_to(np.array([x_right - self.badge_mob.width / 2.0, row_y, 0.0]))
            right_edge_limit = float(self.badge_mob.get_left()[0])
        elif step_index is not None and step_total is not None and int(step_total) >= 2:
            total = int(step_total)
            active_1b = max(1, min(total, int(step_index))) if int(step_index) >= 1 else 1
            seg_buff = 0.06
            max_track_w = 2.2
            seg_w = min(0.34, max(0.08, (max_track_w - seg_buff * (total - 1)) / total))
            segs: list[RoundedRectangle] = []
            for idx in range(1, total + 1):
                if idx < active_1b:
                    col, op = resolved_accent, 0.45
                elif idx == active_1b:
                    col, op = resolved_accent, 1.0
                else:
                    col, op = _C.CARD_BORDER, 0.65
                segs.append(
                    RoundedRectangle(
                        width=seg_w,
                        height=0.065,
                        corner_radius=0.02,
                        fill_color=col,
                        fill_opacity=op,
                        stroke_width=0.0,
                    )
                )
            self.progress_mob = VGroup(*segs).arrange(RIGHT, buff=seg_buff)
            self.progress_mob.move_to(
                np.array([x_right - self.progress_mob.width / 2.0, row_y, 0.0])
            )
            right_edge_limit = float(self.progress_mob.get_left()[0])

        # Left-side chrome: optional act breadcrumb + title
        self.act_mob: VGroup | None = None
        cursor_x = x_left
        if act_label:
            dot = Dot(radius=0.055, color=resolved_accent)
            act_txt = ProseText(act_label.upper(), font_size=15, color=_C.MUTED, font=body_font)
            divider = Line(
                np.array([0.0, -0.11, 0.0]),
                np.array([0.0, 0.11, 0.0]),
                stroke_color=_C.CARD_BORDER,
                stroke_width=1.4,
            )
            self.act_mob = VGroup(dot, act_txt, divider).arrange(RIGHT, buff=0.12)
            self.act_mob.move_to(np.array([cursor_x + self.act_mob.width / 2.0, row_y, 0.0]))
            cursor_x = float(self.act_mob.get_right()[0]) + 0.16

        self.title_mob = ProseText(title, font_size=font_size, color=_C.INK, font=resolved_font)
        if self.title_mob.height > 0.44:
            self.title_mob.scale_to_fit_height(0.44)
        max_title_w = max(1.2, right_edge_limit - 0.35 - cursor_x)
        if self.title_mob.width > max_title_w:
            self.title_mob.scale_to_fit_width(max_title_w)
        self.title_mob.move_to(np.array([cursor_x + self.title_mob.width / 2.0, row_y, 0.0]))

        self.add(self.rule)
        if self.act_mob is not None:
            self.add(self.act_mob)
        self.add(self.title_mob)
        if self.badge_mob is not None:
            self.add(self.badge_mob)
        if self.progress_mob is not None:
            self.add(self.progress_mob)
        self.set_z_index(50.0)
        self._ctl_name = f"header_bar:{title[:24]}"
        self._ctl_plane = "hud"
        self._ctl_hud_pinned = bool(hud_pinned)


def _resolve_layer_file(
    raw_path: str,
    anchors_path: Path | None,
    workspace_root: Path | None = None,
) -> Path | None:
    cand = Path(raw_path)
    if cand.is_absolute():
        return cand if cand.is_file() else None
    search_bases: list[Path] = []
    if anchors_path is not None:
        search_bases.append(anchors_path.parent)
        if len(anchors_path.parents) >= 4:
            search_bases.append(anchors_path.parents[3])
    if workspace_root is not None:
        search_bases.append(workspace_root)
    for base in search_bases:
        p = base / cand
        if p.is_file():
            return p
    if anchors_path is not None:
        sib = anchors_path.parent / cand.name
        if sib.is_file():
            return sib
    return cand if cand.is_file() else None


class EditorialFrame(Group):
    """Theme-native framed ``AnchorOverlayCard`` supporting pixel-registered multi-layer reveals."""

    def __init__(
        self,
        image_path: str | Path | AnchorOverlayCard,
        *,
        zone: SafeZone | None = None,
        accent_color: str | None = None,
        eyebrow: str | None = None,
        caption: str | None = None,
        aspect: str | None = "4:3",
        corner_radius: float = 0.08,
        bezel_pad: float = 0.12,
        buff: float = 0.15,
        glow: bool = False,
        anchors_path: str | Path | None = None,
    ) -> None:
        super().__init__()
        resolved_accent = accent_color if accent_color is not None else _C.PRIMARY
        body_font = _active_body_font()
        self._accent_color = resolved_accent
        self._aspect = aspect
        self._layer_paths: dict[str, Path] = {}

        if isinstance(image_path, AnchorOverlayCard):
            card = image_path
            resolved_anchors = Path(anchors_path) if anchors_path is not None else None
        else:
            img_p = Path(image_path)
            resolved_anchors = (
                Path(anchors_path)
                if anchors_path is not None
                else img_p.with_suffix(".anchors.json")
            )
            card = AnchorOverlayCard(
                img_p,
                anchors_path=resolved_anchors if resolved_anchors.is_file() else None,
                blend_mode="auto",
            )

        self._anchors_path: Path | None = (
            resolved_anchors
            if (resolved_anchors is not None and resolved_anchors.is_file())
            else None
        )
        # Pre-populate any declared layers from anchors_manifest
        raw_layers = card.anchors_manifest.get("layers")
        if isinstance(raw_layers, dict):
            for lkey, lpath in raw_layers.items():
                if isinstance(lpath, str):
                    resolved = _resolve_layer_file(lpath, self._anchors_path)
                    if resolved is not None:
                        self._layer_paths[str(lkey)] = resolved

        # Pre-scale card to target zone so bezel/text proportions stay crisp
        pad = float(bezel_pad)
        header_h = 0.34 if eyebrow else 0.0
        footer_h = 0.30 if caption else 0.0
        if zone is not None:
            avail_w = max(0.8, zone.width - 2.0 * buff - 2.0 * pad)
            avail_h = max(0.8, zone.height - 2.0 * buff - 2.0 * pad - header_h - footer_h)
            c_scale = min(
                avail_w / max(float(card.width), 1e-6), avail_h / max(float(card.height), 1e-6)
            )
            if c_scale > 0:
                card.scale(c_scale)

        card_w = max(float(card.width), 0.5)
        card_h = max(float(card.height), 0.5)
        frame_w = card_w + 2.0 * pad
        frame_h = card_h + 2.0 * pad + header_h + footer_h

        self.bg, self.glow, self.border, self.sheen = _build_card_chrome_layers(
            frame_w,
            frame_h,
            corner_radius=corner_radius,
            fill_color=_C.CARD_BG,
            fill_opacity=0.96,
            border_color=_C.CARD_BORDER,
            accent_color=resolved_accent,
            glow=glow,
            border_width=1.8,
        )
        if self.glow is not None:
            self.glow._ctl_is_backdrop = True
        self.accent_bar = RoundedRectangle(
            width=frame_w * 0.36,
            height=0.045,
            corner_radius=0.02,
            fill_color=resolved_accent,
            fill_opacity=0.95,
            stroke_width=0.0,
        ).move_to(np.array([0.0, frame_h / 2.0 - 0.0225, 0.0]))

        card_center_y = (footer_h - header_h) / 2.0
        card.move_to(np.array([0.0, card_center_y, 0.0]))
        self.card: AnchorOverlayCard = card

        self.eyebrow_mob: Mobject | None = None
        if eyebrow:
            eb_txt = ProseText(eyebrow.upper(), font_size=14, color=resolved_accent, font=body_font)
            max_eb_w = max(0.6, card_w - 0.20)
            if eb_txt.width > max_eb_w:
                eb_txt.scale_to_fit_width(max_eb_w)
            eb_pill = RoundedRectangle(
                width=eb_txt.width + 0.20,
                height=min(0.26, eb_txt.height + 0.08),
                corner_radius=0.04,
                fill_color=_C.CARD_BG_ELEVATED,
                fill_opacity=0.96,
                stroke_color=resolved_accent,
                stroke_width=1.2,
            )
            eb_txt.move_to(eb_pill.get_center())
            eb_grp = VGroup(eb_pill, eb_txt)
            eb_grp.move_to(
                np.array(
                    [
                        -frame_w / 2.0 + pad + eb_grp.width / 2.0,
                        frame_h / 2.0 - pad - header_h / 2.0 + 0.02,
                        0.0,
                    ]
                )
            )
            self.eyebrow_mob = eb_grp

        self.caption_mob: Mobject | None = None
        if caption:
            cap = ProseText(caption, font_size=18, color=_C.MUTED, font=body_font)
            if cap.width > card_w:
                cap.scale_to_fit_width(card_w)
            cap.move_to(
                np.array(
                    [
                        -frame_w / 2.0 + pad + cap.width / 2.0,
                        -frame_h / 2.0 + pad + footer_h / 2.0 - 0.02,
                        0.0,
                    ]
                )
            )
            self.caption_mob = cap

        # Strict z-order: self.bg at index 0 for CTL015 compliance
        self.add(self.bg)
        if self.glow is not None:
            self.add(self.glow)
        self.add(self.card, self.border, self.sheen, self.accent_bar)
        if self.eyebrow_mob is not None:
            self.add(self.eyebrow_mob)
        if self.caption_mob is not None:
            self.add(self.caption_mob)

        if zone is not None:
            fit_in_zone(self, zone, buff=buff)

        self._ctl_name = f"editorial_frame:{card._ctl_name}"

    def overlay_layer(self, layer_key: str, *, z_offset: float = 0.5) -> AnchorOverlayCard:
        """Load a pixel-registered multi-layer overlay aligned 1:1 to ``self.card``.

        Tags ``_ctl_parent_card = self.card`` and ``_ctl_ignore_overlap = True`` so
        ``LectureScene.verify_frame()`` never reports a false ``MOBJECT_OVERLAP``.
        """
        layer_path = self._layer_paths.get(layer_key)
        if layer_path is None:
            raw_layers = self.card.anchors_manifest.get("layers")
            if isinstance(raw_layers, dict) and layer_key in raw_layers:
                layer_path = _resolve_layer_file(str(raw_layers[layer_key]), self._anchors_path)
        if layer_path is None and self._anchors_path is not None:
            asset_id = self.card.anchors_manifest.get("asset_id") or self.card._ctl_name
            sib = self._anchors_path.parent / f"{asset_id}_{layer_key}.png"
            if sib.is_file():
                layer_path = sib
        if layer_path is None or not layer_path.is_file():
            avail = ", ".join(sorted(self._layer_paths)) or "<none>"
            raise KeyError(
                f"Unknown overlay layer {layer_key!r} on EditorialFrame {self._ctl_name!r} "
                f"(available: {avail})"
            )

        ov = AnchorOverlayCard(layer_path, anchors_path=self._anchors_path, zone=None)
        ov.stretch_to_fit_width(float(self.card.width))
        ov.stretch_to_fit_height(float(self.card.height))
        ov.move_to(self.card.get_center())
        ov.set_z_index(float(self.card.z_index) + float(z_offset))
        ov._ctl_parent_card = self.card
        ov._ctl_ignore_overlap = True
        ov._ctl_name = f"{self.card._ctl_name}:{layer_key}"
        return ov

    def pulse_border(self, color: str | None = None, run_time: float = 0.6) -> Animation:
        return Circumscribe(
            self.border,
            color=color or self._accent_color,
            fade_out=True,
            run_time=run_time,
        )


def _diorama_layer_sort_key(key: str) -> tuple[int, int, str]:
    m = re.fullmatch(r"layer_(\d+)", key.strip().lower())
    if m:
        return (0, int(m.group(1)), key)
    return (1, 0, key)


class ParallaxDiorama(Group):
    """Unboxed full-bleed multi-layer parallax diorama (``N in 1..6``) with rack-focus scrim & HUD callouts."""

    def __init__(
        self,
        layer_paths: Mapping[str, str | Path] | Sequence[str | Path] | str | Path,
        *,
        anchors_path: str | Path | None = None,
        overscan: float = 1.06,
        scrim_color: str | None = None,
        scene: LectureScene | None = None,
        asset_id: str | None = None,
    ) -> None:
        super().__init__()
        if isinstance(layer_paths, (str, Path)):
            raw_map: dict[str, Path] = {"layer_0": Path(layer_paths)}
        elif isinstance(layer_paths, Mapping):
            raw_map = {str(k): Path(v) for k, v in layer_paths.items()}
        else:
            raw_map = {f"layer_{idx}": Path(p) for idx, p in enumerate(layer_paths)}

        ordered_keys = sorted(raw_map.keys(), key=_diorama_layer_sort_key)
        if not (1 <= len(ordered_keys) <= 6):
            raise ValueError(
                f"ParallaxDiorama requires 1..6 layers; got {len(ordered_keys)} ({ordered_keys})"
            )

        resolved_anchors = Path(anchors_path) if anchors_path is not None else None
        if resolved_anchors is not None and not resolved_anchors.is_file():
            resolved_anchors = None

        self.scene: LectureScene | None = scene
        self.overscan: float = max(1.0, float(overscan))
        self.scrim_color: str = str(scrim_color if scrim_color is not None else _C.SCRIM_BG)
        self.layers: dict[str, AnchorOverlayCard] = {}
        self._layer_order: list[str] = list(ordered_keys)
        self._base_layer_key: str = ordered_keys[0]
        self._layer_base_centers: dict[str, np.ndarray] = {}
        self._layer_base_widths: dict[str, float] = {}
        self._layer_parallax_modes: dict[str, Literal["registered", "spatial"]] = {}
        self._hud_callouts: list[VGroup] = []
        self._diorama_drift_active: bool = False
        self._drift_elapsed_s: float = 0.0
        self._drift_amplitude_scale: float = 0.03
        self._drift_period_s: float = 12.0
        self._drift_updater: Callable[[Mobject, float], None] | None = None

        target_w = FULL_BLEED.width * self.overscan
        target_h = FULL_BLEED.height * self.overscan

        # Layer 0: base opaque diorama plate scaled edge-to-edge on FULL_BLEED * overscan
        base_path = raw_map[self._base_layer_key]
        base = AnchorOverlayCard(base_path, anchors_path=resolved_anchors, zone=None)
        cover_scale = max(
            target_w / max(float(base.width), 1e-6),
            target_h / max(float(base.height), 1e-6),
        )
        base.scale(cover_scale)
        base.move_to(FULL_BLEED.center)
        base.set_z_index(0.0)
        base._ctl_plane = "diorama"
        base._ctl_layer_opacity = 1.0

        resolved_aid = asset_id or base.anchors_manifest.get("asset_id") or base_path.stem
        base._ctl_name = f"{resolved_aid}:{self._base_layer_key}"

        self.base_layer: AnchorOverlayCard = base
        self.card: AnchorOverlayCard = base
        self.anchors: dict[str, dict[str, float]] = dict(base.anchors)
        self._base_layer_center: np.ndarray = base.get_center().copy()
        self._base_layer_width: float = float(base.width)
        self._base_layer_height: float = float(base.height)
        self.layers[self._base_layer_key] = base
        self._layer_base_centers[self._base_layer_key] = self._base_layer_center.copy()
        self._layer_base_widths[self._base_layer_key] = self._base_layer_width

        # Built-in full-bleed rack-focus scrim at z=1.0
        scrim_w = max(self._base_layer_width, target_w) * 1.25
        scrim_h = max(self._base_layer_height, target_h) * 1.25
        self.scrim = Rectangle(
            width=scrim_w,
            height=scrim_h,
            fill_color=self.scrim_color,
            fill_opacity=0.0,
            stroke_width=0.0,
        ).move_to(FULL_BLEED.center)
        self.scrim.set_z_index(1.0)
        self.scrim._ctl_plane = "scrim"
        self.scrim._ctl_is_dim_mask = True
        self.scrim._ctl_ignore_overlap = True
        self.scrim._ctl_name = f"{resolved_aid}:scrim"

        self.add(base, self.scrim)

        # Foreground cutout layers layer_1..layer_{N-1} at z = 2.0 + 0.5*(k-1), initially opacity=0.0
        for idx, lkey in enumerate(ordered_keys[1:], start=1):
            fg = AnchorOverlayCard(raw_map[lkey], anchors_path=resolved_anchors, zone=None)
            fg.stretch_to_fit_width(self._base_layer_width)
            fg.stretch_to_fit_height(self._base_layer_height)
            fg.move_to(self._base_layer_center)
            fg.set_z_index(2.0 + 0.5 * (idx - 1))
            fg._ctl_plane = "diorama"
            fg._ctl_parent_card = base
            fg._ctl_ignore_overlap = True
            fg._ctl_name = f"{resolved_aid}:{lkey}"
            fg.set_opacity(0.0)
            fg._ctl_layer_opacity = 0.0
            self.layers[lkey] = fg
            self._layer_base_centers[lkey] = fg.get_center().copy()
            self._layer_base_widths[lkey] = float(fg.width)
            self._layer_parallax_modes[lkey] = "registered" if idx == 1 else "spatial"
            self.add(fg)

        self._ctl_plane = "diorama"
        self._ctl_name = f"diorama:{resolved_aid}"
        self._parallax_updater: Callable[[Mobject], None] | None = None

    def __deepcopy__(self, memo: dict[int, Any]) -> ParallaxDiorama:
        """Preserve shallow ``scene`` reference during Manim ``Mobject.copy()`` / ``FadeIn``."""
        cls = self.__class__
        result = cls.__new__(cls)
        memo[id(self)] = result
        for k, v in self.__dict__.items():
            if k == "scene":
                setattr(result, k, v)
            elif k == "_hud_callouts":
                setattr(result, k, [])
            elif k == "_ctl_blit_cache":
                setattr(result, k, None)
            else:
                setattr(result, k, copy.deepcopy(v, memo))
        return result

    def point_at(self, u: float, v: float) -> np.ndarray:
        """Project normalized ``(u, v) in [0, 1]^2`` on ``layer_0`` into world coordinates."""
        return self.base_layer.point_at(u, v)

    def _resolve_point(
        self,
        target_anchor_or_uv: str | tuple[float, float] | Sequence[float] | np.ndarray | Mobject,
    ) -> np.ndarray:
        if isinstance(target_anchor_or_uv, str):
            box = self.base_layer._get_anchor_box(target_anchor_or_uv)
            return self.base_layer.point_at(
                box["x"] + box["w"] / 2.0,
                box["y"] + box["h"] / 2.0,
            )
        if isinstance(target_anchor_or_uv, Mobject):
            return target_anchor_or_uv.get_center().copy()
        arr = np.asarray(target_anchor_or_uv, dtype=float).ravel()
        if arr.size == 2:
            return self.base_layer.point_at(float(arr[0]), float(arr[1]))
        if arr.size >= 3:
            return np.array([float(arr[0]), float(arr[1]), float(arr[2])], dtype=float)
        raise ValueError(f"Invalid diorama target coordinate: {target_anchor_or_uv!r}")

    def _clamp_camera_center(
        self,
        pt: np.ndarray,
        cam_w: float,
        cam_h: float,
    ) -> np.ndarray:
        max_dx = max(0.0, self._base_layer_width / 2.0 - cam_w / 2.0)
        max_dy = max(0.0, self._base_layer_height / 2.0 - cam_h / 2.0)
        bx = float(self._base_layer_center[0])
        by = float(self._base_layer_center[1])
        cx = max(bx - max_dx, min(bx + max_dx, float(pt[0])))
        cy = max(by - max_dy, min(by + max_dy, float(pt[1])))
        return np.array([cx, cy, float(pt[2])], dtype=float)

    def _camera_delta_and_zoom(self) -> tuple[np.ndarray, float]:
        if self.scene is None:
            return ORIGIN.copy(), 0.0
        cam_frame = getattr(getattr(self.scene, "camera", None), "frame", None)
        if cam_frame is None:
            return ORIGIN.copy(), 0.0
        base_w = (
            float(self.scene._default_cam_width)
            if getattr(self.scene, "_default_cam_width", None) is not None
            else float(config.frame_width)
        )
        base_c = (
            self.scene._default_cam_center
            if getattr(self.scene, "_default_cam_center", None) is not None
            else ORIGIN
        )
        cam_c = cam_frame.get_center()
        cam_w = float(cam_frame.width)
        cam_delta = np.array(
            [float(cam_c[0] - base_c[0]), float(cam_c[1] - base_c[1]), 0.0],
            dtype=float,
        )
        zoom_progress = 1.0 - (cam_w / max(base_w, 1e-6))
        return cam_delta, zoom_progress

    def update_parallax(self) -> None:
        """Statelessly update base drift and depth-calibrated foreground layer parallax."""
        if self._drift_elapsed_s > 0.0:
            phase = 2.0 * math.pi * self._drift_elapsed_s / max(self._drift_period_s, 1e-3)
            breath = 0.5 * (1.0 - math.cos(phase))
            drift_scale = 1.0 + self._drift_amplitude_scale * breath
            drift_vec = np.array(
                [
                    self._drift_amplitude_scale * 1.5 * math.sin(phase),
                    self._drift_amplitude_scale * 0.6 * math.sin(0.5 * phase),
                    0.0,
                ],
                dtype=float,
            )
        else:
            drift_scale = 1.0
            drift_vec = ORIGIN.copy()

        # Update base layer pose if drift is active/non-zero
        target_base_w = max(1e-3, self._base_layer_width * drift_scale)
        cur_base_w = float(self.base_layer.width)
        if cur_base_w > 1e-6 and abs(cur_base_w - target_base_w) > 1e-7:
            self.base_layer.scale(target_base_w / cur_base_w)
        target_base_c = self._base_layer_center + drift_vec
        if float(np.linalg.norm(self.base_layer.get_center() - target_base_c)) > 1e-7:
            self.base_layer.move_to(target_base_c)

        cam_delta, zoom_progress = self._camera_delta_and_zoom()

        for lkey, layer_mob in self.layers.items():
            if lkey == self._base_layer_key:
                continue
            mode = self._layer_parallax_modes.get(lkey, "registered")
            if mode == "spatial":
                shift_k, zoom_k = PARALLAX_SPATIAL_SHIFT, PARALLAX_SPATIAL_ZOOM
            else:
                shift_k, zoom_k = PARALLAX_REGISTERED_SHIFT, PARALLAX_REGISTERED_ZOOM

            b_center = self._layer_base_centers[lkey]
            b_width = self._layer_base_widths[lkey]
            target_w = max(1e-3, b_width * drift_scale * (1.0 + zoom_k * zoom_progress))
            cur_w = float(layer_mob.width)
            if cur_w > 1e-6 and abs(cur_w - target_w) > 1e-7:
                layer_mob.scale(target_w / cur_w)
            target_c = b_center + drift_vec + shift_k * cam_delta
            if float(np.linalg.norm(layer_mob.get_center() - target_c)) > 1e-7:
                layer_mob.move_to(target_c)

    def dolly_to(
        self,
        target_anchor_or_uv: str | tuple[float, float] | Sequence[float] | np.ndarray,
        *,
        scale: float = 0.68,
        run_time: float = 1.0,
        rate_func: Callable[[float], float] = Ease.in_out_cubic,
        caption_safe_bias: bool = True,
        clamp_to_bounds: bool = True,
        scene: LectureScene | None = None,
    ) -> Animation:
        """Smoothly dolly & zoom the camera onto an anchor name or normalized ``(u, v)`` point."""
        sc = scene or self.scene
        if sc is None:
            raise RuntimeError(
                "ParallaxDiorama.dolly_to() requires a bound LectureScene "
                "(use scene.load_diorama() or pass scene=...)."
            )
        if sc._default_cam_width is None:
            sc._default_cam_width = float(sc.camera.frame.width)
            sc._default_cam_center = sc.camera.frame.get_center().copy()

        target_w = float(sc._default_cam_width) * float(scale)
        aspect = float(config.frame_width) / max(float(config.frame_height), 1e-6)
        target_h = target_w / aspect
        pt = self._resolve_point(target_anchor_or_uv)
        if caption_safe_bias and float(scale) < 0.99:
            pt = pt.copy()
            pt[1] -= 0.05 * target_h
        if clamp_to_bounds:
            pt = self._clamp_camera_center(pt, target_w, target_h)
        cam_anim = (
            sc.camera.frame.animate(run_time=float(run_time), rate_func=rate_func)
            .set(width=target_w)
            .move_to(pt)
            .build()
        )
        return AnimationGroup(
            cam_anim,
            UpdateFromAlphaFunc(
                self,
                lambda _mob, _alpha: self.update_parallax(),
                run_time=float(run_time),
            ),
            run_time=float(run_time),
        )

    def pan_to(
        self,
        target_anchor_or_uv: str | tuple[float, float] | Sequence[float] | np.ndarray,
        *,
        run_time: float = 1.0,
        rate_func: Callable[[float], float] = Ease.in_out_cubic,
        clamp_to_bounds: bool = True,
        scene: LectureScene | None = None,
    ) -> Animation:
        """Pan camera horizontally/vertically at the current zoom width onto ``target_anchor_or_uv``."""
        sc = scene or self.scene
        if sc is None:
            raise RuntimeError(
                "ParallaxDiorama.pan_to() requires a bound LectureScene "
                "(use scene.load_diorama() or pass scene=...)."
            )
        if sc._default_cam_width is None:
            sc._default_cam_width = float(sc.camera.frame.width)
            sc._default_cam_center = sc.camera.frame.get_center().copy()

        cur_w = float(sc.camera.frame.width)
        aspect = float(config.frame_width) / max(float(config.frame_height), 1e-6)
        cur_h = cur_w / aspect
        pt = self._resolve_point(target_anchor_or_uv)
        if clamp_to_bounds:
            pt = self._clamp_camera_center(pt, cur_w, cur_h)
        cam_anim = (
            sc.camera.frame.animate(run_time=float(run_time), rate_func=rate_func)
            .move_to(pt)
            .build()
        )
        return AnimationGroup(
            cam_anim,
            UpdateFromAlphaFunc(
                self,
                lambda _mob, _alpha: self.update_parallax(),
                run_time=float(run_time),
            ),
            run_time=float(run_time),
        )

    def set_scrim(
        self,
        opacity: float,
        *,
        run_time: float = 0.4,
        rate_func: Callable[[float], float] = Ease.in_out_cubic,
    ) -> Animation:
        """Animate the built-in full-bleed rack-focus scrim (``z=1.0``) to ``opacity``."""
        return _FillOpacityTween(
            self.scrim,
            float(opacity),
            run_time=float(run_time),
            rate_func=rate_func,
        )

    def reveal_layer(
        self,
        layer_key: str = "layer_1",
        *,
        scrim_opacity: float | None = 0.48,
        parallax_mode: Literal["registered", "spatial"] = "registered",
        run_time: float = 0.65,
    ) -> AnimationGroup:
        """Choreograph foreground layer reveal with optional rack-focus scrim and parallax calibration."""
        if layer_key not in self.layers:
            avail = ", ".join(self._layer_order)
            raise KeyError(
                f"Unknown diorama layer {layer_key!r} on {self._ctl_name!r} (available: {avail})"
            )
        if parallax_mode not in ("registered", "spatial"):
            raise ValueError(
                f"Unknown parallax_mode {parallax_mode!r}; expected 'registered' or 'spatial'"
            )
        if layer_key != self._base_layer_key:
            self._layer_parallax_modes[layer_key] = parallax_mode
            self.update_parallax()

        layer_mob = self.layers[layer_key]
        anims: list[Animation] = [
            _ImageOpacityTween(
                layer_mob,
                1.0,
                run_time=float(run_time),
                rate_func=Ease.out_cubic,
            )
        ]
        if scrim_opacity is not None:
            anims.append(self.set_scrim(float(scrim_opacity), run_time=float(run_time)))
        return AnimationGroup(*anims, run_time=float(run_time))

    def add_hud_callout(
        self,
        anchor_or_uv: str | tuple[float, float] | Sequence[float] | np.ndarray,
        label: str,
        *,
        offset: np.ndarray | Sequence[float],
        accent_color: str | None = None,
        font: str | None = None,
        font_size: float = 20,
        max_width: float = 4.2,
    ) -> VGroup:
        """Build a ``SAFE_FRAME``-clamped floating elbow-leader HUD callout (``_ctl_plane='hud'``, ``z=5.0``)."""
        resolved_accent = accent_color if accent_color is not None else _C.PRIMARY
        resolved_font = font if font is not None else _active_body_font()
        raw_anchor = self._resolve_point(anchor_or_uv)
        off_arr = np.asarray(offset, dtype=float).ravel()
        off_vec = np.array(
            [
                float(off_arr[0]) if off_arr.size >= 1 else 0.0,
                float(off_arr[1]) if off_arr.size >= 2 else 0.0,
                0.0,
            ],
            dtype=float,
        )

        # Build compact theme-native label pill
        lbl = ProseText(label, font_size=font_size, color=_C.INK, font=resolved_font)
        max_lbl_w = max(0.8, float(max_width) - 0.34)
        if lbl.width > max_lbl_w:
            lbl.scale_to_fit_width(max_lbl_w)
        pill_rect = RoundedRectangle(
            width=lbl.width + 0.34,
            height=max(0.42, lbl.height + 0.18),
            corner_radius=0.04,
            fill_color=_C.CARD_BG_ELEVATED,
            fill_opacity=0.96,
            stroke_color=resolved_accent,
            stroke_width=1.8,
        )
        lbl.move_to(pill_rect.get_center())
        pill = VGroup(pill_rect, lbl)

        margin = 0.08
        half_pw = float(pill.width) / 2.0
        half_ph = float(pill.height) / 2.0
        raw_pill_c = raw_anchor + off_vec
        px = max(
            SAFE_FRAME.x_min + half_pw + margin,
            min(SAFE_FRAME.x_max - half_pw - margin, float(raw_pill_c[0])),
        )
        py = max(
            SAFE_FRAME.y_min + half_ph + margin,
            min(SAFE_FRAME.y_max - half_ph - margin, float(raw_pill_c[1])),
        )
        pill_c = np.array([px, py, 0.0], dtype=float)
        pill.move_to(pill_c)

        # Clamp anchor dot strictly inside SAFE_FRAME so HUD callout never triggers caption/edge errors
        dx = max(
            SAFE_FRAME.x_min + margin,
            min(SAFE_FRAME.x_max - margin, float(raw_anchor[0])),
        )
        dy = max(
            SAFE_FRAME.y_min + margin,
            min(SAFE_FRAME.y_max - margin, float(raw_anchor[1])),
        )
        dot_pt = np.array([dx, dy, 0.0], dtype=float)

        attach_x = px - half_pw if px >= dx else px + half_pw
        attach_pt = np.array([attach_x, py, 0.0], dtype=float)
        elbow_x = dx + 0.45 * (attach_x - dx)
        elbow_pt = np.array([elbow_x, py, 0.0], dtype=float)

        leader = VMobject(stroke_color=resolved_accent, stroke_width=2.0)
        leader.set_points_as_corners([dot_pt, elbow_pt, attach_pt])
        dot = Dot(point=dot_pt, radius=0.055, color=resolved_accent)

        callout = VGroup(leader, dot, pill)
        callout.leader = leader
        callout.dot = dot
        callout.pill = pill
        callout.label_mob = lbl
        callout.set_z_index(5.0)
        callout._ctl_plane = "hud"
        callout._ctl_name = f"hud_callout:{label[:24]}"
        callout._ctl_parallax_shift = PARALLAX_HUD_SHIFT

        base_c = callout.get_center().copy()

        def _hud_callout_parallax(mob: Mobject) -> None:
            cam_delta, _ = self._camera_delta_and_zoom()
            target_c = base_c + PARALLAX_HUD_SHIFT * cam_delta
            if float(np.linalg.norm(mob.get_center() - target_c)) > 1e-7:
                mob.move_to(target_c)

        callout._ctl_parallax_updater = _hud_callout_parallax
        if self.scene is not None:
            callout.add_updater(_hud_callout_parallax)
            _hud_callout_parallax(callout)

        self._hud_callouts.append(callout)
        return callout

    def start_micro_drift(
        self,
        amplitude_scale: float = 0.03,
        period_s: float = 12.0,
    ) -> Self:
        """Start subtle periodic living-frame breathing scoped strictly to this diorama."""
        if self._drift_updater is not None:
            self.remove_updater(self._drift_updater)
            self._drift_updater = None

        self._drift_amplitude_scale = max(0.0, float(amplitude_scale))
        self._drift_period_s = max(0.5, float(period_s))
        self._diorama_drift_active = True
        if self.scene is not None:
            self.scene._active_drift_dioramas.add(id(self))
            self.scene._diorama_drift_active = True

        def _drift_tick(_mob: Mobject, dt: float) -> None:
            if not self._diorama_drift_active:
                return
            self._drift_elapsed_s += max(0.0, float(dt))
            self.update_parallax()

        self._drift_updater = _drift_tick
        self.add_updater(_drift_tick)
        return self

    def stop_micro_drift(self) -> Self:
        """Stop micro-drift cleanly before math derivations or static reading beats."""
        self._diorama_drift_active = False
        if self._drift_updater is not None:
            self.remove_updater(self._drift_updater)
            self._drift_updater = None
        if self.scene is not None:
            self.scene._active_drift_dioramas.discard(id(self))
            self.scene._diorama_drift_active = bool(self.scene._active_drift_dioramas)
        return self


# ---------------------------------------------------------------------------
# 1.5 AudioTimeline & LectureScene(MovingCameraScene) + Geometry QA
# ---------------------------------------------------------------------------

_DIGIT_COMMA_RE = re.compile(r"(?<=\d),(?=\d)")
_APOSTROPHE_RE = re.compile(r"['\u2019]")
_WORD_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?|[^\W_]+", re.UNICODE)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")


def _normalize_word_tokens(text: str) -> list[str]:
    """Normalize punctuation/case into comparable alphanumeric tokens (e.g. '$2,400/month' -> ['2400', 'month'])."""
    cleaned = _DIGIT_COMMA_RE.sub("", str(text).lower())
    cleaned = _APOSTROPHE_RE.sub("", cleaned)
    return _WORD_TOKEN_RE.findall(cleaned)


class AudioTimeline:
    """Frame-quantized narration timeline consuming ``03_audio/<scene_id>_audio_manifest.json``."""

    def __init__(
        self,
        scene: MovingCameraScene | None,
        manifest: str | Path | dict[str, Any] | None = None,
        *,
        fps: int | None = None,
    ) -> None:
        self.scene = scene
        if isinstance(manifest, (str, Path)) and Path(manifest).is_file():
            self.manifest: dict[str, Any] = json.loads(Path(manifest).read_text(encoding="utf-8"))
        elif isinstance(manifest, dict):
            self.manifest = manifest
        else:
            self.manifest = {}

        if fps is not None:
            self.fps = int(fps)
        else:
            cfg_fps = getattr(config, "frame_rate", None)
            self.fps = round(float(cfg_fps)) if cfg_fps else int(self.manifest.get("fps", 30))

        self.scene_id: str = str(self.manifest.get("scene_id", "scene_00_unknown"))
        self._beats: dict[str, dict[str, Any]] = {}
        self._cues: dict[str, float] = {}
        self._beat_words: dict[str, list[dict[str, Any]]] = {}
        self._beat_flat_words: dict[str, list[tuple[str, str, float, float]]] = {}
        self._all_words: list[tuple[str, str, float, float]] = []
        for beat in self.manifest.get("beats", []):
            bid = beat["beat_id"]
            self._beats[bid] = beat
            for cid, ts in beat.get("cues", {}).items():
                self._cues[cid] = float(ts)
            raw_words = beat.get("words") or []
            indexed_raw: list[dict[str, Any]] = []
            flat_for_beat: list[tuple[str, str, float, float]] = []
            for entry in raw_words:
                if not isinstance(entry, Mapping):
                    continue
                w_raw = str(entry.get("word") if "word" in entry else entry.get("text", ""))
                s_val = float(entry.get("start_s", 0.0))
                e_val = float(entry.get("end_s", s_val))
                indexed_raw.append({"word": w_raw, "start_s": s_val, "end_s": e_val})
                for tok in _normalize_word_tokens(w_raw):
                    rec = (bid, tok, s_val, e_val)
                    flat_for_beat.append(rec)
                    self._all_words.append(rec)
            self._beat_words[bid] = indexed_raw
            self._beat_flat_words[bid] = flat_for_beat

        self._active_beat_id: str | None = None
        self._beat_records: dict[str, dict[str, Any]] = {}
        self._beat_order: list[str] = []
        self._virtual_time: float = 0.0

    def spoken_intervals(self) -> list[tuple[float, float, str]]:
        """Return active spoken-narration ``(start_s, end_s, beat_id)`` intervals across beats."""
        intervals: list[tuple[float, float, str]] = []
        for beat in self.manifest.get("beats", []):
            if not isinstance(beat, Mapping):
                continue
            bid = str(beat.get("beat_id", ""))
            raw_words = self._beat_words.get(bid, [])
            word_spans = [
                (float(w["start_s"]), float(w["end_s"]))
                for w in raw_words
                if float(w.get("end_s", 0.0)) > float(w.get("start_s", 0.0))
                and bool(_normalize_word_tokens(str(w.get("word", ""))))
            ]
            spoken_raw = beat.get("spoken_text")
            has_spoken_text = (
                bool(_normalize_word_tokens(_TAG_STRIP_RE.sub(" ", str(spoken_raw))))
                if isinstance(spoken_raw, str)
                else None
            )
            raw_sp_start = beat.get("speech_start_s")
            raw_sp_end = beat.get("speech_end_s")
            has_speech_bounds = (
                isinstance(raw_sp_start, (int, float))
                and not isinstance(raw_sp_start, bool)
                and isinstance(raw_sp_end, (int, float))
                and not isinstance(raw_sp_end, bool)
                and float(raw_sp_end) > float(raw_sp_start)
            )

            # Explicitly silent beat (empty spoken_text and zero word timings)
            if has_spoken_text is False and not word_spans:
                continue

            beat_lo: float | None = None
            beat_hi: float | None = None
            if has_speech_bounds:
                beat_lo = float(raw_sp_start)
                beat_hi = float(raw_sp_end)
            if word_spans:
                w_lo = min(s for s, _ in word_spans)
                w_hi = max(e for _, e in word_spans)
                beat_lo = w_lo if beat_lo is None else min(beat_lo, w_lo)
                beat_hi = w_hi if beat_hi is None else max(beat_hi, w_hi)
            if beat_lo is None and has_spoken_text is True:
                t_start = beat.get("timeline_start_s")
                t_end = beat.get("timeline_end_s")
                hold_s = float(beat.get("visual_hold_s", 0.0) or 0.0)
                if (
                    isinstance(t_start, (int, float))
                    and not isinstance(t_start, bool)
                    and isinstance(t_end, (int, float))
                    and not isinstance(t_end, bool)
                ):
                    sp_end = max(float(t_start), float(t_end) - max(0.0, hold_s))
                    if sp_end > float(t_start):
                        beat_lo = float(t_start)
                        beat_hi = sp_end

            if beat_lo is not None and beat_hi is not None and beat_hi > beat_lo:
                intervals.append((beat_lo, beat_hi, bid))
        return intervals

    def snap(self, t: float) -> float:
        return round(float(t) * self.fps) / self.fps

    def now(self) -> float:
        if self.scene is not None and getattr(self.scene, "renderer", None) is not None:
            return float(self.scene.renderer.time)
        return self._virtual_time

    def _wait(self, duration: float) -> None:
        if duration < 1.0 / self.fps - 1e-6:
            return
        if self.scene is not None:
            self.scene.wait(duration)
        else:
            self._virtual_time += duration

    def begin_beat(self, beat_id: str) -> None:
        self._active_beat_id = beat_id
        beat = self._beats.get(beat_id, {})
        now_s = self.snap(self.now())
        rec = {
            "beat_id": beat_id,
            "planned_start_s": float(beat.get("timeline_start_s", now_s)),
            "planned_end_s": float(beat.get("timeline_end_s", now_s)),
            "actual_start_s": now_s,
            "actual_end_s": now_s,
            "overrun_s": 0.0,
            "cue_misses": [],
        }
        self._beat_records[beat_id] = rec
        if beat_id not in self._beat_order:
            self._beat_order.append(beat_id)
        if isinstance(self.scene, LectureScene):
            self.scene.verify_frame(f"{beat_id}:beat_start")

    def wait_until(self, cue_id: str, min_wait: float = 0.0) -> float:
        if cue_id not in self._cues:
            raise KeyError(f"Unknown audio cue {cue_id!r} (available: {sorted(self._cues)})")
        target_s = self._cues[cue_id]
        cur_s = self.now()
        delta = self.snap(target_s - cur_s)
        if delta < -0.5 / self.fps:
            late = round(cur_s - target_s, 4)
            if self._active_beat_id and self._active_beat_id in self._beat_records:
                self._beat_records[self._active_beat_id]["cue_misses"].append(
                    {
                        "cue_id": cue_id,
                        "planned_s": round(target_s, 4),
                        "actual_s": round(cur_s, 4),
                        "late_s": late,
                    }
                )
            wait_s = self.snap(min_wait) if min_wait > 0 else 0.0
        else:
            wait_s = max(delta, self.snap(min_wait))
        self._wait(wait_s)
        return wait_s

    def word_time(
        self,
        phrase: str,
        *,
        beat_id: str | None = None,
        occurrence: int = 1,
        edge: Literal["start", "end"] = "start",
    ) -> float:
        """Look up frame-snapped timestamp for spoken ``phrase`` from ``words[]``."""
        if edge not in ("start", "end"):
            raise ValueError(f"Unknown word_time edge {edge!r}; expected 'start' or 'end'")
        occ = int(occurrence)
        if occ < 1:
            raise ValueError(f"occurrence must be >= 1; got {occurrence}")
        query = _normalize_word_tokens(phrase)
        if not query:
            raise KeyError(f"Empty or punctuation-only phrase {phrase!r} in word_time()")

        resolved_beat = beat_id if beat_id is not None else self._active_beat_id
        if resolved_beat is not None:
            pool = self._beat_flat_words.get(resolved_beat, [])
            scope_label = f"beat {resolved_beat!r}"
        else:
            pool = self._all_words
            scope_label = f"scene {self.scene_id!r}"

        k = len(query)
        matches = 0
        for idx in range(len(pool) - k + 1):
            if all(pool[idx + j][1] == query[j] for j in range(k)):
                matches += 1
                if matches == occ:
                    ts = pool[idx][2] if edge == "start" else pool[idx + k - 1][3]
                    return self.snap(ts)

        vocab = sorted({row[1] for row in pool})
        close = difflib.get_close_matches(query[0], vocab, n=5)
        hint_tokens = close if close else vocab[:10]
        hint_label = "Closest tokens" if close else "Available tokens"
        hint_str = ", ".join(hint_tokens) if hint_tokens else "<none>"
        raise KeyError(
            f"Phrase {phrase!r} (occurrence={occ}) not found in {scope_label} "
            f"(matched {matches} time(s)). {hint_label}: {hint_str}"
        )

    def wait_until_word(
        self,
        phrase: str,
        *,
        beat_id: str | None = None,
        occurrence: int = 1,
        offset_s: float = 0.0,
        min_wait: float = 0.0,
        edge: Literal["start", "end"] = "start",
    ) -> float:
        """Advance timeline cleanly to ``word_time(phrase) + offset_s`` (recording late misses)."""
        target_s = max(
            0.0,
            self.snap(
                self.word_time(
                    phrase,
                    beat_id=beat_id,
                    occurrence=occurrence,
                    edge=edge,
                )
                + float(offset_s)
            ),
        )
        cur_s = self.now()
        delta = self.snap(target_s - cur_s)
        if delta < -0.5 / self.fps:
            late = round(cur_s - target_s, 4)
            if self._active_beat_id and self._active_beat_id in self._beat_records:
                self._beat_records[self._active_beat_id]["cue_misses"].append(
                    {
                        "cue_id": f"word:{phrase}",
                        "planned_s": round(target_s, 4),
                        "actual_s": round(cur_s, 4),
                        "late_s": late,
                    }
                )
            wait_s = self.snap(min_wait) if min_wait > 0 else 0.0
        else:
            wait_s = max(delta, self.snap(min_wait))
        self._wait(wait_s)
        return wait_s

    def span(
        self,
        start_cue: str,
        end_cue: str,
        min_run_time: float = 0.3,
        max_run_time: float | None = None,
    ) -> float:
        if start_cue not in self._cues or end_cue not in self._cues:
            raise KeyError(f"Unknown cue in span({start_cue!r}, {end_cue!r})")
        dur = self.snap(self._cues[end_cue] - self._cues[start_cue])
        dur = max(dur, self.snap(min_run_time))
        if max_run_time is not None:
            dur = min(dur, self.snap(max_run_time))
        return max(dur, 1.0 / self.fps)

    def remaining_until(self, cue_id: str, min_run_time: float = 0.3) -> float:
        if cue_id not in self._cues:
            raise KeyError(f"Unknown audio cue {cue_id!r}")
        rem = self.snap(self._cues[cue_id] - self.now())
        return max(rem, self.snap(min_run_time), 1.0 / self.fps)

    def visual_hold(self, duration_s: float | None = None) -> float:
        if duration_s is None:
            beat = self._beats.get(self._active_beat_id or "", {})
            duration_s = float(beat.get("visual_hold_s", 0.0))
        wait_s = self.snap(max(0.0, duration_s))
        self._wait(wait_s)
        return wait_s

    def finish_beat(self, beat_id: str) -> None:
        if isinstance(self.scene, LectureScene):
            self.scene.verify_frame(f"{beat_id}:beat_end")
        beat = self._beats.get(beat_id, {})
        rec = self._beat_records.get(beat_id)
        if rec is None:
            self.begin_beat(beat_id)
            rec = self._beat_records[beat_id]
        planned_end = float(beat.get("timeline_end_s", self.now()))
        remaining = self.snap(planned_end - self.now())
        if remaining >= 1.0 / self.fps - 1e-6:
            self._wait(remaining)
        actual_end = self.snap(self.now())
        overrun = max(0.0, round(actual_end - planned_end, 4))
        if overrun <= 0.5 / self.fps:
            overrun = 0.0
        rec["actual_end_s"] = actual_end
        rec["overrun_s"] = overrun
        self._active_beat_id = None

    def to_actual_beat_offsets_dict(self) -> dict[str, Any]:
        beats_out = [self._beat_records[bid] for bid in self._beat_order]
        planned_total = float(
            self.manifest.get(
                "total_scene_duration_s",
                max((b["planned_end_s"] for b in beats_out), default=0.0),
            )
        )
        actual_total = self.snap(self.now()) if self.now() > 0 else planned_total
        overruns = [b["overrun_s"] for b in beats_out]
        max_overrun = max(overruns, default=0.0)
        total_overrun = round(sum(overruns), 4)
        return {
            "schema_version": "1.0",
            "scene_id": self.scene_id,
            "fps": self.fps,
            "planned_total_s": round(planned_total, 4),
            "actual_total_s": round(actual_total, 4),
            "has_overrun": max_overrun > 0.0 or (actual_total - planned_total) > 0.5 / self.fps,
            "total_overrun_s": total_overrun,
            "max_overrun_s": round(max_overrun, 4),
            "beats": beats_out,
        }


def _mobject_world_bbox(mobj: Mobject) -> tuple[float, float, float, float] | None:
    pts = mobj.get_all_points()
    if pts is None or len(pts) == 0:
        return None
    xs = pts[:, 0]
    ys = pts[:, 1]
    x0, x1 = float(np.min(xs)), float(np.max(xs))
    y0, y1 = float(np.min(ys)), float(np.max(ys))
    if (x1 - x0) <= 1e-6 and (y1 - y0) <= 1e-6:
        return None
    return x0, y0, x1, y1


def _project_bbox_to_viewport(
    bbox: tuple[float, float, float, float],
    camera_frame: Mobject | None,
) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = bbox
    if camera_frame is None:
        return x0, y0, x1, y1
    cam_w = max(float(camera_frame.width), 1e-6)
    cam_h = max(float(camera_frame.height), 1e-6)
    cam_c = camera_frame.get_center()
    sx = float(config.frame_width) / cam_w
    sy = float(config.frame_height) / cam_h
    return (
        (x0 - float(cam_c[0])) * sx,
        (y0 - float(cam_c[1])) * sy,
        (x1 - float(cam_c[0])) * sx,
        (y1 - float(cam_c[1])) * sy,
    )


def _overlap_metrics(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> tuple[float, float]:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0, 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max((a[2] - a[0]) * (a[3] - a[1]), 1e-9)
    area_b = max((b[2] - b[0]) * (b[3] - b[1]), 1e-9)
    union = area_a + area_b - inter
    return inter / max(union, 1e-9), inter / min(area_a, area_b)


def _resolve_mobject_plane(mob: Mobject) -> str:
    """Resolve a mobject's logical render plane in ``CTL_PLANES`` with legacy fallback."""
    explicit = getattr(mob, "_ctl_plane", None)
    if isinstance(explicit, str) and explicit in CTL_PLANES:
        return explicit
    if getattr(mob, "_ctl_is_backdrop", False):
        return "backdrop"
    if getattr(mob, "_ctl_is_dim_mask", False):
        return "scrim"
    return "content"


def _iter_qa_mobjects(mobjects: Iterable[Mobject]) -> Iterator[Mobject]:
    """Yield QA target mobjects, recursively unwrapping anonymous Manim ``Group`` wrappers.

    Only exact ``Group`` instances with neither ``_ctl_name`` nor ``_ctl_plane`` are
    unwrapped (fixing multi-arg ``FadeIn(a, b, c)`` phantom full-screen bounding boxes);
    specialized subclasses (``EditorialFrame``, ``ParallaxDiorama``, ``GlassCard``,
    ``HeaderBar``, ``VGroup``) and named groups are always preserved intact.
    """
    for mob in mobjects:
        if (
            type(mob) is Group
            and getattr(mob, "_ctl_name", None) is None
            and getattr(mob, "_ctl_plane", None) is None
        ):
            yield from _iter_qa_mobjects(mob.submobjects)
        else:
            yield mob


class LectureScene(MovingCameraScene):
    """Base scene combining V6 3-Theme canvas, ``AudioTimeline``, ``StageManager``, CinemaKit & QA."""

    ambient_mood: str | None = None
    theme_id: str | None = None

    def _resolve_workspace_dir(self) -> Path | None:
        if self.scene_dir.parent.name == "04_scenes" and len(self.scene_dir.parents) >= 2:
            return self.scene_dir.parents[1]
        return None

    def _resolve_ambient_backdrop_path(self) -> Path | None:
        """Resolve optional themed V6 Ambient Canvas PNG path with clean ``_C.CANVAS_BG`` fallback."""
        flag = os.environ.get("CTL_AMBIENT_CANVAS", "1").strip().lower()
        if flag in ("0", "false", "off", "none"):
            return None

        mood: str | None = self.ambient_mood
        if not mood:
            env_mood = os.environ.get("CTL_SCENE_MOOD")
            if env_mood and env_mood.strip():
                mood = env_mood.strip()
        ws_dir = self._resolve_workspace_dir()
        if not mood and ws_dir is not None:
            sb_path = ws_dir / "02_pedagogy" / "director_storyboard.json"
            if sb_path.is_file():
                with contextlib.suppress(OSError, json.JSONDecodeError, ValueError, TypeError):
                    sb_data = json.loads(sb_path.read_text(encoding="utf-8"))
                    for sc in sb_data.get("scenes") or []:
                        if isinstance(sc, dict) and sc.get("scene_id") == self.scene_dir.name:
                            found_mood = sc.get("music_mood")
                            if isinstance(found_mood, str) and found_mood.strip():
                                mood = found_mood.strip()
                            break
        if not mood:
            mood = "curiosity"

        mood_key = mood.strip().lower()
        if mood_key == "none" or mood_key not in AMBIENT_MOOD_NAMES:
            return None
        active_tid = str(
            (getattr(self, "theme", None) or _ACTIVE_THEME).get("theme_id")
            or ctl_tokens.DEFAULT_THEME_ID
        )
        filename = resolve_ambient_backdrop_filename(active_tid, mood_key)
        candidate = resolve_backgrounds_dir() / filename
        return candidate if candidate.is_file() else None

    def setup(self) -> None:
        super().setup()
        env_scene_dir = os.environ.get("CTL_SCENE_DIR")
        self.scene_dir = (Path(env_scene_dir) if env_scene_dir else Path.cwd()).resolve()

        ws_dir = self._resolve_workspace_dir()
        resolved_theme = ctl_tokens.resolve_theme_dict(ws_dir, explicit_theme=self.theme_id)
        self.theme: dict[str, Any] = apply_theme(resolved_theme)
        self.camera.background_color = _C.CANVAS_BG
        self._install_fast_axis_aligned_image_renderer()
        register_bundled_fonts()

        bg_path = self._resolve_ambient_backdrop_path()
        self._ambient_backdrop_path: Path | None = bg_path
        if bg_path is not None:
            self.camera.background_image = str(bg_path)
            self.camera.init_background()
            # Ensure themed ambient backdrop scales cleanly at non-1080p render sizes (e.g. draft 480p)
            with contextlib.suppress(OSError, ValueError, TypeError), Image.open(bg_path) as bg_im:
                target_sz = (int(self.camera.pixel_width), int(self.camera.pixel_height))
                if bg_im.size != target_sz and target_sz[0] > 0 and target_sz[1] > 0:
                    resized = bg_im.convert(self.camera.image_mode).resize(
                        target_sz, Image.Resampling.BICUBIC
                    )
                    self.camera.background = np.array(resized, dtype=self.camera.pixel_array_dtype)
                    self.camera.reset()

        self.stage = StageManager(self)
        self._geometry_violations: list[dict[str, Any]] = []
        self._geometry_warnings: list[dict[str, Any]] = []
        self._active_header: HeaderBar | None = None
        self._video_overlays: list[dict[str, Any]] = []
        self._sfx_events: list[dict[str, Any]] = []
        self._ambient_clips: list[dict[str, Any]] = []
        self._experiment_refs: list[dict[str, str]] = []
        self._loaded_experiments: list[tuple[str, str]] = []
        self._last_sfx_time_s: float = -1e9
        self._diorama_drift_active: bool = False
        self._active_drift_dioramas: set[int] = set()
        cam_frame = getattr(self.camera, "frame", None)
        self._default_cam_width: float | None = (
            float(cam_frame.width) if cam_frame is not None else None
        )
        self._default_cam_center: np.ndarray | None = (
            cam_frame.get_center().copy() if cam_frame is not None else None
        )

        manifest_env = os.environ.get("CTL_AUDIO_MANIFEST")
        manifest_path: Path | None = Path(manifest_env) if manifest_env else None
        if (
            manifest_path is None
            and self.scene_dir.parent.name == "04_scenes"
            and len(self.scene_dir.parents) >= 2
        ):
            candidate = (
                self.scene_dir.parents[1]
                / "03_audio"
                / f"{self.scene_dir.name}_audio_manifest.json"
            )
            if candidate.is_file():
                manifest_path = candidate
        self.timeline = AudioTimeline(self, manifest_path)
        if self.timeline.scene_id == "scene_00_unknown" and self.scene_dir.name.startswith(
            "scene_"
        ):
            self.timeline.scene_id = self.scene_dir.name

    def _resolve_asset_paths(
        self, asset_id: str
    ) -> tuple[Path, Path, Path, dict[str, Any] | None, Path | None]:
        """Resolve ``(png_path, anchors_path, mp4_path, index_entry, workspace_root)``."""
        scene_dir = self.scene_dir.resolve()
        workspace_root = scene_dir.parents[1] if len(scene_dir.parents) >= 2 else None
        assets_dir = scene_dir / "assets"
        index_path = assets_dir / "asset_index.json"
        png_path = assets_dir / f"{asset_id}.png"
        anchors_path = assets_dir / f"{asset_id}.anchors.json"
        mp4_path = assets_dir / f"{asset_id}.mp4"
        entry: dict[str, Any] | None = None

        def _pick(raw: Any, default_path: Path) -> Path:
            if not raw or not isinstance(raw, str):
                return default_path
            cand = Path(raw)
            if not cand.is_absolute():
                ws_cand = workspace_root / cand if workspace_root is not None else None
                cand = (
                    ws_cand if ws_cand is not None and ws_cand.is_file() else assets_dir / cand.name
                )
            return cand if cand.is_file() else default_path

        if index_path.is_file():
            with contextlib.suppress(OSError, json.JSONDecodeError, ValueError, TypeError):
                idx = json.loads(index_path.read_text(encoding="utf-8"))
                raw_entry = (
                    (idx.get("assets") or {}).get(asset_id)
                    if isinstance(idx.get("assets"), dict)
                    else None
                )
                if isinstance(raw_entry, dict):
                    entry = raw_entry
                    png_path = _pick(entry.get("png_path"), png_path)
                    anchors_path = _pick(entry.get("anchors_path"), anchors_path)
                    mp4_path = _pick(entry.get("mp4_path"), mp4_path)
        return png_path, anchors_path, mp4_path, entry, workspace_root

    def load_card(
        self,
        asset_id: str,
        zone: SafeZone | None = MAIN_STAGE,
        register_as: str | None = None,
        buff: float = 0.15,
        **kwargs: Any,
    ) -> AnchorOverlayCard:
        """Load a pre-compiled 3x RGBA PNG + ``anchors.json`` from ``<scene_dir>/assets/``."""
        png_path, anchors_path, _, _, _ = self._resolve_asset_paths(asset_id)
        card = AnchorOverlayCard(
            png_path,
            anchors_path=anchors_path if anchors_path.is_file() else None,
            zone=zone,
            buff=buff,
            **kwargs,
        )
        self.stage.register(register_as or asset_id, card)
        return card

    def is_asset_fallback(self, asset_id: str) -> bool:
        """Return ``True`` if ``<asset_id>.anchors.json`` (or index) recorded ``fallback_used``."""
        _, anchors_path, _, entry, _ = self._resolve_asset_paths(asset_id)
        if isinstance(entry, dict) and bool(entry.get("fallback_used", False)):
            return True
        if anchors_path.is_file():
            try:
                data = json.loads(anchors_path.read_text(encoding="utf-8"))
                return bool(data.get("fallback_used", False))
            except (OSError, json.JSONDecodeError, ValueError, TypeError):
                return False
        return False

    def load_editorial_frame(
        self,
        asset_id: str,
        *,
        zone: SafeZone | None = LEFT_ZONE,
        layer: str | None = "layer_0",
        accent_color: str | None = None,
        eyebrow: str | None = None,
        caption: str | None = None,
        corner_radius: float = 0.08,
        bezel_pad: float = 0.12,
        buff: float = 0.15,
        glow: bool = False,
        register_as: str | None = None,
        fallback_title: str | None = None,
        fallback_subtitle: str | None = None,
        fallback_icon: str | None = None,
    ) -> EditorialFrame | GlassCard:
        """Load an editorial plate in ``EditorialFrame``, auto-falling back to ``GlassCard``."""
        resolved_accent = accent_color if accent_color is not None else _C.PRIMARY
        if self.is_asset_fallback(asset_id):
            card = GlassCard(
                fallback_title or asset_id.replace("_", " ").title(),
                body=fallback_subtitle,
                icon=fallback_icon,
                eyebrow=eyebrow,
                accent_color=resolved_accent,
                corner_radius=corner_radius,
                glow=glow,
            )
            if zone is not None:
                fit_in_zone(card, zone, buff=buff, scene=self)
            self.stage.register(register_as or asset_id, card)
            return card

        png_path, anchors_path, _, entry, workspace_root = self._resolve_asset_paths(asset_id)
        assets_dir = self.scene_dir.resolve() / "assets"
        anchors_data: dict[str, Any] = {}
        if anchors_path.is_file():
            try:
                anchors_data = json.loads(anchors_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, ValueError, TypeError):
                anchors_data = {}

        layer_paths: dict[str, Path] = {}
        for source in (
            entry.get("layers") if isinstance(entry, dict) else None,
            anchors_data.get("layers"),
        ):
            if isinstance(source, dict):
                for lkey, lraw in source.items():
                    if isinstance(lraw, str):
                        resolved = _resolve_layer_file(
                            lraw,
                            anchors_path if anchors_path.is_file() else None,
                            workspace_root=workspace_root,
                        )
                        if resolved is not None:
                            layer_paths[str(lkey)] = resolved

        display_path = png_path
        if layer:
            if layer in layer_paths and layer_paths[layer].is_file():
                display_path = layer_paths[layer]
            else:
                sib_layer = assets_dir / f"{asset_id}_{layer}.png"
                if sib_layer.is_file():
                    display_path = sib_layer
                    layer_paths[layer] = sib_layer

        frame = EditorialFrame(
            display_path,
            zone=zone,
            accent_color=resolved_accent,
            eyebrow=eyebrow,
            caption=caption,
            corner_radius=corner_radius,
            bezel_pad=bezel_pad,
            buff=buff,
            glow=glow,
            anchors_path=anchors_path if anchors_path.is_file() else None,
        )
        frame._layer_paths.update(layer_paths)
        if anchors_path.is_file():
            frame._anchors_path = anchors_path
        self.stage.register(register_as or asset_id, frame)
        return frame

    def load_diorama(
        self,
        asset_id: str,
        *,
        overscan: float = 1.06,
        scrim_color: str | None = None,
        register_as: str | None = None,
        fallback_title: str | None = None,
        fallback_subtitle: str | None = None,
        fallback_icon: str | None = None,
        accent_color: str | None = None,
    ) -> ParallaxDiorama | GlassCard:
        """Load an unboxed full-bleed ``ParallaxDiorama`` (``1..6`` layers), auto-falling back to ``GlassCard``."""
        resolved_scrim = scrim_color if scrim_color is not None else _C.SCRIM_BG
        resolved_accent = accent_color if accent_color is not None else _C.PRIMARY
        if self.is_asset_fallback(asset_id):
            card = GlassCard(
                fallback_title or asset_id.replace("_", " ").title(),
                body=fallback_subtitle,
                icon=fallback_icon,
                accent_color=resolved_accent,
            )
            fit_in_zone(card, MAIN_STAGE, scene=self)
            self.stage.register(register_as or asset_id, card)
            return card

        png_path, anchors_path, _, entry, workspace_root = self._resolve_asset_paths(asset_id)
        assets_dir = self.scene_dir.resolve() / "assets"
        anchors_data: dict[str, Any] = {}
        if anchors_path.is_file():
            with contextlib.suppress(OSError, json.JSONDecodeError, ValueError, TypeError):
                anchors_data = json.loads(anchors_path.read_text(encoding="utf-8"))

        layer_paths: dict[str, Path] = {}
        for source in (
            entry.get("layers") if isinstance(entry, dict) else None,
            anchors_data.get("layers"),
        ):
            if isinstance(source, dict):
                for lkey, lraw in source.items():
                    if isinstance(lraw, str):
                        resolved = _resolve_layer_file(
                            lraw,
                            anchors_path if anchors_path.is_file() else None,
                            workspace_root=workspace_root,
                        )
                        if resolved is not None:
                            layer_paths[str(lkey)] = resolved

        if (
            not layer_paths
            and isinstance(entry, dict)
            and isinstance(entry.get("layer_paths"), list)
        ):
            for idx, lraw in enumerate(entry["layer_paths"][:6]):
                if isinstance(lraw, str):
                    resolved = _resolve_layer_file(
                        lraw,
                        anchors_path if anchors_path.is_file() else None,
                        workspace_root=workspace_root,
                    )
                    if resolved is not None:
                        layer_paths[f"layer_{idx}"] = resolved

        for idx in range(6):
            lkey = f"layer_{idx}"
            if lkey not in layer_paths:
                sib = assets_dir / f"{asset_id}_{lkey}.png"
                if sib.is_file():
                    layer_paths[lkey] = sib

        if not layer_paths and png_path.is_file():
            layer_paths["layer_0"] = png_path

        if not layer_paths:
            raise FileNotFoundError(
                f"No diorama layers or PNG found for asset_id={asset_id!r} under {assets_dir}"
            )

        ordered = dict(
            sorted(layer_paths.items(), key=lambda kv: _diorama_layer_sort_key(kv[0]))[:6]
        )
        diorama = ParallaxDiorama(
            ordered,
            anchors_path=anchors_path if anchors_path.is_file() else None,
            overscan=overscan,
            scrim_color=resolved_scrim,
            scene=self,
            asset_id=asset_id,
        )
        self.stage.register(register_as or asset_id, diorama)
        diorama._ctl_plane = "diorama"
        return diorama

    def _resolve_workspace_root(self) -> Path:
        """Resolve the chapter workspace root from ``self.scene_dir``."""
        scene_dir = self.scene_dir.resolve()
        if scene_dir.parent.name == "04_scenes" and len(scene_dir.parents) >= 2:
            return scene_dir.parents[1]
        if (scene_dir / "02_pedagogy" / "experiments").is_dir():
            return scene_dir
        if len(scene_dir.parents) >= 2:
            return scene_dir.parents[1]
        return scene_dir

    def load_experiment(
        self,
        exp_id: str,
        *,
        require_assertions_passed: bool = True,
    ) -> dict[str, Any]:
        """Read-only loader for frozen Stage 2b ``ExperimentArtifact`` JSON ($0 re-renders).

        Resolves ``02_pedagogy/experiments/<exp_id>.json`` relative to the chapter
        workspace, verifies ``ExperimentArtifact`` schema + ``artifact_sha256`` integrity
        (and sanity assertions when ``require_assertions_passed=True``) via
        ``run_experiments.load_and_verify_experiment()``, and records ``exp_id`` +
        ``artifact_sha256`` so ``tear_down()`` writes ``experiment_refs.json`` atomically.
        """
        raw_ref = str(exp_id).strip()
        if not raw_ref:
            raise ValueError("exp_id must be a non-empty experiment identifier or path")

        scripts_dir = str(Path(__file__).resolve().parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import run_experiments

        ws_root = self._resolve_workspace_root()
        ref_path = Path(raw_ref)
        if ref_path.is_absolute():
            artifact_path = ref_path
        else:
            artifact_path = run_experiments.resolve_experiment_artifact_path(ws_root, raw_ref)
            if not artifact_path.is_file() and raw_ref.replace("\\", "/").startswith(
                "experiments/"
            ):
                alt = ws_root / "02_pedagogy" / raw_ref
                if alt.is_file():
                    artifact_path = alt

        artifact = run_experiments.load_and_verify_experiment(
            artifact_path,
            require_assertions_passed=require_assertions_passed,
        )

        artifact_rel = artifact_path.as_posix()
        with contextlib.suppress(ValueError):
            artifact_rel = artifact_path.resolve().relative_to(ws_root.resolve()).as_posix()

        if not hasattr(self, "_experiment_refs"):
            self._experiment_refs = []
        if not hasattr(self, "_loaded_experiments"):
            self._loaded_experiments = []

        entry = {
            "exp_id": artifact.exp_id,
            "artifact_path": artifact_rel,
            "artifact_sha256": artifact.artifact_sha256,
        }
        existing_idx = next(
            (
                i
                for i, item in enumerate(self._experiment_refs)
                if item["exp_id"] == artifact.exp_id
            ),
            None,
        )
        if existing_idx is None:
            self._experiment_refs.append(entry)
            self._loaded_experiments.append((artifact.exp_id, artifact.artifact_sha256))
        else:
            self._experiment_refs[existing_idx] = entry
            self._loaded_experiments[existing_idx] = (artifact.exp_id, artifact.artifact_sha256)

        return artifact.model_dump(mode="json")

    def _detach_hud_updater(self, mobj: Mobject) -> None:
        updater = getattr(mobj, "_ctl_hud_updater", None)
        if updater is not None:
            with contextlib.suppress(ValueError, TypeError):
                mobj.remove_updater(updater)
            mobj._ctl_hud_updater = None

    def pin_to_hud(self, mobj: Mobject, *, z_index: float = 50.0) -> Mobject:
        """Lock ``mobj`` statelessly to the camera viewport so zooms/dollies keep HUD chrome steady."""
        self._detach_hud_updater(mobj)

        base_fw = (
            float(self._default_cam_width)
            if self._default_cam_width is not None
            else float(config.frame_width)
        )
        aspect = float(config.frame_width) / max(float(config.frame_height), 1e-6)
        base_fh = base_fw / aspect
        base_c = (
            self._default_cam_center.copy()
            if self._default_cam_center is not None
            else ORIGIN.copy()
        )

        anchor = getattr(mobj, "_ctl_hud_anchor", None)
        if anchor is None:
            canon_c = mobj.get_center().copy()
            nx = float(canon_c[0] - base_c[0]) / max(base_fw, 1e-6)
            ny = float(canon_c[1] - base_c[1]) / max(base_fh, 1e-6)
            nz = float(canon_c[2])
            anchor = (nx, ny, nz, float(mobj.width), float(mobj.height), base_fw)
            mobj._ctl_hud_anchor = anchor

        nx, ny, nz, base_mob_w, base_mob_h, anchor_base_fw = anchor
        mobj._ctl_plane = "hud"
        mobj._ctl_hud_pinned = True
        mobj.set_z_index(float(z_index))

        def _hud_pin_updater(mob: Mobject) -> None:
            cam_frame = getattr(self.camera, "frame", None)
            if cam_frame is None:
                return
            cam_w = float(cam_frame.width)
            cam_h = float(cam_frame.height)
            cam_c = cam_frame.get_center()
            scale_factor = cam_w / max(anchor_base_fw, 1e-6)
            if base_mob_w > 1e-6:
                target_w = base_mob_w * scale_factor
                cur_w = float(mob.width)
                if cur_w > 1e-6 and abs(cur_w - target_w) > 1e-7:
                    mob.scale(target_w / cur_w)
            elif base_mob_h > 1e-6:
                target_h = base_mob_h * scale_factor
                cur_h = float(mob.height)
                if cur_h > 1e-6 and abs(cur_h - target_h) > 1e-7:
                    mob.scale(target_h / cur_h)
            target_c = np.array(
                [float(cam_c[0]) + nx * cam_w, float(cam_c[1]) + ny * cam_h, nz],
                dtype=float,
            )
            if float(np.linalg.norm(mob.get_center() - target_c)) > 1e-7:
                mob.move_to(target_c)

        mobj._ctl_hud_updater = _hud_pin_updater
        mobj.add_updater(_hud_pin_updater)
        _hud_pin_updater(mobj)
        return mobj

    def swap_header(
        self,
        title: str,
        *,
        act_label: str | None = None,
        step_index: int | None = None,
        step_total: int | None = None,
        accent_color: str | None = None,
        badge_text: str | None = None,
        badge_color: str | None = None,
        font_size: float = 32,
        font: str | None = None,
        run_time: float = 0.40,
        sfx: str | None = "whoosh_in",
        hud_pinned: bool = True,
    ) -> HeaderBar:
        """Install or sequentially swap the active ``HeaderBar`` with zero double-exposure."""
        new_hdr = HeaderBar(
            title,
            act_label=act_label,
            step_index=step_index,
            step_total=step_total,
            accent_color=accent_color,
            badge_text=badge_text,
            badge_color=badge_color,
            font_size=font_size,
            font=font,
            hud_pinned=hud_pinned,
        )
        if hud_pinned:
            self.pin_to_hud(new_hdr)
        if sfx:
            self.sfx(sfx)

        cam_frame = getattr(self.camera, "frame", None)
        base_fw = (
            float(self._default_cam_width)
            if self._default_cam_width is not None
            else float(config.frame_width)
        )
        cam_scale = float(cam_frame.width) / max(base_fw, 1e-6) if cam_frame is not None else 1.0

        old_hdr = self._active_header
        if old_hdr is None or old_hdr not in self.mobjects:
            if old_hdr is not None:
                self._detach_hud_updater(old_hdr)
            self.stage.register("__header__", new_hdr)
            self._active_header = new_hdr
            self.play(enter(new_hdr, direction=DOWN * (0.14 * cam_scale), run_time=run_time))
            return new_hdr

        self._detach_hud_updater(old_hdr)
        fps = max(1, self.timeline.fps)
        out_rt = max(1.0 / fps, float(run_time) * 0.45)
        in_rt = max(1.0 / fps, float(run_time) * 0.55)
        self.play(
            Succession(
                FadeOut(
                    old_hdr,
                    shift=UP * (0.10 * cam_scale),
                    run_time=out_rt,
                    rate_func=Ease.in_cubic,
                ),
                FadeIn(
                    new_hdr,
                    shift=DOWN * (0.10 * cam_scale),
                    run_time=in_rt,
                    rate_func=Ease.out_cubic,
                ),
            )
        )
        self.remove(old_hdr)
        self.stage.register("__header__", new_hdr)
        self._active_header = new_hdr
        return new_hdr

    def hide_header(self, run_time: float = 0.25) -> Animation | None:
        """Return a clean exit animation clearing the active ``HeaderBar`` for full-bleed cinema shots."""
        old_hdr = self._active_header
        self._active_header = None
        self.stage._registry.pop("__header__", None)
        if old_hdr is None:
            return None
        self._detach_hud_updater(old_hdr)
        if old_hdr not in self.mobjects:
            return None
        cam_frame = getattr(self.camera, "frame", None)
        base_fw = (
            float(self._default_cam_width)
            if self._default_cam_width is not None
            else float(config.frame_width)
        )
        cam_scale = float(cam_frame.width) / max(base_fw, 1e-6) if cam_frame is not None else 1.0
        if float(run_time) <= 0.0:
            self.remove(old_hdr)
            return None
        return FadeOut(
            old_hdr,
            shift=UP * (0.10 * cam_scale),
            run_time=float(run_time),
            rate_func=Ease.in_cubic,
        )

    def wait_to(self, t_s: float) -> float:
        """Advance scene timeline cleanly to absolute timestamp ``t_s`` (frame-snapped)."""
        delta = self.timeline.snap(float(t_s) - self.timeline.now())
        if delta >= 1.0 / max(self.timeline.fps, 1) - 1e-6:
            self.wait(delta)
            return delta
        return 0.0

    def _install_fast_axis_aligned_image_renderer(self) -> None:
        """Accelerate axis-aligned ``ImageMobject`` blits with viewport-clipped SIMD ``BICUBIC`` resize
        and V6 dual-mode compositing (``multiply`` on light paper, cached exterior-aware ``chalk_key``
        on matte chalkboard, standard ``alpha`` for cards/diagrams).
        """
        cam = self.camera
        orig_display = getattr(cam, "display_image_mobject", None)
        if orig_display is None or getattr(cam, "_ctl_fast_img_installed", False):
            return

        def _fast_display_image_mobject(image_mobject: Any, pixel_array: np.ndarray) -> None:
            raw_arr = image_mobject.get_pixel_array()
            if raw_arr.ndim == 3 and raw_arr.shape[2] >= 4 and int(raw_arr[:, :, 3].max()) == 0:
                return

            pts = image_mobject.points
            if len(pts) != 4:
                orig_display(image_mobject, pixel_array)
                return

            tc = cam.points_to_subpixel_coords(image_mobject, pts)
            # Axis-aligned, unrotated, unflipped quad check in pixel coordinates
            if not (
                abs(float(tc[0, 1] - tc[1, 1])) < 0.05
                and abs(float(tc[2, 1] - tc[3, 1])) < 0.05
                and abs(float(tc[0, 0] - tc[2, 0])) < 0.05
                and abs(float(tc[1, 0] - tc[3, 0])) < 0.05
                and float(tc[1, 0] - tc[0, 0]) > 0.5
                and float(tc[2, 1] - tc[0, 1]) > 0.5
            ):
                orig_display(image_mobject, pixel_array)
                return

            pw = int(cam.pixel_width)
            ph = int(cam.pixel_height)
            tx0, ty0 = float(tc[0, 0]), float(tc[0, 1])
            tx1, ty1 = float(tc[1, 0]), float(tc[2, 1])
            tw = tx1 - tx0
            th = ty1 - ty0

            vx0 = max(0, math.floor(tx0))
            vy0 = max(0, math.floor(ty0))
            vx1 = min(pw, math.ceil(tx1))
            vy1 = min(ph, math.ceil(ty1))
            if vx1 <= vx0 or vy1 <= vy0:
                return

            blend_mode = str(getattr(image_mobject, "_ctl_blend_mode", "alpha")).strip().lower()
            src_arr = raw_arr
            if src_arr.ndim == 3 and src_arr.shape[2] == 3:
                rgba_buf = np.empty((src_arr.shape[0], src_arr.shape[1], 4), dtype=np.uint8)
                rgba_buf[..., :3] = src_arr
                rgba_buf[..., 3] = 255
                src_arr = rgba_buf

            if blend_mode == "chalk_key" and not _image_has_transparent_border(src_arr):
                target_rgb = ctl_tokens.hex_to_rgb(_C.CANVAS_BG)
                key_sig = (
                    id(raw_arr),
                    src_arr.shape[:2],
                    target_rgb,
                    src_arr[::64, ::64, :3].tobytes(),
                )
                cached_keyed = getattr(image_mobject, "_ctl_chalk_keyed_cache", None)
                if cached_keyed is not None and cached_keyed[0] == key_sig:
                    keyed_base = cached_keyed[1]
                else:
                    opaque_in = np.empty_like(src_arr)
                    opaque_in[..., :3] = src_arr[..., :3]
                    opaque_in[..., 3] = 255
                    keyed_base = extract_chalk_key_rgba(opaque_in, target_bg_rgb=target_rgb)
                    image_mobject._ctl_chalk_keyed_cache = (key_sig, keyed_base)
                if int(src_arr[:, :, 3].min()) < 255:
                    src_arr = keyed_base.copy()
                    src_arr[..., 3] = np.clip(
                        (
                            keyed_base[..., 3].astype(np.float32)
                            * (src_arr[..., 3].astype(np.float32) / 255.0)
                        ),
                        0.0,
                        255.0,
                    ).astype(np.uint8)
                else:
                    src_arr = keyed_base

            src_h, src_w = src_arr.shape[0], src_arr.shape[1]
            su0 = max(0.0, min(float(src_w), (vx0 - tx0) * src_w / tw))
            sv0 = max(0.0, min(float(src_h), (vy0 - ty0) * src_h / th))
            su1 = max(0.0, min(float(src_w), (vx1 - tx0) * src_w / tw))
            sv1 = max(0.0, min(float(src_h), (vy1 - ty0) * src_h / th))
            if su1 <= su0 or sv1 <= sv0:
                return

            cache_key = (
                id(raw_arr),
                blend_mode,
                vx0,
                vy0,
                vx1,
                vy1,
                round(su0, 3),
                round(sv0, 3),
                round(su1, 3),
                round(sv1, 3),
                image_mobject.resampling_algorithm,
                src_arr[::64, ::64, :].tobytes(),
            )
            cached = getattr(image_mobject, "_ctl_blit_cache", None)
            if cached is not None and cached[0] == cache_key:
                resized = cached[1]
            else:
                sub_img = Image.fromarray(src_arr, mode="RGBA")
                resized = sub_img.resize(
                    (vx1 - vx0, vy1 - vy0),
                    resample=image_mobject.resampling_algorithm,
                    box=(su0, sv0, su1, sv1),
                )
                image_mobject._ctl_blit_cache = (cache_key, resized)

            if blend_mode == "multiply":
                blended_arr = composite_multiply_rgba(
                    pixel_array[vy0:vy1, vx0:vx1],
                    np.asarray(resized, dtype=np.uint8),
                )
                pixel_array[vy0:vy1, vx0:vx1] = blended_arr.astype(
                    cam.pixel_array_dtype, copy=False
                )
                return

            dst_slice = Image.fromarray(pixel_array[vy0:vy1, vx0:vx1], mode=cam.image_mode)
            if dst_slice.mode != "RGBA":
                dst_slice = dst_slice.convert("RGBA")
            blended = Image.alpha_composite(dst_slice, resized)
            if blended.mode != cam.image_mode:
                blended = blended.convert(cam.image_mode)
            pixel_array[vy0:vy1, vx0:vx1] = np.array(blended, dtype=cam.pixel_array_dtype)

        cam.display_image_mobject = _fast_display_image_mobject
        cam._ctl_fast_img_installed = True

    def _wrap_camera_anim_with_dioramas(
        self,
        cam_anim: Any,
        *,
        run_time: float,
    ) -> Any:
        dioramas = [m for m in self.mobjects if isinstance(m, ParallaxDiorama)]
        if not dioramas:
            return cam_anim
        built_cam = cam_anim.build() if hasattr(cam_anim, "build") else cam_anim
        sync_anims = [
            UpdateFromAlphaFunc(
                d,
                lambda _mob, _alpha, _d=d: _d.update_parallax(),
                run_time=float(run_time),
            )
            for d in dioramas
        ]
        return AnimationGroup(built_cam, *sync_anims, run_time=float(run_time))

    def camera_push(
        self,
        scale: float = 0.92,
        target: Mobject | np.ndarray | None = None,
        *,
        run_time: float = 0.8,
        rate_func: Callable[[float], float] = Ease.in_out_cubic,
        caption_safe_bias: bool = True,
    ) -> Animation:
        """Smoothly push the ``MovingCameraScene`` frame toward ``target`` above caption band."""
        if self._default_cam_width is None:
            self._default_cam_width = float(self.camera.frame.width)
            self._default_cam_center = self.camera.frame.get_center().copy()

        target_w = self._default_cam_width * float(scale)
        aspect = float(config.frame_width) / max(float(config.frame_height), 1e-6)
        target_h = target_w / aspect
        if isinstance(target, Mobject):
            pt = target.get_center().copy()
        elif target is not None:
            pt = np.array(target, dtype=float)
        else:
            pt = self._default_cam_center.copy()
        if caption_safe_bias and float(scale) < 0.99:
            pt[1] -= 0.05 * target_h
        cam_anim = (
            self.camera.frame.animate(run_time=run_time, rate_func=rate_func)
            .set(width=target_w)
            .move_to(pt)
        )
        return self._wrap_camera_anim_with_dioramas(cam_anim, run_time=float(run_time))

    def camera_reset(
        self,
        *,
        run_time: float = 0.65,
        rate_func: Callable[[float], float] = Ease.in_out_cubic,
    ) -> Animation:
        """Smoothly restore the camera frame back to its initial default framing."""
        w = (
            self._default_cam_width
            if self._default_cam_width is not None
            else float(config.frame_width)
        )
        c = (
            self._default_cam_center.copy()
            if self._default_cam_center is not None
            else ORIGIN.copy()
        )
        cam_anim = (
            self.camera.frame.animate(run_time=run_time, rate_func=rate_func)
            .set(width=w)
            .move_to(c)
        )
        return self._wrap_camera_anim_with_dioramas(cam_anim, run_time=float(run_time))

    def mount_video_slot(
        self,
        asset_id: str,
        *,
        zone: SafeZone = LEFT_ZONE,
        duration_s: float,
        start_cue: str | None = None,
        start_s: float | None = None,
        accent_color: str | None = None,
        eyebrow: str | None = None,
        caption: str | None = None,
        corner_radius: float = 0.08,
        fade_in_s: float = 0.25,
        fade_out_s: float = 0.25,
        apply_saturation_grade: bool = False,
        strip_audio: bool = True,
        apply_book_lut: bool | None = None,
        register_as: str | None = None,
        bezel: bool | None = None,
    ) -> Group:
        """Mount a pre-rendered ``html_motion`` / ``omni_video`` slot (keyframe in draft, sidecar in final)."""
        resolved_accent = accent_color if accent_color is not None else _C.PRIMARY
        body_font = _active_body_font()
        quality = os.environ.get("CTL_RENDER_QUALITY", "draft").strip().lower()
        is_final = quality.startswith("final")
        effective_bezel = (zone != FULL_BLEED) if bezel is None else bool(bezel)
        png_path, anchors_path, mp4_path, index_entry, workspace_root = self._resolve_asset_paths(
            asset_id
        )

        # Also check anchors.json for mp4_path & producer metadata if available
        anchors_data: dict[str, Any] = {}
        if anchors_path.is_file():
            with contextlib.suppress(OSError, json.JSONDecodeError, ValueError, TypeError):
                anchors_data = json.loads(anchors_path.read_text(encoding="utf-8"))
                if not mp4_path.is_file() and isinstance(anchors_data.get("mp4_path"), str):
                    resolved_mp4 = _resolve_layer_file(
                        anchors_data["mp4_path"], anchors_path, workspace_root=workspace_root
                    )
                    if resolved_mp4 is not None:
                        mp4_path = resolved_mp4

        producer = str(
            anchors_data.get("producer")
            or (index_entry.get("producer") if isinstance(index_entry, Mapping) else "")
            or ""
        )
        effective_apply_book_lut = (
            (producer == "omni_video") if apply_book_lut is None else bool(apply_book_lut)
        )

        # Runtime L16d guard: strip_audio=False is allowed ONLY in silent cold opens / stingers
        if not strip_audio:
            if start_cue is not None:
                if start_cue not in self.timeline._cues:
                    raise KeyError(
                        f"Unknown start_cue {start_cue!r} in mount_video_slot({asset_id!r})"
                    )
                guard_t0 = float(self.timeline._cues[start_cue])
            elif start_s is not None:
                guard_t0 = float(start_s)
            else:
                guard_t0 = self.timeline.now()
            guard_t1 = guard_t0 + max(0.0, float(duration_s))
            for sp_start, sp_end, bid in self.timeline.spoken_intervals():
                overlap = min(guard_t1, sp_end) - max(guard_t0, sp_start)
                if overlap > 1e-6:
                    raise ValueError(
                        f"mount_video_slot({asset_id!r}, strip_audio=False) slot "
                        f"[{guard_t0:.3f}s, {guard_t1:.3f}s] overlaps active spoken narration "
                        f"in beat {bid!r} [{sp_start:.3f}s, {sp_end:.3f}s] by {overlap:.3f}s; "
                        "strip_audio=False is allowed ONLY during silent cold opens/stingers."
                    )

        if not is_final or not mp4_path.is_file():
            if not effective_bezel:
                if png_path.is_file():
                    card = AnchorOverlayCard(
                        png_path,
                        anchors_path=anchors_path if anchors_path.is_file() else None,
                        zone=None,
                    )
                    fit_in_zone(
                        card,
                        zone,
                        buff=0.0,
                        allow_upscale=(zone == FULL_BLEED),
                        scene=self,
                    )
                    if zone == FULL_BLEED:
                        card._ctl_plane = "diorama"
                    slot: Group = Group(card)
                    slot.card = card
                    slot.viewport = card
                else:
                    viewport = Rectangle(
                        width=zone.width,
                        height=zone.height,
                        fill_color=_C.CANVAS_BG,
                        fill_opacity=1.0,
                        stroke_width=0.0,
                    ).move_to(zone.center)
                    if zone == FULL_BLEED:
                        viewport._ctl_plane = "diorama"
                    slot = Group(viewport)
                    slot.card = viewport
                    slot.viewport = viewport
                slot.bg = None
                slot.glow = None
                slot.border = None
                slot.sheen = None
                slot.eyebrow_mob = None
                slot.caption_mob = None
                slot._ctl_name = f"video_slot:{asset_id}"
                if zone == FULL_BLEED:
                    slot._ctl_plane = "diorama"
            elif png_path.is_file():
                slot = EditorialFrame(
                    png_path,
                    zone=zone,
                    accent_color=resolved_accent,
                    eyebrow=eyebrow,
                    caption=caption,
                    corner_radius=corner_radius,
                    anchors_path=anchors_path if anchors_path.is_file() else None,
                )
            else:
                # Deterministic theme-native placeholder when no PNG exists yet
                slot = Group()
                ph_w = max(2.0, zone.width - 0.5)
                ph_h = min(zone.height - 0.5, ph_w * 9.0 / 16.0)
                bg, glow, border, sheen = _build_card_chrome_layers(
                    ph_w,
                    ph_h,
                    corner_radius=corner_radius,
                    fill_color=_C.CARD_BG,
                    fill_opacity=0.96,
                    border_color=_C.CARD_BORDER,
                    accent_color=resolved_accent,
                    glow=False,
                )
                viewport = RoundedRectangle(
                    width=max(0.8, ph_w - 0.24),
                    height=max(0.5, ph_h - 0.24),
                    corner_radius=max(0.02, corner_radius - 0.02),
                    fill_color=_C.CANVAS_BG,
                    fill_opacity=1.0,
                    stroke_width=0.0,
                )
                slot.bg = bg
                slot.card = viewport
                slot.border = border
                slot.sheen = sheen
                slot.add(bg)
                if glow is not None:
                    slot.add(glow)
                slot.add(viewport, border, sheen)
                fit_in_zone(slot, zone, buff=0.15, scene=self)
                slot._ctl_name = f"video_slot:{asset_id}"

            def _ken_burns(dur: float | None = None, *, scale: float = 1.04) -> Animation:
                kb_dur = max(0.1, float(dur if dur is not None else duration_s))
                return slot.card.animate(run_time=kb_dur, rate_func=linear).scale(scale)

            slot.ken_burns = _ken_burns
            self.stage.register(register_as or asset_id, slot)
            if not effective_bezel and zone == FULL_BLEED:
                slot._ctl_plane = "diorama"
            return slot

        # Final mode with existing MP4: build bezel or bezel-free placeholder + VideoOverlaySpec
        aspect = 16.0 / 9.0
        canvas_px = anchors_data.get("canvas_px")
        if isinstance(canvas_px, dict) and canvas_px.get("width") and canvas_px.get("height"):
            aspect = max(0.25, float(canvas_px["width"]) / float(canvas_px["height"]))
        elif png_path.is_file():
            with contextlib.suppress(OSError, ValueError, TypeError), Image.open(png_path) as im:
                if im.height > 0:
                    aspect = max(0.25, float(im.width) / float(im.height))

        res_w = int(config.pixel_width)
        res_h = int(config.pixel_height)
        fw = float(config.frame_width)
        fh = float(config.frame_height)

        if not effective_bezel:
            if zone == FULL_BLEED:
                vp_w = FULL_BLEED.width
                vp_h = FULL_BLEED.height
            else:
                avail_w = max(0.5, zone.width)
                avail_h = max(0.5, zone.height)
                if avail_w / avail_h > aspect:
                    vp_h = avail_h
                    vp_w = vp_h * aspect
                else:
                    vp_w = avail_w
                    vp_h = vp_w / aspect
            viewport = Rectangle(
                width=vp_w,
                height=vp_h,
                fill_color=_C.CANVAS_BG,
                fill_opacity=1.0,
                stroke_width=0.0,
            ).move_to(zone.center)
            bezel_grp = Group(viewport)
            bezel_grp.bg = None
            bezel_grp.glow = None
            bezel_grp.viewport = viewport
            bezel_grp.card = viewport
            bezel_grp.border = None
            bezel_grp.sheen = None
            bezel_grp.eyebrow_mob = None
            bezel_grp.caption_mob = None
            bezel_grp._ctl_name = f"video_slot:{asset_id}"

            if zone == FULL_BLEED:
                viewport._ctl_plane = "diorama"
                bezel_grp._ctl_plane = "diorama"
                px_x, px_y, px_w, px_h = 0, 0, res_w, res_h
            else:
                vp_bbox = _mobject_world_bbox(viewport)
                if vp_bbox is None:
                    x0, y0, x1, y1 = -vp_w / 2.0, -vp_h / 2.0, vp_w / 2.0, vp_h / 2.0
                else:
                    x0, y0, x1, y1 = vp_bbox
                px_x0 = round(((x0 + fw / 2.0) / fw) * res_w)
                px_x1 = round(((x1 + fw / 2.0) / fw) * res_w)
                px_y0 = round(((fh / 2.0 - y1) / fh) * res_h)
                px_y1 = round(((fh / 2.0 - y0) / fh) * res_h)
                px_x = max(0, min(res_w - 2, px_x0))
                px_y = max(0, min(res_h - 2, px_y0))
                px_w = max(2, min(res_w - px_x, px_x1 - px_x))
                px_h = max(2, min(res_h - px_y, px_y1 - px_y))
                px_w = max(2, px_w - (px_w % 2))
                px_h = max(2, px_h - (px_h % 2))
            corner_radius_px = 0
        else:
            pad = 0.12
            buff = 0.15
            header_h = 0.34 if eyebrow else 0.0
            footer_h = 0.30 if caption else 0.0
            avail_w = max(1.0, zone.width - 2.0 * buff - 2.0 * pad)
            avail_h = max(0.8, zone.height - 2.0 * buff - 2.0 * pad - header_h - footer_h)
            if avail_w / avail_h > aspect:
                vp_h = avail_h
                vp_w = vp_h * aspect
            else:
                vp_w = avail_w
                vp_h = vp_w / aspect

            frame_w = vp_w + 2.0 * pad
            frame_h = vp_h + 2.0 * pad + header_h + footer_h
            bg, glow, border, sheen = _build_card_chrome_layers(
                frame_w,
                frame_h,
                corner_radius=corner_radius,
                fill_color=_C.CARD_BG,
                fill_opacity=0.96,
                border_color=_C.CARD_BORDER,
                accent_color=resolved_accent,
                glow=False,
                border_width=1.8,
            )
            if glow is not None:
                glow._ctl_is_backdrop = True
            vp_center_y = (footer_h - header_h) / 2.0
            viewport = RoundedRectangle(
                width=vp_w,
                height=vp_h,
                corner_radius=max(0.02, corner_radius - 0.02),
                fill_color=_C.CANVAS_BG,
                fill_opacity=1.0,
                stroke_width=0.0,
            ).move_to(np.array([0.0, vp_center_y, 0.0]))

            bezel_grp = Group()
            bezel_grp.bg = bg
            bezel_grp.glow = glow
            bezel_grp.viewport = viewport
            bezel_grp.card = viewport
            bezel_grp.border = border
            bezel_grp.sheen = sheen
            bezel_grp.add(bg)
            if glow is not None:
                bezel_grp.add(glow)
            bezel_grp.add(viewport, border, sheen)

            bezel_grp.eyebrow_mob = None
            if eyebrow:
                eb = ProseText(eyebrow.upper(), font_size=14, color=resolved_accent, font=body_font)
                if eb.width > vp_w:
                    eb.scale_to_fit_width(vp_w)
                eb.move_to(
                    np.array(
                        [
                            -frame_w / 2.0 + pad + eb.width / 2.0,
                            frame_h / 2.0 - pad - header_h / 2.0 + 0.02,
                            0.0,
                        ]
                    )
                )
                bezel_grp.eyebrow_mob = eb
                bezel_grp.add(eb)

            bezel_grp.caption_mob = None
            if caption:
                cap = ProseText(caption, font_size=18, color=_C.MUTED, font=body_font)
                if cap.width > vp_w:
                    cap.scale_to_fit_width(vp_w)
                cap.move_to(
                    np.array(
                        [
                            -frame_w / 2.0 + pad + cap.width / 2.0,
                            -frame_h / 2.0 + pad + footer_h / 2.0 - 0.02,
                            0.0,
                        ]
                    )
                )
                bezel_grp.caption_mob = cap
                bezel_grp.add(cap)

            fit_in_zone(bezel_grp, zone, buff=buff, scene=self)
            bezel_grp._ctl_name = f"video_slot:{asset_id}"

            # Project viewport world bbox into target pixel coordinates
            vp_bbox = _mobject_world_bbox(viewport)
            if vp_bbox is None:
                x0, y0, x1, y1 = -vp_w / 2.0, -vp_h / 2.0, vp_w / 2.0, vp_h / 2.0
            else:
                x0, y0, x1, y1 = vp_bbox
            px_x0 = round(((x0 + fw / 2.0) / fw) * res_w)
            px_x1 = round(((x1 + fw / 2.0) / fw) * res_w)
            px_y0 = round(((fh / 2.0 - y1) / fh) * res_h)
            px_y1 = round(((fh / 2.0 - y0) / fh) * res_h)
            px_x = max(0, min(res_w - 2, px_x0))
            px_y = max(0, min(res_h - 2, px_y0))
            px_w = max(2, min(res_w - px_x, px_x1 - px_x))
            px_h = max(2, min(res_h - px_y, px_y1 - px_y))
            px_w = max(2, px_w - (px_w % 2))
            px_h = max(2, px_h - (px_h % 2))
            corner_radius_px = min(200, max(0, round(float(corner_radius) * (res_h / fh))))

        if start_cue is not None:
            if start_cue not in self.timeline._cues:
                raise KeyError(f"Unknown start_cue {start_cue!r} in mount_video_slot({asset_id!r})")
            t0 = float(self.timeline._cues[start_cue])
        elif start_s is not None:
            t0 = float(start_s)
        else:
            t0 = self.timeline.now()

        fps = max(1, min(120, round(float(config.frame_rate))))
        start_frame = max(0, round(t0 * fps))
        end_frame = start_frame + max(1, round(float(duration_s) * fps))
        fade_in_frames = min(90, max(0, round(float(fade_in_s) * fps)))
        fade_out_frames = min(90, max(0, round(float(fade_out_s) * fps)))

        mp4_rel = mp4_path.as_posix()
        if workspace_root is not None:
            with contextlib.suppress(ValueError):
                mp4_rel = mp4_path.resolve().relative_to(workspace_root.resolve()).as_posix()

        self._video_overlays.append(
            {
                "asset_id": asset_id,
                "mp4_path": mp4_rel,
                "start_frame": start_frame,
                "end_frame": end_frame,
                "rect_px": [px_x, px_y, px_w, px_h],
                "corner_radius_px": corner_radius_px,
                "fade_in_frames": fade_in_frames,
                "fade_out_frames": fade_out_frames,
                "apply_saturation_grade": bool(apply_saturation_grade),
                "strip_audio": bool(strip_audio),
                "apply_book_lut": bool(effective_apply_book_lut),
            }
        )

        if not strip_audio:
            ambient_wav: Path | None = None
            raw_amb = anchors_data.get("ambient_wav_path")
            if isinstance(raw_amb, str) and raw_amb.strip():
                ambient_wav = _resolve_layer_file(
                    raw_amb, anchors_path, workspace_root=workspace_root
                )
            if ambient_wav is None:
                cand_wav = mp4_path.with_name(f"{asset_id}_ambient.wav")
                if cand_wav.is_file():
                    ambient_wav = cand_wav
            if ambient_wav is not None:
                wav_rel = ambient_wav.as_posix()
                if workspace_root is not None:
                    with contextlib.suppress(ValueError):
                        wav_rel = (
                            ambient_wav.resolve().relative_to(workspace_root.resolve()).as_posix()
                        )
                if not hasattr(self, "_ambient_clips"):
                    self._ambient_clips = []
                self._ambient_clips.append(
                    {
                        "asset_id": asset_id,
                        "wav_path": wav_rel,
                        "start_frame": start_frame,
                        "end_frame": end_frame,
                        "volume_db": 0.0,
                        "beat_id": self.timeline._active_beat_id,
                    }
                )

        def _noop_ken_burns(dur: float | None = None, *, scale: float = 1.04) -> Animation:
            _ = scale
            return Wait(max(0.0, float(dur if dur is not None else duration_s)))

        bezel_grp.ken_burns = _noop_ken_burns
        self.stage.register(register_as or asset_id, bezel_grp)
        if not effective_bezel and zone == FULL_BLEED:
            bezel_grp._ctl_plane = "diorama"
        return bezel_grp

    def sfx(
        self,
        cue_name: str,
        *,
        offset_s: float = 0.0,
        volume_db: float = 0.0,
        beat_id: str | None = None,
        align: Literal["start", "apex"] = "start",
        anim_run_time: float = 0.0,
    ) -> bool:
        """Schedule a bundled micro-SFX cue with 450ms refractory gating and optional apex sync."""
        if cue_name not in SFX_CUE_NAMES:
            raise ValueError(
                f"Unknown SFX cue {cue_name!r}; expected one of {sorted(SFX_CUE_NAMES)}"
            )
        vol = float(volume_db)
        if not (-24.0 <= vol <= 6.0):
            raise ValueError(f"SFX volume_db must lie in [-24.0, 6.0]; got {vol}")
        if align not in ("start", "apex"):
            raise ValueError(f"Unknown SFX align {align!r}; expected 'start' or 'apex'")

        apex_offset_s = 0.0
        if align == "apex":
            if cue_name in _SFX_SWELL_CUES:
                apex_offset_s = SFX_SWELL_LEAD_S
            elif cue_name in _SFX_IMPACT_CUES:
                apex_offset_s = 0.5 * max(0.0, float(anim_run_time))

        fps = max(1, min(120, round(float(config.frame_rate))))
        event_s = max(0.0, self.timeline.now() + float(offset_s) + apex_offset_s)
        if (
            cue_name not in _SFX_PRIORITY_CUES
            and (event_s - self._last_sfx_time_s) < SFX_REFRACTORY_S - 1e-9
        ):
            return False

        self._last_sfx_time_s = max(self._last_sfx_time_s, event_s)
        frame = max(0, round(event_s * fps))
        resolved_beat_id = beat_id if beat_id is not None else self.timeline._active_beat_id
        self._sfx_events.append(
            {
                "frame": frame,
                "cue_name": cue_name,
                "volume_db": round(vol, 3),
                "beat_id": resolved_beat_id,
            }
        )
        return True

    def verify_frame(self, label: str = "check") -> list[dict[str, Any]]:
        """Run plane-aware safe-frame, caption-band, intra-plane overlap, and image-budget QA checks."""
        cam_frame = getattr(self.camera, "frame", None)
        is_zoomed = (
            cam_frame is not None and float(cam_frame.width) < float(config.frame_width) - 0.1
        )
        half_w = float(config.frame_width) / 2.0
        half_h = float(config.frame_height) / 2.0
        now_s = round(self.timeline.now(), 4)
        found: list[dict[str, Any]] = []

        visible: list[tuple[str, Mobject, tuple[float, float, float, float], str]] = []
        raw_image_ids: set[int] = set()
        image_asset_ids: set[int] = set()
        seen_mob_ids: set[int] = set()

        for idx, mob in enumerate(_iter_qa_mobjects(self.mobjects)):
            if mob is cam_frame or isinstance(mob, ValueTracker):
                continue
            mob_id = id(mob)
            if mob_id in seen_mob_ids:
                continue
            seen_mob_ids.add(mob_id)

            plane = _resolve_mobject_plane(mob)
            has_card = isinstance(mob, AnchorOverlayCard)
            mob_img_ids: set[int] = set()
            for sub in mob.get_family():
                if isinstance(sub, ImageMobject):
                    mob_img_ids.add(id(sub))
                if isinstance(sub, AnchorOverlayCard):
                    has_card = True
            if mob_img_ids:
                raw_image_ids.update(mob_img_ids)
                if isinstance(mob, EditorialFrame):
                    image_asset_ids.add(id(mob.card))
                else:
                    parent_card = getattr(mob, "_ctl_parent_card", None)
                    image_asset_ids.add(id(parent_card) if parent_card is not None else mob_id)

            wbbox = _mobject_world_bbox(mob)
            if wbbox is None:
                continue
            vbbox = _project_bbox_to_viewport(wbbox, cam_frame)
            vx0, vy0, vx1, vy1 = vbbox
            if is_zoomed and (vx1 < -half_w or vx0 > half_w or vy1 < -half_h or vy0 > half_h):
                continue
            name = getattr(mob, "_ctl_name", None) or f"{type(mob).__name__}_{idx}"
            visible.append((name, mob, vbbox, plane))

            # EDGE_OVERFLOW & CAPTION_ZONE_INTRUSION apply ONLY to foreground 'content' & 'hud' planes
            if plane not in ("content", "hud"):
                continue
            # When intentionally zoomed into a detail anchor of an AnchorOverlayCard,
            # check the card's world-space safe bounds rather than flagging zoomed canvas bleed.
            check_box = wbbox if (is_zoomed and has_card and plane == "content") else vbbox
            x0, y0, x1, y1 = check_box
            if (
                x0 < SAFE_FRAME.x_min - 0.05
                or x1 > SAFE_FRAME.x_max + 0.05
                or y1 > SAFE_FRAME.y_max + 0.05
            ):
                found.append(
                    {
                        "code": "EDGE_OVERFLOW",
                        "severity": "ERROR",
                        "label": label,
                        "time_s": now_s,
                        "mobject": name,
                        "plane": plane,
                        "bbox": [round(v, 3) for v in check_box],
                        "message": f"`{name}` extends outside SAFE_FRAME at {label} (t={now_s}s).",
                    }
                )
            if y0 < BOTTOM_CAPTION_SAFE.y_max:
                found.append(
                    {
                        "code": "CAPTION_ZONE_INTRUSION",
                        "severity": "ERROR",
                        "label": label,
                        "time_s": now_s,
                        "mobject": name,
                        "plane": plane,
                        "bbox": [round(v, 3) for v in check_box],
                        "message": (
                            f"`{name}` bottom y={y0:.3f} intrudes into reserved "
                            f"BOTTOM_CAPTION_SAFE (y < {BOTTOM_CAPTION_SAFE.y_max}) at {label}."
                        ),
                    }
                )

        if len(image_asset_ids) > 5 or len(raw_image_ids) > 8:
            found.append(
                {
                    "code": "IMAGE_BUDGET_EXCEEDED",
                    "severity": "ERROR",
                    "label": label,
                    "time_s": now_s,
                    "count": len(raw_image_ids),
                    "asset_count": len(image_asset_ids),
                    "raw_image_count": len(raw_image_ids),
                    "message": (
                        f"{len(image_asset_ids)} distinct image assets "
                        f"({len(raw_image_ids)} raw ImageMobjects) exceed "
                        f"5-asset / 8-layer RAM cap."
                    ),
                }
            )

        # MOBJECT_OVERLAP checked STRICTLY WITHIN 'content' (content x content) and 'hud' (hud x hud)
        for i in range(len(visible)):
            name_a, mob_a, box_a, plane_a = visible[i]
            if plane_a not in ("content", "hud") or getattr(mob_a, "_ctl_ignore_overlap", False):
                continue
            for j in range(i + 1, len(visible)):
                name_b, mob_b, box_b, plane_b = visible[j]
                if plane_b != plane_a or getattr(mob_b, "_ctl_ignore_overlap", False):
                    continue
                if (
                    getattr(mob_a, "_ctl_parent_card", None) is mob_b
                    or getattr(mob_b, "_ctl_parent_card", None) is mob_a
                ):
                    continue
                iou, iomin = _overlap_metrics(box_a, box_b)
                if iou > 0.08 or iomin > 0.15:
                    found.append(
                        {
                            "code": "MOBJECT_OVERLAP",
                            "severity": "ERROR",
                            "label": label,
                            "time_s": now_s,
                            "plane": plane_a,
                            "mobjects": [name_a, name_b],
                            "iou": round(iou, 4),
                            "iomin": round(iomin, 4),
                            "message": (
                                f"Overlap between `{name_a}` and `{name_b}` on plane `{plane_a}` "
                                f"at {label} (t={now_s}s, IoU={iou:.2f}, IoMin={iomin:.2f})."
                            ),
                        }
                    )

        self._geometry_violations.extend(found)
        return found

    def tear_down(self) -> None:
        self.verify_frame("scene_end")
        super().tear_down()

        if not self.scene_dir.is_dir():
            return

        offsets = self.timeline.to_actual_beat_offsets_dict()
        if self.timeline.manifest or offsets["beats"]:
            save_json_atomic(self.scene_dir / "actual_beat_offsets.json", offsets)

        fps_val = max(1, min(120, round(float(config.frame_rate))))
        if self._video_overlays:
            save_json_atomic(
                self.scene_dir / "video_overlays.json",
                {
                    "schema_version": "1.0",
                    "scene_id": self.timeline.scene_id,
                    "fps": fps_val,
                    "resolution": [int(config.pixel_width), int(config.pixel_height)],
                    "overlays": self._video_overlays,
                },
            )

        ambient_clips = getattr(self, "_ambient_clips", [])
        if self._sfx_events or ambient_clips:
            sfx_payload: dict[str, Any] = {
                "schema_version": "1.0",
                "scene_id": self.timeline.scene_id,
                "fps": fps_val,
                "events": self._sfx_events,
            }
            if ambient_clips:
                sfx_payload["ambient_clips"] = ambient_clips
            save_json_atomic(self.scene_dir / "sfx_events.json", sfx_payload)

        experiment_refs = getattr(self, "_experiment_refs", [])
        if experiment_refs:
            save_json_atomic(
                self.scene_dir / "experiment_refs.json",
                {
                    "schema_version": "1.0",
                    "scene_id": self.timeline.scene_id,
                    "experiments": experiment_refs,
                },
            )

        beat_timestamps: list[dict[str, Any]] = []
        manifest_beats = {b["beat_id"]: b for b in self.timeline.manifest.get("beats", [])}
        for b in offsets["beats"]:
            mb = manifest_beats.get(b["beat_id"], {})
            speech_end = float(mb.get("speech_end_s", b["actual_end_s"]))
            climax = max(b["actual_start_s"], min(b["actual_end_s"], speech_end - 0.15))
            beat_timestamps.append(
                {
                    "beat_id": b["beat_id"],
                    "start_s": round(b["actual_start_s"], 4),
                    "end_s": round(b["actual_end_s"], 4),
                    "climax_s": round(climax, 4),
                }
            )
        if not beat_timestamps:
            total = round(max(self.timeline.now(), 0.0), 4)
            beat_timestamps.append(
                {
                    "beat_id": "scene_full",
                    "start_s": 0.0,
                    "end_s": total,
                    "climax_s": max(0.0, round(total - 0.15, 4)),
                }
            )

        all_violations = [*self._geometry_violations, *self._geometry_warnings]
        error_count = sum(1 for v in all_violations if v.get("severity") == "ERROR")
        warning_count = sum(1 for v in all_violations if v.get("severity") == "WARNING")
        report = {
            "schema_version": "1.0",
            "scene_id": self.timeline.scene_id,
            "passed": error_count == 0,
            "error_count": error_count,
            "warning_count": warning_count,
            "beat_timestamps_s": beat_timestamps,
            "violations": all_violations,
        }
        save_json_atomic(self.scene_dir / "geometry_report.json", report)


__all__ = [
    "AMBIENT_MOOD_FILES",
    "AMBIENT_MOOD_NAMES",
    "BLUE_C",
    "BORDER_SOFT",
    "BOTTOM_CAPTION_SAFE",
    "CANVAS_BG",
    "CANVAS_CENTER",
    "CANVAS_EDGE",
    "CARD_BG",
    "CARD_BG_ELEVATED",
    "CARD_BORDER",
    "CODE_INK",
    "CTL_PLANES",
    "DARK_INK",
    "DARK_INK_GUARD",
    "DIM_SCRIM_BG",
    "EQUATION_DOCK",
    "FULL_BLEED",
    "GOLD_C",
    "GREEN_C",
    "GREY_A",
    "GREY_B",
    "GREY_C",
    "GREY_D",
    "GREY_E",
    "INK",
    "LEFT_ZONE",
    "LOWER_STAGE",
    "MAIN_STAGE",
    "NEGATIVE_C",
    "ORANGE_C",
    "PALETTE",
    "PARALLAX_HUD_SHIFT",
    "PARALLAX_REGISTERED_SHIFT",
    "PARALLAX_REGISTERED_ZOOM",
    "PARALLAX_SPATIAL_SHIFT",
    "PARALLAX_SPATIAL_ZOOM",
    "PINK_C",
    "POSITIVE_C",
    "PRIMARY_C",
    "PURPLE_C",
    "RED_C",
    "RIGHT_ZONE",
    "SAFE_FRAME",
    "SCRIM_BG",
    "SECONDARY_C",
    "SFX_CUE_NAMES",
    "SFX_REFRACTORY_S",
    "SFX_SWELL_LEAD_S",
    "SURFACE_BG",
    "SURFACE_CODE",
    "SURFACE_ELEVATED",
    "TEAL_C",
    "TERTIARY_C",
    "TEXT_MUTED",
    "TEXT_ON_ACCENT",
    "TEXT_PRIMARY",
    "TOP_HEADER",
    "WARNING_C",
    "WARNING_FILL_C",
    "WHITE",
    "YELLOW_C",
    "_C",
    "AnchorOverlayCard",
    "AudioTimeline",
    "CalloutBanner",
    "Ease",
    "EditorialFrame",
    "Formula",
    "FormulaCompileError",
    "GlassCard",
    "HeaderBar",
    "LayoutLegibilityError",
    "LectureScene",
    "MetricStatCard",
    "MonoText",
    "ObsidianThemeRemovedError",
    "ParallaxDiorama",
    "ProseText",
    "SafeAxes",
    "SafeBarChart",
    "SafeBraceLabel",
    "SafeBullets",
    "SafeDecimal",
    "SafeGraph",
    "SafeIcon",
    "SafeInteger",
    "SafeLabeledDot",
    "SafeMatrix",
    "SafeNumberLine",
    "SafeSampleSpace",
    "SafeTitle",
    "SafeTypstProse",
    "SafeVariable",
    "SafeZone",
    "StageGlow",
    "StageManager",
    "active_theme",
    "apply_theme",
    "card_group",
    "composite_multiply_rgba",
    "enter",
    "exit_mob",
    "extract_chalk_key_rgba",
    "fit_in_zone",
    "list_icons",
    "load_symbol_palette",
    "morph_formula",
    "register_bundled_fonts",
    "resolve_ambient_backdrop_filename",
    "resolve_assets_root",
    "resolve_backgrounds_dir",
    "resolve_fonts_dir",
    "resolve_icons_path",
    "stage_clear_except",
    "stagger_enter",
    "swap_cards",
    "theme_tokens",
    "translate_formula_to_typst",
]
