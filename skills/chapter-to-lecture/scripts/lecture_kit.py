"""TeX-free ManimCE v0.22.1 helper runtime for ``chapter-to-lecture`` scenes.

Provides:
  1. Canonical 3Blue1Brown ``_C`` / ``PALETTE`` constants, ``DARK_INK`` guard,
     bundled static ``.ttf`` font registration, ``ProseText``, ``MonoText``,
     and ``SafeTypstProse``.
  2. ``SafeZone`` geometry constants, ``fit_in_zone()`` legibility floor check,
     and ``StageManager``.
  3. TeX-free wrappers covering all 10 hidden TeX classes in ManimCE v0.22.1:
     ``Formula`` (``tex2typst`` + ``MathTypst``), ``morph_formula``,
     ``SafeDecimal``/``SafeInteger``, ``SafeNumberLine``, ``SafeAxes``,
     ``SafeVariable``, ``SafeMatrix``, ``SafeBraceLabel``, ``SafeBarChart``,
     ``SafeSampleSpace``, ``SafeTitle``, ``SafeBullets``, ``SafeLabeledDot``,
     and ``SafeGraph``.
  4. ``AnchorOverlayCard(ImageMobject)`` with exact 4-corner affine projection,
     ``BICUBIC``-only resampling guard, ``card_group``, and ``swap_cards``.
  5. ``AudioTimeline`` and ``LectureScene(MovingCameraScene)`` with frame-quantized
     sync (``actual_beat_offsets.json``) and programmatic bounding-box QA
     (``geometry_report.json``).
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

import manimpango
import numpy as np
from manim import (
    BLACK,
    DOWN,
    LEFT,
    RIGHT,
    UP,
    UR,
    Animation,
    AnimationGroup,
    Arrow,
    Axes,
    BarChart,
    Brace,
    Circle,
    CurvedArrow,
    DecimalNumber,
    Dot,
    FadeIn,
    FadeOut,
    FadeTransform,
    Graph,
    Group,
    ImageMobject,
    Line,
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
    Text,
    TransformMatchingShapes,
    TransformMatchingTex,
    Typst,
    UpdateFromAlphaFunc,
    ValueTracker,
    VGroup,
    VMobject,
    config,
    linear,
)
from manim.constants import RESAMPLING_ALGORITHMS
from PIL import Image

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
# 1.1 Theme, Canonical _C Palette & Bundled Typography
# ---------------------------------------------------------------------------

CANVAS_BG: str = "#000000"
CARD_BG: str = "#0D1117"
CARD_BG_ELEVATED: str = "#161B22"
CARD_BORDER: str = "#30363D"
DARK_INK: str = "#010101"

BLUE_C: str = "#58C4DD"
YELLOW_C: str = "#FFFF00"
TEAL_C: str = "#5CD0B3"
GREEN_C: str = "#83C167"
RED_C: str = "#FC6255"
ORANGE_C: str = "#FF862F"
GOLD_C: str = "#F0AC5F"
PURPLE_C: str = "#9A72AC"
PINK_C: str = "#D147BD"
WHITE: str = "#FFFFFF"
GREY_A: str = "#DDDDDD"
GREY_B: str = "#BBBBBB"
GREY_C: str = "#888888"
GREY_D: str = "#444444"
GREY_E: str = "#222222"

PALETTE: dict[str, str] = {
    "BLACK": CANVAS_BG,
    "CANVAS_BG": CANVAS_BG,
    "CARD_BG": CARD_BG,
    "CARD_BG_ELEVATED": CARD_BG_ELEVATED,
    "CARD_BORDER": CARD_BORDER,
    "DARK_INK": DARK_INK,
    "BLUE": BLUE_C,
    "BLUE_A": "#C7E9F1",
    "BLUE_B": "#9CDCEB",
    "BLUE_C": BLUE_C,
    "BLUE_D": "#29ABCA",
    "BLUE_E": "#236B8E",
    "YELLOW": YELLOW_C,
    "YELLOW_A": "#FFF1B6",
    "YELLOW_B": "#FFEA94",
    "YELLOW_C": YELLOW_C,
    "YELLOW_D": "#F4D345",
    "YELLOW_E": "#E8C11C",
    "TEAL": TEAL_C,
    "TEAL_A": "#ACEAD7",
    "TEAL_B": "#76DDC0",
    "TEAL_C": TEAL_C,
    "TEAL_D": "#55C1A7",
    "TEAL_E": "#49A88F",
    "GREEN": GREEN_C,
    "GREEN_A": "#C9E2AE",
    "GREEN_B": "#A6CF8C",
    "GREEN_C": GREEN_C,
    "GREEN_D": "#77B05D",
    "GREEN_E": "#699C52",
    "RED": RED_C,
    "RED_A": "#F7A1A3",
    "RED_B": "#FF8080",
    "RED_C": RED_C,
    "RED_D": "#E65A4C",
    "RED_E": "#CF5044",
    "ORANGE": ORANGE_C,
    "GOLD": GOLD_C,
    "GOLD_A": "#F7C797",
    "GOLD_B": "#F9B775",
    "GOLD_C": GOLD_C,
    "GOLD_D": "#E1A158",
    "GOLD_E": "#C78D46",
    "PURPLE": PURPLE_C,
    "PURPLE_A": "#CAA3E8",
    "PURPLE_B": "#B189C6",
    "PURPLE_C": PURPLE_C,
    "PURPLE_D": "#715582",
    "PURPLE_E": "#644172",
    "PINK": PINK_C,
    "WHITE": WHITE,
    "GREY_A": GREY_A,
    "GREY_B": GREY_B,
    "GREY_C": GREY_C,
    "GREY_D": GREY_D,
    "GREY_E": GREY_E,
}


class _C:
    """Ergonomic 3b1b color namespace matching ``rules/AGENTS.md``."""

    BLACK = CANVAS_BG
    CANVAS_BG = CANVAS_BG
    CARD_BG = CARD_BG
    CARD_BG_ELEVATED = CARD_BG_ELEVATED
    CARD_BORDER = CARD_BORDER
    DARK_INK = DARK_INK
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


_FONTS_REGISTERED: bool = False
_PURE_BLACK_TYPST_RE = re.compile(
    r"""fill\s*:\s*black\b|rgb\(\s*["']#000(?:000)?["']\s*\)""",
    re.IGNORECASE,
)


def resolve_fonts_dir() -> Path:
    """Resolve bundled ``assets/fonts`` via ``CTL_PLUGIN_ROOT`` -> ``PLUGIN_ROOT`` -> repo."""
    for env_var in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        root = os.environ.get(env_var)
        if root:
            candidate = Path(root) / "assets" / "fonts"
            if candidate.is_dir():
                return candidate
    return Path(__file__).resolve().parents[3] / "assets" / "fonts"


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
    return DARK_INK if str(color).strip().lower() in ("#000000", "#000", "black") else str(color)


def _guard_typst_dark_ink(source: str) -> str:
    """Rewrite literal ``#000000`` / ``black`` ink in Typst markup to ``#010101``."""

    def _repl(match: re.Match[str]) -> str:
        tok = match.group(0)
        if tok.lower().startswith("fill"):
            return f'fill: rgb("{DARK_INK}")'
        return f'rgb("{DARK_INK}")'

    return _PURE_BLACK_TYPST_RE.sub(_repl, source)


class _CMUText(Text):
    """Internal ``Text`` subclass pinned to bundled ``CMU Serif`` for ``DecimalNumber``."""

    def __init__(self, text: str, font: str = "CMU Serif", **kwargs: Any) -> None:
        register_bundled_fonts()
        kwargs.setdefault("disable_ligatures", False)
        super().__init__(str(text), font=font, **kwargs)


def ProseText(
    text: str,
    font_size: float = 34,
    color: str = WHITE,
    font: str = "CMU Serif",
    backstroke: bool = False,
    backstroke_width: float = 4.0,
    **kwargs: Any,
) -> Text:
    """Construct Manim ``Text`` with bundled ``CMU Serif`` (or ``Inter``) and optional halo."""
    register_bundled_fonts()
    kwargs.setdefault("disable_ligatures", False)
    mob = Text(str(text), font_size=font_size, color=color, font=font, **kwargs)
    if backstroke:
        mob.set_background_stroke(BLACK, width=backstroke_width)
    return mob


def MonoText(
    text: str,
    font_size: float = 26,
    color: str = WHITE,
    **kwargs: Any,
) -> Text:
    """Construct Manim ``Text`` with bundled ``JetBrains Mono NL`` (no-ligatures)."""
    register_bundled_fonts()
    kwargs.setdefault("disable_ligatures", False)
    avail = manimpango.list_fonts()
    font_name = "JetBrains Mono NL" if "JetBrains Mono NL" in avail else "monospace"
    return Text(str(text), font_size=font_size, color=color, font=font_name, **kwargs)


def SafeTypstProse(
    markup: str,
    width_pt: float = 360.0,
    font_size_pt: float = 14.0,
    color: str = WHITE,
    font: str = "CMU Serif",
    **kwargs: Any,
) -> Typst:
    """Render short wrapped Typst callouts/pills with bundled fonts and ``DARK_INK`` auto-guard."""
    register_bundled_fonts()
    safe_color = _sanitize_typst_color(color)
    safe_markup = _guard_typst_dark_ink(markup)
    fonts_dir = resolve_fonts_dir()
    typst_code = (
        f"#set page(width: {width_pt}pt, height: auto, margin: 0pt, fill: none)\n"
        f'#set text(font: "{font}", size: {font_size_pt}pt, fill: rgb("{safe_color}"))\n'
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
    """Named stage-object registry for clean beat clearing, dimming, and top-header badges."""

    def __init__(self, scene: MovingCameraScene) -> None:
        self.scene = scene
        self._registry: dict[str, Mobject] = {}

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
    ) -> AnimationGroup | None:
        keep_ids = self._resolve_ids(keep)
        cam_frame = getattr(getattr(self.scene, "camera", None), "frame", None)
        if cam_frame is not None:
            keep_ids.add(id(cam_frame))
        to_fade: list[Mobject] = []
        for mob in list(self.scene.mobjects):
            if id(mob) in keep_ids or isinstance(mob, ValueTracker):
                continue
            to_fade.append(mob)
        for name, mob in list(self._registry.items()):
            if id(mob) not in keep_ids:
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

    def badge(
        self,
        text: str,
        color: str = YELLOW_C,
        corner: np.ndarray = UR,
    ) -> VGroup:
        """Render a compact dark pill badge pinned inside ``TOP_HEADER``."""
        lbl = ProseText(text, font_size=22, color=color, font="Inter")
        pill = RoundedRectangle(
            width=lbl.width + 0.36,
            height=max(0.42, lbl.height + 0.18),
            corner_radius=0.12,
            fill_color=CARD_BG_ELEVATED,
            fill_opacity=0.92,
            stroke_color=color,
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
    color: str = WHITE,
    **kwargs: Any,
) -> MathTypst | MathTex:
    """TeX-free math expression via ``tex2typst`` + ``MathTypst`` (opt-in ``engine='latex'``)."""
    register_bundled_fonts()
    chosen = (engine or os.environ.get("CTL_MATH_ENGINE", "typst")).strip().lower()
    if chosen == "latex":
        mob: MathTypst | MathTex = MathTex(
            _strip_group_delimiters_for_latex(expr),
            font_size=font_size,
            color=color,
            **kwargs,
        )
        mob._formula_engine = "latex"
        mob._raw_expr = expr
        if backstroke:
            mob.set_background_stroke(BLACK, width=4.0)
        return mob

    typst_expr = translate_formula_to_typst(expr)
    safe_color = _sanitize_typst_color(color)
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
        mob.set_background_stroke(BLACK, width=4.0)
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
        color: str = WHITE,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        kwargs.pop("mob_class", None)
        kwargs.pop("unit", None)
        self.decimal = DecimalNumber(
            number,
            num_decimal_places=num_decimal_places,
            mob_class=_CMUText,
            font_size=font_size,
            color=color,
            **kwargs,
        )
        self.add(self.decimal)
        self.unit_mob: Text | None = None
        if unit:
            self.unit_mob = ProseText(unit, font_size=font_size * 0.85, color=color)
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
    color: str = WHITE,
    **kwargs: Any,
) -> SafeDecimal:
    """TeX-free ``Integer`` wrapper delegating to ``SafeDecimal(..., num_decimal_places=0)``."""
    kwargs.pop("num_decimal_places", None)
    return SafeDecimal(
        number=round(float(number)),
        num_decimal_places=0,
        unit=unit,
        font_size=font_size,
        color=color,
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
        color: str = GREY_B,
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
            color=color,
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
            lbl = ProseText(label, font_size=20, color=color, font="Inter")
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
        axis_cfg.setdefault("color", GREY_B)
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
        label: float | str | Mobject, *, is_math: bool = False, color: str = WHITE
    ) -> Mobject:
        if isinstance(label, Mobject):
            return label
        text = str(label)
        if is_math or _needs_tex2typst(text):
            return Formula(text, font_size=30, color=color)
        return ProseText(text, font_size=26, color=color)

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
            self._make_label(label, color=str(label_color or WHITE)) if label is not None else None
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
        color: str = YELLOW_C,
        label_color: str = WHITE,
        font_size: float = 36,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        self.tracker = ValueTracker(float(var))
        if isinstance(label, Mobject):
            self.label: Mobject = label
        elif is_math:
            self.label = Formula(label, font_size=font_size, color=label_color)
        else:
            self.label = ProseText(label, font_size=font_size * 0.85, color=label_color)
        self.equals = ProseText("=", font_size=font_size * 0.85, color=label_color)
        self.value = SafeDecimal(
            var,
            num_decimal_places=num_decimal_places,
            font_size=font_size,
            color=color,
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
        bracket_color: str = GREY_A,
        is_math: bool = False,
        font_size: float = 32,
        color: str = WHITE,
    ) -> None:
        super().__init__()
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
                    cell = Formula(str(val), font_size=font_size, color=color)
                else:
                    cell = ProseText(str(val), font_size=font_size, color=color)
                cell.move_to(np.array([c_idx * h_buff, -r_idx * v_buff, 0.0]))
                row_mobs.append(cell)
                grid.add(cell)
            self._rows.append(row_mobs)
        grid.center()
        self.grid = grid

        half_h = max(grid.height / 2.0 + 0.18, 0.45) if n_rows else 0.45
        half_w = max(grid.width / 2.0 + 0.25, 0.45) if n_cols else 0.45
        tip = 0.16
        left_bracket = VMobject(color=bracket_color, stroke_width=3.0).set_points_as_corners(
            [
                np.array([-half_w + tip, half_h, 0.0]),
                np.array([-half_w, half_h, 0.0]),
                np.array([-half_w, -half_h, 0.0]),
                np.array([-half_w + tip, -half_h, 0.0]),
            ]
        )
        right_bracket = VMobject(color=bracket_color, stroke_width=3.0).set_points_as_corners(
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
        color: str = YELLOW_C,
        buff: float = 0.12,
        stroke_width: float = 3.0,
    ) -> RoundedRectangle:
        cell = self.get_entry(row, col)
        rect = RoundedRectangle(
            width=cell.width + 2.0 * buff,
            height=cell.height + 2.0 * buff,
            corner_radius=0.06,
            stroke_color=color,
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
        color: str = WHITE,
        buff: float = 0.12,
        font_size: float = 30,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        self.brace = Brace(mobj, direction=direction, color=color, **kwargs)
        if isinstance(label, Mobject):
            self.label: Mobject = label
        elif is_math:
            self.label = Formula(label, font_size=font_size, color=color)
        else:
            self.label = ProseText(label, font_size=font_size, color=color)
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
            bar_colors or [BLUE_C, TEAL_C, GREEN_C, YELLOW_C, ORANGE_C, RED_C]
        )
        x_cfg = dict(kwargs.pop("x_axis_config", None) or {})
        x_cfg.setdefault("label_constructor", _CMUText)
        y_cfg = dict(kwargs.pop("y_axis_config", None) or {})
        y_cfg.setdefault("label_constructor", _CMUText)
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
            color=color,
            font_size=font_size,
            buff=buff,
            label_constructor=label_constructor or _CMUText,
        )


class SafeSampleSpace(SampleSpace):
    """TeX-free ``SampleSpace`` subclass overriding all ``Tex``/``MathTex`` label builders."""

    def __init__(self, height: float = 4.0, width: float = 4.0, **kwargs: Any) -> None:
        super().__init__(height=height, width=width, **kwargs)

    def add_title(self, title: str = "Sample space", buff: float = 0.25) -> Self:
        title_mob = ProseText(title, font_size=28, color=WHITE)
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
            brace = Brace(part, direction, buff=buff)
            if isinstance(label, Mobject):
                label_mob = label
            elif is_math or _needs_tex2typst(str(label)):
                label_mob = Formula(str(label), font_size=28, color=WHITE)
            else:
                label_mob = ProseText(str(label), font_size=24, color=WHITE)
            label_mob.scale(self.default_label_scale_val)
            label_mob.next_to(brace, direction, buff)
            braces.add(brace)
            label_mobs.add(label_mob)
        parts.braces = braces
        parts.labels = label_mobs
        return VGroup(braces, label_mobs)


def SafeTitle(
    text: str,
    color: str = WHITE,
    font_size: float = 36,
    underline_color: str = GREY_D,
    **kwargs: Any,
) -> VGroup:
    """TeX-free title + thin underline placed inside ``TOP_HEADER``."""
    heading = ProseText(text, font_size=font_size, color=color, **kwargs)
    line = Line(
        np.array([-TOP_HEADER.width / 2.0 + 0.3, 0.0, 0.0]),
        np.array([TOP_HEADER.width / 2.0 - 0.3, 0.0, 0.0]),
        color=underline_color,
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
    color: str = WHITE,
    bullet: str = "•",
    buff: float = 0.28,
    **kwargs: Any,
) -> VGroup:
    """TeX-free aligned bullet list (keep <= 4 concise items)."""
    rows = VGroup(
        *(
            ProseText(f"{bullet}  {item}", font_size=font_size, color=color, **kwargs)
            for item in items
        )
    )
    rows.arrange(DOWN, aligned_edge=LEFT, buff=buff)
    return rows


def SafeLabeledDot(
    label: str,
    radius: float = 0.32,
    color: str = BLUE_C,
    label_color: str = DARK_INK,
    font_size: float = 24,
    **kwargs: Any,
) -> VGroup:
    """TeX-free labeled dot with crisp readable sizing (no giant norm-radius bloat)."""
    dot = Circle(
        radius=radius,
        fill_color=color,
        fill_opacity=1.0,
        stroke_color=WHITE,
        stroke_width=1.5,
        **kwargs,
    )
    txt = ProseText(str(label), font_size=font_size, color=label_color, font="Inter")
    if txt.width > radius * 1.65:
        txt.scale_to_fit_width(radius * 1.65)
    txt.move_to(dot.get_center())
    return VGroup(dot, txt)


def SafeGraph(
    vertices: Sequence[Any],
    edges: Sequence[tuple[Any, Any]],
    layout: str | dict[Any, Any] = "spring",
    vertex_color: str = BLUE_C,
    edge_color: str = GREY_B,
    label_color: str = DARK_INK,
    **kwargs: Any,
) -> Graph:
    """TeX-free ``Graph`` for compact <=5-node diagrams using ``ProseText`` labels."""
    labels = kwargs.pop(
        "labels",
        {v: ProseText(str(v), font_size=22, color=label_color, font="Inter") for v in vertices},
    )
    vertex_config = dict(kwargs.pop("vertex_config", None) or {})
    vertex_config.setdefault("fill_color", vertex_color)
    vertex_config.setdefault("radius", 0.32)
    edge_config = dict(kwargs.pop("edge_config", None) or {})
    edge_config.setdefault("stroke_color", edge_color)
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


class AnchorOverlayCard(ImageMobject):
    """Build-time 3x RGBA PNG card with exact 4-corner affine anchor & route projection."""

    def __init__(
        self,
        image_path: str | Path,
        anchors_path: str | Path | None = None,
        zone: SafeZone | None = None,
        buff: float = 0.15,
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

        if zone is not None:
            fit_in_zone(self, zone, buff=buff)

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
        color: str = YELLOW_C,
        stroke_width: float = 3.0,
        corner_radius: float = 0.06,
        fill_opacity: float = 0.0,
        **kwargs: Any,
    ) -> RoundedRectangle:
        """Return a crisp border aligned exactly to normalized anchor ``name``."""
        box = self._get_anchor_box(name)
        _, _, len_u, len_v, angle = self._card_basis()
        center = self.point_at(box["x"] + box["w"] / 2.0, box["y"] + box["h"] / 2.0)
        rect = RoundedRectangle(
            width=max(box["w"] * len_u + 2.0 * buff, 0.05),
            height=max(box["h"] * len_v + 2.0 * buff, 0.05),
            corner_radius=corner_radius,
            stroke_color=color,
            stroke_width=stroke_width,
            fill_color=color,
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
        color: str = YELLOW_C,
        dim_opacity: float = 0.65,
        buff: float = 0.04,
        border_width: float = 3.0,
        z_index: float = 5.0,
    ) -> VGroup:
        """Return a 4-quadrant ``#000000`` dim mask bounded to the card + crisp highlight border."""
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
                fill_color=CANVAS_BG,
                fill_opacity=dim_opacity,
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
            corner_radius=0.06,
            stroke_color=color,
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
        color: str = BLUE_C,
        curved: bool = True,
        angle: float = -0.35,
        buff: float = 0.12,
        **kwargs: Any,
    ) -> VMobject:
        """Draw a ``CurvedArrow``/``Arrow`` from anchor edge directly to a Manim mobject."""
        box = self._get_anchor_box(anchor_name)
        u = box["x"] + box["w"] * (0.5 + 0.5 * float(side[0]))
        v = box["y"] + box["h"] * (0.5 - 0.5 * float(side[1]))
        start = self.point_at(u, v)
        end = target_mobj.get_edge_center(target_side)
        if curved:
            arrow: VMobject = CurvedArrow(start, end, angle=angle, color=color, **kwargs)
        else:
            arrow = Arrow(start, end, buff=buff, color=color, **kwargs)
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
        color: str = YELLOW_C,
        stroke_width: float = 4.0,
    ) -> VMobject:
        """Project D2 ``routes[edge_id]`` normalized polyline into world-space ``VMobject``."""
        if edge_id not in self.routes:
            avail = ", ".join(sorted(self.routes)) or "<none>"
            raise KeyError(
                f"Unknown route {edge_id!r} on card {self._ctl_name!r} (available: {avail})"
            )
        pts = [self.point_at(pt[0], pt[1]) for pt in self.routes[edge_id]]
        mob = VMobject(color=color, stroke_width=stroke_width)
        if len(pts) >= 2:
            mob.set_points_as_corners(pts)
        mob._ctl_ignore_overlap = True
        mob._ctl_parent_card = self
        return mob

    def trace_route(
        self,
        edge_id: str,
        *,
        color: str = YELLOW_C,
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
        route = VMobject(color=color, stroke_width=stroke_width)
        route.set_points_as_corners(pts)
        route.set_z_index(base_z)
        route._ctl_ignore_overlap = True
        route._ctl_parent_card = self

        dot = Dot(point=pts[0].copy(), radius=dot_radius, color=dot_color or color)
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
# 1.5 AudioTimeline & LectureScene(MovingCameraScene) + Geometry QA
# ---------------------------------------------------------------------------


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
        for beat in self.manifest.get("beats", []):
            bid = beat["beat_id"]
            self._beats[bid] = beat
            for cid, ts in beat.get("cues", {}).items():
                self._cues[cid] = float(ts)

        self._active_beat_id: str | None = None
        self._beat_records: dict[str, dict[str, Any]] = {}
        self._beat_order: list[str] = []
        self._virtual_time: float = 0.0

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


class LectureScene(MovingCameraScene):
    """Base scene combining ``AudioTimeline``, ``StageManager``, card loading & bbox QA."""

    def setup(self) -> None:
        super().setup()
        self.camera.background_color = CANVAS_BG
        register_bundled_fonts()

        env_scene_dir = os.environ.get("CTL_SCENE_DIR")
        self.scene_dir = (Path(env_scene_dir) if env_scene_dir else Path.cwd()).resolve()
        self.stage = StageManager(self)
        self._geometry_violations: list[dict[str, Any]] = []
        self._geometry_warnings: list[dict[str, Any]] = []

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

    def load_card(
        self,
        asset_id: str,
        zone: SafeZone | None = MAIN_STAGE,
        register_as: str | None = None,
        buff: float = 0.15,
        **kwargs: Any,
    ) -> AnchorOverlayCard:
        """Load a pre-compiled 3x RGBA PNG + ``anchors.json`` from ``<scene_dir>/assets/``."""
        scene_dir = self.scene_dir.resolve()
        workspace_root = scene_dir.parents[1] if len(scene_dir.parents) >= 2 else None
        assets_dir = scene_dir / "assets"
        index_path = assets_dir / "asset_index.json"
        png_path = assets_dir / f"{asset_id}.png"
        anchors_path = assets_dir / f"{asset_id}.anchors.json"
        if index_path.is_file():
            idx = json.loads(index_path.read_text(encoding="utf-8"))
            entry = (
                (idx.get("assets") or {}).get(asset_id)
                if isinstance(idx.get("assets"), dict)
                else None
            )
            if isinstance(entry, dict):
                if entry.get("png_path"):
                    cand_png = Path(entry["png_path"])
                    if not cand_png.is_absolute():
                        ws_png = workspace_root / cand_png if workspace_root is not None else None
                        cand_png = (
                            ws_png
                            if ws_png is not None and ws_png.is_file()
                            else assets_dir / cand_png.name
                        )
                    if cand_png.is_file():
                        png_path = cand_png
                if entry.get("anchors_path"):
                    cand_anc = Path(entry["anchors_path"])
                    if not cand_anc.is_absolute():
                        ws_anc = workspace_root / cand_anc if workspace_root is not None else None
                        cand_anc = (
                            ws_anc
                            if ws_anc is not None and ws_anc.is_file()
                            else assets_dir / cand_anc.name
                        )
                    if cand_anc.is_file():
                        anchors_path = cand_anc
        card = AnchorOverlayCard(
            png_path,
            anchors_path=anchors_path if anchors_path.is_file() else None,
            zone=zone,
            buff=buff,
            **kwargs,
        )
        self.stage.register(register_as or asset_id, card)
        return card

    def verify_frame(self, label: str = "check") -> list[dict[str, Any]]:
        """Run programmatic safe-frame, caption-band, overlap, and image-budget QA checks."""
        cam_frame = getattr(self.camera, "frame", None)
        is_zoomed = (
            cam_frame is not None and float(cam_frame.width) < float(config.frame_width) - 0.1
        )
        half_w = float(config.frame_width) / 2.0
        half_h = float(config.frame_height) / 2.0
        now_s = round(self.timeline.now(), 4)
        found: list[dict[str, Any]] = []

        visible: list[tuple[str, Mobject, tuple[float, float, float, float]]] = []
        image_ids: set[int] = set()

        for idx, mob in enumerate(self.mobjects):
            if mob is cam_frame or isinstance(mob, ValueTracker):
                continue
            has_card = isinstance(mob, AnchorOverlayCard)
            for sub in mob.get_family():
                if isinstance(sub, ImageMobject):
                    image_ids.add(id(sub))
                if isinstance(sub, AnchorOverlayCard):
                    has_card = True
            wbbox = _mobject_world_bbox(mob)
            if wbbox is None:
                continue
            vbbox = _project_bbox_to_viewport(wbbox, cam_frame)
            vx0, vy0, vx1, vy1 = vbbox
            if is_zoomed and (vx1 < -half_w or vx0 > half_w or vy1 < -half_h or vy0 > half_h):
                continue
            name = getattr(mob, "_ctl_name", None) or f"{type(mob).__name__}_{idx}"
            visible.append((name, mob, vbbox))

            if getattr(mob, "_ctl_is_dim_mask", False):
                continue
            # When intentionally zoomed into a detail anchor of an AnchorOverlayCard,
            # check the card's world-space safe bounds rather than flagging zoomed canvas bleed.
            check_box = wbbox if (is_zoomed and has_card) else vbbox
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
                        "bbox": [round(v, 3) for v in check_box],
                        "message": (
                            f"`{name}` bottom y={y0:.3f} intrudes into reserved "
                            f"BOTTOM_CAPTION_SAFE (y < {BOTTOM_CAPTION_SAFE.y_max}) at {label}."
                        ),
                    }
                )

        if len(image_ids) > 5:
            found.append(
                {
                    "code": "IMAGE_BUDGET_EXCEEDED",
                    "severity": "ERROR",
                    "label": label,
                    "time_s": now_s,
                    "count": len(image_ids),
                    "message": f"{len(image_ids)} simultaneous ImageMobjects exceed 5-card RAM cap.",
                }
            )

        for i in range(len(visible)):
            name_a, mob_a, box_a = visible[i]
            if getattr(mob_a, "_ctl_ignore_overlap", False) or getattr(
                mob_a, "_ctl_is_dim_mask", False
            ):
                continue
            for j in range(i + 1, len(visible)):
                name_b, mob_b, box_b = visible[j]
                if getattr(mob_b, "_ctl_ignore_overlap", False) or getattr(
                    mob_b, "_ctl_is_dim_mask", False
                ):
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
                            "mobjects": [name_a, name_b],
                            "iou": round(iou, 4),
                            "iomin": round(iomin, 4),
                            "message": (
                                f"Overlap between `{name_a}` and `{name_b}` at {label} "
                                f"(t={now_s}s, IoU={iou:.2f}, IoMin={iomin:.2f})."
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
    "BLUE_C",
    "BOTTOM_CAPTION_SAFE",
    "CANVAS_BG",
    "CARD_BG",
    "CARD_BG_ELEVATED",
    "CARD_BORDER",
    "DARK_INK",
    "EQUATION_DOCK",
    "GOLD_C",
    "GREEN_C",
    "GREY_A",
    "GREY_B",
    "GREY_C",
    "GREY_D",
    "GREY_E",
    "LEFT_ZONE",
    "LOWER_STAGE",
    "MAIN_STAGE",
    "ORANGE_C",
    "PALETTE",
    "PINK_C",
    "PURPLE_C",
    "RED_C",
    "RIGHT_ZONE",
    "SAFE_FRAME",
    "TEAL_C",
    "TOP_HEADER",
    "WHITE",
    "YELLOW_C",
    "_C",
    "AnchorOverlayCard",
    "AudioTimeline",
    "Formula",
    "FormulaCompileError",
    "LayoutLegibilityError",
    "LectureScene",
    "MonoText",
    "ProseText",
    "SafeAxes",
    "SafeBarChart",
    "SafeBraceLabel",
    "SafeBullets",
    "SafeDecimal",
    "SafeGraph",
    "SafeInteger",
    "SafeLabeledDot",
    "SafeMatrix",
    "SafeNumberLine",
    "SafeSampleSpace",
    "SafeTitle",
    "SafeTypstProse",
    "SafeVariable",
    "SafeZone",
    "StageManager",
    "card_group",
    "fit_in_zone",
    "load_symbol_palette",
    "morph_formula",
    "register_bundled_fonts",
    "resolve_fonts_dir",
    "stage_clear_except",
    "swap_cards",
    "translate_formula_to_typst",
]
