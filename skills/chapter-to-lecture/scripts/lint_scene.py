"""100% stdlib AST linter for ManimCE v0.22.1 scenes (`CTL001`–`CTL022`) & WebScene hook dispatch.

Dual-mode tool with zero third-party dependencies (runs via ``uv run --no-project``):
  1. Antigravity ``PostToolUse`` hook mode (``--hook``):
     Reads camelCase protojson from stdin, triggers on
     ``(^|/)04_scenes/[^/]+/scene\\.py$`` (``CTL001``–``CTL022``) AND
     ``(^|/)04_scenes/[^/]+/scene\\.html$`` (delegated to sibling ``lint_web_scene.py``
     ``WCTL001``–``WCTL008``) resolved against stdin ``cwd``,
     emits ``{}`` when ``error_count == 0`` (warnings never overwrite tool results),
     and emits single-key ``{"overwriteResult": "..."}`` when ``error_count >= 1``
     (always failing open with exit code ``0``).
  2. Standalone CLI mode:
     ``python lint_scene.py <scene.py> [--audio-manifest <manifest.json>]
     [--math-engine typst|latex] [--theme warm_chalkboard|engineering_vellum|editorial_broadsheet]
     [--json]``
     Exit codes: ``0`` (no errors), ``1`` (>=1 error), ``2`` (SyntaxError / unreadable).
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import io
import json
import os
import re
import sys
import tokenize
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

try:
    import ctl_tokens
except ImportError:  # pragma: no cover - fallback when imported without scripts/ on sys.path
    _scripts_dir = str(Path(__file__).resolve().parent)
    if _scripts_dir not in sys.path:
        sys.path.insert(0, _scripts_dir)
    import ctl_tokens

# ---------------------------------------------------------------------------
# Rule Tables & Constants
# ---------------------------------------------------------------------------

SCENE_PATH_RE = re.compile(r"(^|/)04_scenes/([^/]+)/scene\.py$")
WEB_SCENE_PATH_RE = re.compile(r"(^|/)04_scenes/([^/]+)/scene\.html$")

BANNED_IMPORTS_CTL001 = frozenset(
    {
        "manimlib",
        "manim_voiceover",
        "manim_ml",
        "manim_physics",
        "manim_dsa",
    }
)

BANNED_NAMES_CTL001 = frozenset(
    {
        "ShowCreation",
        "TexMobject",
        "TextMobject",
        "TexText",
        "OldTex",
        "GraphScene",
        "FadeInFrom",
        "FadeInFromDown",
        "FadeInFromLarge",
        "FadeInFromPoint",
        "FadeInFromEdge",
        "FadeOutAndShift",
        "TransformMatchingParts",
        "TransformMatchingStrings",
        "TeacherStudentsScene",
        "PiCreature",
        "Mortimer",
        "Randolph",
        "FRAME_WIDTH",
        "FRAME_HEIGHT",
    }
)

# 10 hidden TeX categories (CTL002)
TEX_DIRECT_CLASSES = frozenset({"MathTex", "Tex", "SingleStringMathTex", "SingleStringTex"})
TEX_DECIMAL_CLASSES = frozenset({"DecimalNumber", "Integer"})
TEX_NUMBERLINE_CLASSES = frozenset({"NumberLine"})
TEX_AXES_CLASSES = frozenset({"Axes", "ThreeDAxes", "NumberPlane", "ComplexPlane", "PolarPlane"})
TEX_VARIABLE_CLASSES = frozenset({"Variable"})
TEX_MATRIX_CLASSES = frozenset({"Matrix", "DecimalMatrix", "IntegerMatrix", "MobjectMatrix"})
TEX_BRACE_CLASSES = frozenset({"BraceLabel", "BraceText"})
BRACE_BASE_CLASSES = frozenset({"Brace", "BraceBetweenPoints", "ArcBrace"})
TEX_PROB_TABLE_CLASSES = frozenset({"BarChart", "SampleSpace", "DecimalTable", "IntegerTable"})
TEX_MISC_CLASSES = frozenset(
    {"Title", "BulletedList", "Label", "LabeledDot", "LabeledLine", "LabeledArrow"}
)
TEX_GRAPH_CLASSES = frozenset({"Graph", "DiGraph"})
TEX_MORPH_CLASSES = frozenset({"TransformMatchingTex"})

SAFE_TEXT_CONSTRUCTORS = frozenset({"Text", "ProseText", "MonoText", "_CMUText"})

MATH_STRING_FUNCS = frozenset(
    {"Formula", "MathTypst", "MathTex", "Tex", "SingleStringMathTex", "SingleStringTex"}
)
TYPST_INK_FUNCS = frozenset({"Typst", "SafeTypstProse", "Formula", "MathTypst"})
IMAGE_CONSTRUCTORS = frozenset(
    {
        "ImageMobject",
        "AnchorOverlayCard",
        "ImageMobjectFromCamera",
        "EditorialFrame",
        "ParallaxDiorama",
    }
)
IMAGE_LOADER_METHODS = frozenset(
    {"load_card", "load_editorial_frame", "load_diorama", "mount_video_slot", "overlay_layer"}
)

BANNED_UNSAFE_IMPORTS = frozenset(
    {
        "subprocess",
        "urllib",
        "urllib3",
        "requests",
        "httpx",
        "aiohttp",
        "http",
        "socket",
        "ftplib",
        "shutil",
        "ctypes",
        "pty",
        "webbrowser",
        "pickle",
        "marshal",
    }
)

BANNED_OS_CALLS = frozenset(
    {
        "system",
        "popen",
        "remove",
        "unlink",
        "rmdir",
        "execl",
        "execle",
        "execlp",
        "execlpe",
        "execv",
        "execve",
        "execvp",
        "execvpe",
        "spawnl",
        "spawnle",
        "spawnlp",
        "spawnlpe",
        "spawnv",
        "spawnve",
        "spawnvp",
        "spawnvpe",
    }
)

BANNED_BUILTIN_CALLS = frozenset({"eval", "exec", "__import__"})
BANNED_PATH_MUTATION_METHODS = frozenset({"write_text", "write_bytes", "unlink", "rmdir"})

PURE_BLACK_RE = re.compile(
    r"""(fill\s*:\s*black\b|rgb\(\s*["']#000(?:000)?["']\s*\))""",
    re.IGNORECASE,
)
PURE_BLACK_STRINGS = frozenset({"#000000", "#000", "black"})
PURE_BLACK_NAMES = frozenset({"BLACK"})
CONTROL_CHARS = frozenset({"\t", "\f", "\b", "\a", "\r"})

FRAGILE_PRIMITIVES = frozenset({"MarkupText", "Code", "Table"})
RAW_SCENE_BASES = frozenset({"Scene", "MovingCameraScene", "ZoomedScene"})

CUE_SINGLE_METHODS = frozenset({"wait_until", "remaining_until"})
BEAT_METHODS = frozenset({"begin_beat", "finish_beat"})
ANCHOR_METHODS = frozenset({"anchor_rect", "spotlight", "arrow_to", "camera_zoom_to"})
ROUTE_METHODS = frozenset({"route_mobject", "trace_route"})

GREEK_UNICODE_RE = re.compile(r"[\u0370-\u03ff\u1f00-\u1fff]")

CTL016_LEAK_RE = re.compile(
    r"(?:"
    r"\bfurther\s+reading\b"
    r"|\b(?:(?:companion|reference|handout|printable)\s+)?(?:study|cheat)\s+sheets?\b"
    r"|\bbook\s+(?:signpost|pointer|co-?pilot|handoff|companion|homework)\b"
    r"|\btextbook\s+(?:co-?pilot|handoff|companion|homework)\b"
    r"|\bcompanion\s+reading\b"
    r"|\bchapter\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b"
    r"|(?<!\.)\bch\.\s*\d+\b"
    r"|\b(?:figure|fig\.?|table|section|sec\.?|listing|box)\s+\d+\s*[-–.]\s*\d+\b"
    r"|\btrace\s*(?:#\s*|number\s+)\d+\b"
    r"|(?<!\.)\bpp?\.\s*\d+(?:\s*[-–]\s*\d+)?\b"
    r"|\bpages?\s+\d+(?:\s*[-–]\s*\d+)?\b"
    r")",
    re.IGNORECASE,
)

FILLED_RECT_CLASSES = frozenset(
    {
        "RoundedRectangle",
        "Rectangle",
        "Square",
        "SurroundingRectangle",
        "BackgroundRectangle",
    }
)

FILLED_CONTAINER_CLASSES = frozenset(
    {
        "GlassCard",
        "MetricStatCard",
        "CalloutBanner",
        "EditorialFrame",
    }
)

TRANSFORM_CHAIN_METHODS = frozenset(
    {
        "move_to",
        "next_to",
        "shift",
        "scale",
        "scale_to_fit_width",
        "scale_to_fit_height",
        "to_edge",
        "to_corner",
        "align_to",
        "set_z_index",
        "rotate",
        "stretch",
        "set_stroke",
        "set_color",
        "set_opacity",
        "copy",
        "center",
        "set_fill",
    }
)

CMU_DEFAULT_TEXT_FUNCS = frozenset(
    {
        "SafeTitle",
        "ProseText",
        "SafeBullets",
        "_CMUText",
        "HeaderBar",
        "swap_header",
        "CalloutBanner",
    }
)
CMU_EXPLICIT_TEXT_FUNCS = frozenset(
    {
        "Text",
        "SafeTypstProse",
        "GlassCard",
        "MetricStatCard",
        "EditorialFrame",
        "load_editorial_frame",
    }
)

ON_SCREEN_TEXT_FUNCS = frozenset(
    {
        "SafeTitle",
        "ProseText",
        "MonoText",
        "SafeTypstProse",
        "SafeBullets",
        "SafeLabeledDot",
        "Text",
        "MarkupText",
        "Title",
        "Paragraph",
        "BulletedList",
        "_CMUText",
        "SafeBraceLabel",
        "SafeVariable",
        "SafeMatrix",
        "GlassCard",
        "MetricStatCard",
        "CalloutBanner",
        "HeaderBar",
        "EditorialFrame",
    }
)

ON_SCREEN_TEXT_METHODS = frozenset(
    {
        "badge",
        "header",
        "add_title",
        "add_band",
        "get_x_axis_label",
        "get_y_axis_label",
        "get_graph_label",
        "get_T_label",
        "swap_header",
        "mount_video_slot",
        "load_editorial_frame",
        "load_diorama",
        "add_hud_callout",
    }
)

CTL017_BOXED_CARD_CLASSES = frozenset({"GlassCard", "MetricStatCard", "CalloutBanner"})
CTL017_MORPH_OR_UPDATER_FUNCS = frozenset(
    {
        "ReplacementTransform",
        "Transform",
        "TransformMatchingShapes",
        "TransformMatchingTex",
        "FadeTransform",
        "morph_formula",
        "always_redraw",
        "add_updater",
        "handoff",
    }
)
CTL017_SIDE_ZONES = frozenset({"LEFT_ZONE", "RIGHT_ZONE"})
CTL017_ACT_STINGER_RE = re.compile(r"^act\d*_?stinger", re.IGNORECASE)

CTL018_MATH_CALLS = frozenset({"Formula", "MathTypst", "morph_formula", "SafeAxes"})
CTL018_PLATE_MOTION_METHODS = frozenset(
    {"dolly_to", "pan_to", "reveal_layer", "overlay_layer", "start_micro_drift"}
)
CTL018_SCENE_CAMERA_MOVE_METHODS = frozenset(
    {"camera_push", "dolly_to", "pan_to", "camera_zoom_to"}
)

CTL019_ZOOM_METHODS = frozenset({"camera_push", "dolly_to", "camera_zoom_to"})

CTL020_TEXT_FUNCS = frozenset(
    {
        "ProseText",
        "Text",
        "SafeTitle",
        "HeaderBar",
        "GlassCard",
        "MetricStatCard",
        "CalloutBanner",
        "SafeBullets",
        "SafeBraceLabel",
        "EditorialFrame",
    }
)
CTL020_TEXT_METHODS = frozenset(
    {
        "add_hud_callout",
        "swap_header",
        "load_editorial_frame",
        "load_diorama",
        "mount_video_slot",
    }
)
CTL020_ASCII_OP_RE = re.compile(r"<->|<=|>=|!=|->|<-|=>")

CTL021_BANNED_NETWORK_TOPS = frozenset(
    {"requests", "httpx", "aiohttp", "openai", "anthropic", "subprocess"}
)
CTL021_LIVE_API_PREFIXES = (
    "google.genai.",
    "genai.",
    "urllib.request.",
    "requests.",
    "httpx.",
    "aiohttp.",
    "openai.",
    "anthropic.",
)
CTL021_LIVE_API_EXACT = frozenset({"google.genai.Client", "genai.Client", "urlopen"})
CTL021_SUBPROCESS_FUNCS = frozenset(
    {"run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput"}
)
CTL021_WRITE_METHODS = frozenset({"write_text", "write_bytes"})
CTL021_READ_METHODS = frozenset({"read_text", "read_bytes"})
CTL021_UNSEEDED_RANDOM_FUNCS = frozenset(
    {
        "random",
        "randint",
        "randrange",
        "uniform",
        "choice",
        "choices",
        "sample",
        "shuffle",
        "gauss",
        "normalvariate",
        "betavariate",
        "expovariate",
        "gammavariate",
        "lognormvariate",
        "triangular",
        "vonmisesvariate",
        "paretovariate",
        "weibullvariate",
        "randbytes",
    }
)
CTL021_UNSEEDED_NP_RANDOM_FUNCS = frozenset(
    {
        "rand",
        "randn",
        "randint",
        "random",
        "random_sample",
        "ranf",
        "sample",
        "choice",
        "bytes",
        "uniform",
        "normal",
        "standard_normal",
        "exponential",
        "poisson",
        "binomial",
        "beta",
        "gamma",
        "shuffle",
        "permutation",
    }
)
CTL021_EXP_JSON_RE = re.compile(r"(?:^|[/\\])experiments[/\\][^/\\]+\.json$", re.IGNORECASE)
CTL021_DEPTH_PARALLAX_MAX_PX = 6.0
CTL021_SPOKEN_TAG_RE = re.compile(r"<[^>]+>")
CTL021_WORD_RE = re.compile(r"[A-Za-z0-9]+")
CTL021_STAGE2B_HINT = (
    "Compute data in Stage 2b (`run_experiments.py`) and read frozen JSON via "
    "`self.load_experiment(exp_id)`."
)

# CTL022: Theme Polarity & Legacy Dark-Void Excision Guard (centralized denylist via ctl_tokens)
CTL022_BANNED_HEXES: frozenset[str] = (
    ctl_tokens.BANNED_OBSIDIAN_HEXES | ctl_tokens.BANNED_OBSIDIAN_ACCENT_HEXES
)
CTL022_REMOVED_PRESETS: frozenset[str] = ctl_tokens.REMOVED_LEGACY_PRESETS
_CTL022_REMOVED_SYMBOL_PARTS: tuple[tuple[str, ...], ...] = (
    ("OBSIDIAN", "DIM", "BG"),
    ("OBSIDIAN", "ISOMETRIC", "DEFAULT", "PALETTE"),
)
CTL022_REMOVED_SYMBOLS: frozenset[str] = frozenset(
    "_".join(parts) for parts in _CTL022_REMOVED_SYMBOL_PARTS
)
CTL022_LIGHT_TEXT_CTORS: frozenset[str] = frozenset(
    {
        "ProseText",
        "MonoText",
        "SafeTypstProse",
        "Formula",
        "SafeTitle",
        "SafeBullets",
        "SafeDecimal",
        "SafeInteger",
        "Text",
    }
)
CTL022_PURE_WHITE_STRINGS: frozenset[str] = frozenset({"#ffffff", "#fff", "white"})
CTL022_HEX_RE = re.compile(r"#[0-9a-fA-F]{6}\b")

_SKIP_HELPER_NAMES = frozenset({"construct", "setup", "tear_down", "__init__"})
_TAINT_PASSTHROUGH_FUNCS = frozenset(
    {"str", "enumerate", "zip", "reversed", "sorted", "list", "tuple"}
)
_TAINT_PASSTHROUGH_METHODS = frozenset(
    {"strip", "lstrip", "rstrip", "upper", "lower", "title", "replace", "format", "join", "split"}
)

HOOK_PATH_KEYS = ("TargetFile", "Path", "file_path", "path")


# ---------------------------------------------------------------------------
# Diagnostic Data Structures
# ---------------------------------------------------------------------------


@dataclass
class LintDiagnostic:
    rule_id: str
    severity: str  # "ERROR" | "WARNING"
    line: int
    col: int
    message: str
    hint: str

    def format_line(self) -> str:
        return f"- L{self.line} [{self.rule_id}] {self.message} -> {self.hint}"


@dataclass
class LintReport:
    path: str
    math_engine: str
    diagnostics: list[LintDiagnostic] = field(default_factory=list)
    syntax_error: str | None = None

    @property
    def error_count(self) -> int:
        return sum(1 for d in self.diagnostics if d.severity == "ERROR") + (
            1 if self.syntax_error else 0
        )

    @property
    def warning_count(self) -> int:
        return sum(1 for d in self.diagnostics if d.severity == "WARNING")

    @property
    def passed(self) -> bool:
        return self.error_count == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "math_engine": self.math_engine,
            "passed": self.passed,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "syntax_error": self.syntax_error,
            "diagnostics": [asdict(d) for d in self.diagnostics],
        }


# ---------------------------------------------------------------------------
# AST & Token Inspection Helpers
# ---------------------------------------------------------------------------


def _dotted_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _dotted_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return None


def _short_call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _get_kwarg(call: ast.Call, name: str) -> ast.AST | None:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _is_safe_text_ctor(node: ast.AST | None) -> bool:
    if node is None:
        return False
    name = _short_call_name(node)
    return name in SAFE_TEXT_CONSTRUCTORS


def _dict_has_safe_label_ctor(node: ast.AST | None) -> bool:
    if not isinstance(node, ast.Dict):
        return False
    for k, v in zip(node.keys, node.values, strict=False):
        if isinstance(k, ast.Constant) and k.value == "label_constructor":
            return _is_safe_text_ctor(v)
    return False


def _dict_has_key(node: ast.AST | None, key: str) -> bool:
    if not isinstance(node, ast.Dict):
        return False
    return any(isinstance(k, ast.Constant) and k.value == key for k in node.keys)


def _is_pure_black_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.strip().lower() in PURE_BLACK_STRINGS
    if isinstance(node, ast.Name):
        return node.id in PURE_BLACK_NAMES
    if isinstance(node, ast.Attribute):
        return node.attr in PURE_BLACK_NAMES
    if isinstance(node, ast.Subscript):
        sl = node.slice
        if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
            return sl.value.upper() == "BLACK"
    return False


def _is_pure_white_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.strip().lower() in CTL022_PURE_WHITE_STRINGS
    if isinstance(node, ast.Name):
        return node.id == "WHITE"
    if isinstance(node, ast.Attribute):
        return node.attr == "WHITE"
    if isinstance(node, ast.Subscript):
        sl = node.slice
        if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
            return sl.value.upper() == "WHITE"
    return False


def _extract_hex_literal_expr(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        raw = node.value.strip()
        if CTL022_HEX_RE.fullmatch(raw):
            return raw.upper()
    return None


def _resolve_scene_theme_polarity(
    scene_path: Path | None,
    *,
    theme_id: str | None = None,
) -> tuple[str, str, str | None]:
    """Resolve active V6 ``(theme_id, polarity, error_or_none)`` using pure-stdlib ``ctl_tokens``."""
    workspace: Path | None = None
    if scene_path is not None:
        try:
            full = scene_path.resolve()
            if len(full.parents) >= 3 and full.parents[1].name == "04_scenes":
                workspace = full.parents[2]
            else:
                workspace = full.parent
        except OSError:
            workspace = None

    explicit = theme_id.strip() if isinstance(theme_id, str) and theme_id.strip() else None
    try:
        theme = ctl_tokens.resolve_theme_dict(workspace, explicit_theme=explicit)
        return (
            str(theme.get("theme_id", ctl_tokens.DEFAULT_THEME_ID)),
            str(theme.get("polarity", "dark_matte")),
            None,
        )
    except ctl_tokens.ObsidianThemeRemovedError as exc:
        return (ctl_tokens.DEFAULT_THEME_ID, "dark_matte", str(exc))
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        err = str(exc) if explicit is not None else None
        return (ctl_tokens.DEFAULT_THEME_ID, "dark_matte", err)


def _is_lanczos_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str) and node.value.strip().lower() in ("lanczos", "antialias"):
            return True
        if isinstance(node.value, int) and not isinstance(node.value, bool) and node.value == 1:
            return True
    if isinstance(node, ast.Name):
        return node.id.upper() in ("LANCZOS", "ANTIALIAS")
    if isinstance(node, ast.Attribute):
        return node.attr.upper() in ("LANCZOS", "ANTIALIAS")
    if isinstance(node, ast.Subscript):
        sl = node.slice
        if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
            return sl.value.strip().lower() in ("lanczos", "antialias")
    return False


_FSTRING_START_TOK = getattr(tokenize, "FSTRING_START", -1)
_FSTRING_MIDDLE_TOK = getattr(tokenize, "FSTRING_MIDDLE", -1)
_FSTRING_END_TOK = getattr(tokenize, "FSTRING_END", -1)


def _extract_tokens(
    source: str,
) -> tuple[list[tokenize.TokenInfo], list[tokenize.TokenInfo]]:
    string_tokens: list[tokenize.TokenInfo] = []
    fstring_tokens: list[tokenize.TokenInfo] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.STRING:
                string_tokens.append(tok)
                fstring_tokens.append(tok)
            elif tok.type in (_FSTRING_START_TOK, _FSTRING_MIDDLE_TOK, _FSTRING_END_TOK) or (
                tok.type == tokenize.OP and tok.string in ("{", "}")
            ):
                fstring_tokens.append(tok)
    except tokenize.TokenError:
        pass
    return string_tokens, fstring_tokens


def _extract_string_tokens(source: str) -> list[tokenize.TokenInfo]:
    string_tokens, _ = _extract_tokens(source)
    return string_tokens


def _tokens_for_node(
    node: ast.AST,
    string_tokens: list[tokenize.TokenInfo],
) -> list[tokenize.TokenInfo]:
    start = (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
    end = (getattr(node, "end_lineno", start[0]), getattr(node, "end_col_offset", start[1]))
    matched: list[tokenize.TokenInfo] = []
    for tok in string_tokens:
        if tok.start >= start and tok.end <= end:
            matched.append(tok)
    return matched


def _token_is_raw(token_text: str) -> bool:
    idx = 0
    while idx < len(token_text) and token_text[idx] not in ("'", '"'):
        idx += 1
    prefix = token_text[:idx].lower()
    return "r" in prefix


def _check_non_raw_latex_node(
    node: ast.AST,
    string_tokens: list[tokenize.TokenInfo],
) -> tuple[bool, str]:
    """Return ``(is_violation, detail)`` for CTL003."""
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
        return False, ""
    val = node.value
    toks = _tokens_for_node(node, string_tokens)
    for tok in toks:
        is_raw = _token_is_raw(tok.string)
        if not is_raw:
            if any(ch in val for ch in CONTROL_CHARS):
                return True, "contains decoded control character from unescaped backslash"
            if "\\" in tok.string:
                return True, "contains backslash in non-raw string literal"
            if "\n" in val and "\\n" in tok.string:
                return True, "contains unescaped \\n sequence in non-raw math string"
    if not toks and any(ch in val for ch in CONTROL_CHARS):
        return True, "contains decoded control character in math string"
    return False, ""


def _check_non_raw_latex_fstring_node(
    node: ast.JoinedStr,
    fstring_tokens: list[tokenize.TokenInfo],
) -> tuple[bool, str]:
    """Return ``(is_violation, detail)`` for CTL003 on ``ast.JoinedStr`` f-strings."""
    const_parts = [
        part.value
        for part in node.values
        if isinstance(part, ast.Constant) and isinstance(part.value, str)
    ]
    has_ctrl = any(ch in s for s in const_parts for ch in CONTROL_CHARS)
    has_newline = any("\n" in s for s in const_parts)

    toks = _tokens_for_node(node, fstring_tokens)
    fstr_stack: list[tuple[bool, int]] = []
    for tok in toks:
        if tok.type == _FSTRING_START_TOK:
            fstr_stack.append((_token_is_raw(tok.string), 0))
        elif tok.type == _FSTRING_END_TOK:
            if fstr_stack:
                fstr_stack.pop()
        elif tok.type == tokenize.OP and tok.string == "{":
            if fstr_stack:
                is_raw, depth = fstr_stack[-1]
                fstr_stack[-1] = (is_raw, depth + 1)
        elif tok.type == tokenize.OP and tok.string == "}":
            if fstr_stack:
                is_raw, depth = fstr_stack[-1]
                if depth > 0:
                    fstr_stack[-1] = (is_raw, depth - 1)
        elif tok.type == _FSTRING_MIDDLE_TOK:
            if len(fstr_stack) == 1 and fstr_stack[0][1] == 0 and not fstr_stack[0][0]:
                if has_ctrl and (
                    "\\" in tok.string or any(ch in tok.string for ch in CONTROL_CHARS)
                ):
                    return True, "contains decoded control character from unescaped backslash"
                if has_newline and "\\n" in tok.string:
                    return True, "contains unescaped \\n sequence in non-raw math f-string"
                if "\\" in tok.string:
                    return True, "contains backslash in non-raw math f-string"
        elif tok.type == tokenize.STRING and not fstr_stack and not _token_is_raw(tok.string):
            if has_ctrl and ("\\" in tok.string or any(ch in tok.string for ch in CONTROL_CHARS)):
                return True, "contains decoded control character from unescaped backslash"
            if has_newline and "\\n" in tok.string:
                return True, "contains unescaped \\n sequence in non-raw math f-string"
            if "\\" in tok.string:
                return True, "contains backslash in non-raw math f-string"

    if has_ctrl:
        return True, "contains decoded control character"
    return False, ""


def _static_binding_key(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    ):
        return f"self.{node.attr}"
    return None


def _int_const(node: ast.AST | None) -> int | None:
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int)
        and not isinstance(node.value, bool)
    ):
        return int(node.value)
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, (ast.USub, ast.UAdd))
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, int)
        and not isinstance(node.operand.value, bool)
    ):
        val = int(node.operand.value)
        return -val if isinstance(node.op, ast.USub) else val
    return None


def _numeric_const(
    node: ast.AST | None,
    num_vars: dict[str, float] | None = None,
) -> float | None:
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float))
        and not isinstance(node.value, bool)
    ):
        return float(node.value)
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, (ast.USub, ast.UAdd))
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, (int, float))
        and not isinstance(node.operand.value, bool)
    ):
        val = float(node.operand.value)
        return -val if isinstance(node.op, ast.USub) else val
    if num_vars is not None and node is not None:
        key = _static_binding_key(node)
        if key is not None and key in num_vars:
            return num_vars[key]
    return None


def _unwrap_transform_chain(
    node: ast.AST,
    num_vars: dict[str, float] | None = None,
) -> tuple[ast.AST, float | None]:
    """Peel Manim positioning/styling chains, returning ``(base_node, set_fill_opacity)``."""
    cur = node
    set_fill_opacity: float | None = None
    while (
        isinstance(cur, ast.Call)
        and isinstance(cur.func, ast.Attribute)
        and cur.func.attr in TRANSFORM_CHAIN_METHODS
    ):
        if cur.func.attr == "set_fill" and set_fill_opacity is None:
            op_node = _get_kwarg(cur, "opacity")
            if op_node is None and len(cur.args) >= 2:
                op_node = cur.args[1]
            num = _numeric_const(op_node, num_vars)
            if num is not None:
                set_fill_opacity = num
        cur = cur.func.value
    return cur, set_fill_opacity


def _is_cmu_font_value(node: ast.AST | None) -> bool | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        low = node.value.strip().lower()
        return "cmu" in low or "computer modern" in low
    return None


def _iter_string_literals(
    node: ast.AST | None,
    str_vars: dict[str, list[str]] | None = None,
) -> list[str]:
    """Extract constant string fragments (including `+`, f-strings, lists/tuples, 1-step vars)."""
    if node is None:
        return []
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return [
            part.value
            for part in node.values
            if isinstance(part, ast.Constant) and isinstance(part.value, str)
        ]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _iter_string_literals(node.left, str_vars)
        right = _iter_string_literals(node.right, str_vars)
        if len(left) == 1 and len(right) == 1:
            return [left[0] + right[0]]
        return left + right
    if isinstance(node, (ast.List, ast.Tuple)):
        out: list[str] = []
        for elt in node.elts:
            out.extend(_iter_string_literals(elt, str_vars))
        return out
    if isinstance(node, ast.IfExp):
        return _iter_string_literals(node.body, str_vars) + _iter_string_literals(
            node.orelse, str_vars
        )
    if str_vars is not None:
        key = _static_binding_key(node)
        if key is not None and key in str_vars:
            return list(str_vars[key])
    return []


def _extract_fn_param_map(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    is_method: bool,
) -> tuple[dict[str, int | None], set[str], str | None, dict[str, ast.AST]]:
    """Map parameter names to call-site positional indices, allowed kwargs, vararg, and defaults."""
    posonly = list(fn.args.posonlyargs)
    regular = list(fn.args.args)
    pos_all = posonly + regular
    skip_first = is_method and bool(pos_all) and pos_all[0].arg in ("self", "cls")
    if skip_first:
        pos_all = pos_all[1:]

    posonly_names = {a.arg for a in posonly}
    param_to_pos: dict[str, int | None] = {}
    param_kw_allowed: set[str] = set()
    for idx, arg in enumerate(pos_all):
        param_to_pos[arg.arg] = idx
        if arg.arg not in posonly_names:
            param_kw_allowed.add(arg.arg)
    for arg in fn.args.kwonlyargs:
        param_to_pos[arg.arg] = None
        param_kw_allowed.add(arg.arg)

    vararg_name = fn.args.vararg.arg if fn.args.vararg is not None else None

    param_defaults: dict[str, ast.AST] = {}
    all_pos_with_self = list(fn.args.posonlyargs) + list(fn.args.args)
    if fn.args.defaults:
        offset = len(all_pos_with_self) - len(fn.args.defaults)
        for arg, dflt in zip(all_pos_with_self[offset:], fn.args.defaults, strict=False):
            param_defaults[arg.arg] = dflt
    for arg, dflt in zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=False):
        if dflt is not None:
            param_defaults[arg.arg] = dflt

    return param_to_pos, param_kw_allowed, vararg_name, param_defaults


def _expr_taint_params(
    node: ast.AST | None,
    tainted_from: dict[str, set[str]],
) -> set[str]:
    """Return parameter names flowing into ``node`` via direct reference or string/iter ops."""
    if node is None:
        return set()
    if isinstance(node, ast.Name):
        return set(tainted_from.get(node.id, ()))
    if isinstance(node, ast.Subscript):
        return _expr_taint_params(node.value, tainted_from)
    if isinstance(node, ast.Starred):
        return _expr_taint_params(node.value, tainted_from)
    if isinstance(node, ast.JoinedStr):
        out: set[str] = set()
        for val in node.values:
            if isinstance(val, ast.FormattedValue):
                out.update(_expr_taint_params(val.value, tainted_from))
        return out
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _expr_taint_params(node.left, tainted_from) | _expr_taint_params(
            node.right, tainted_from
        )
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        out = set()
        for val in node.values:
            out.update(_expr_taint_params(val, tainted_from))
        return out
    if isinstance(node, ast.IfExp):
        return _expr_taint_params(node.body, tainted_from) | _expr_taint_params(
            node.orelse, tainted_from
        )
    if isinstance(node, (ast.List, ast.Tuple)):
        out = set()
        for elt in node.elts:
            out.update(_expr_taint_params(elt, tainted_from))
        return out
    if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
        comp_taint = dict(tainted_from)
        for gen in node.generators:
            iter_params = _expr_taint_params(gen.iter, comp_taint)
            _bind_taint_target(gen.target, iter_params, comp_taint)
        return _expr_taint_params(node.elt, comp_taint)
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id in _TAINT_PASSTHROUGH_FUNCS:
            out = set()
            for arg in node.args:
                out.update(_expr_taint_params(arg, tainted_from))
            return out
        if isinstance(node.func, ast.Attribute) and node.func.attr in _TAINT_PASSTHROUGH_METHODS:
            out = _expr_taint_params(node.func.value, tainted_from)
            for arg in node.args:
                out.update(_expr_taint_params(arg, tainted_from))
            return out
    return set()


def _bind_taint_target(
    target: ast.AST,
    params: set[str],
    tainted_from: dict[str, set[str]],
) -> None:
    if isinstance(target, ast.Name):
        if params:
            tainted_from[target.id] = set(params)
        else:
            tainted_from.pop(target.id, None)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            _bind_taint_target(elt, params, tainted_from)


def _extract_text_args_for_builtin(call: ast.Call, short: str | None) -> list[ast.AST]:
    """Return text-bearing argument AST nodes for built-in on-screen text calls."""
    out: list[ast.AST] = []
    if short in ("SafeBullets", "BulletedList", "Paragraph"):
        out.extend(call.args)
        for kw in call.keywords:
            if kw.arg in ("text", "items"):
                out.append(kw.value)
        return out
    if short in ("SafeBraceLabel", "SafeVariable"):
        if len(call.args) >= 2:
            out.append(call.args[1])
        if (kw := _get_kwarg(call, "label")) is not None:
            out.append(kw)
        return out
    if short == "SafeMatrix":
        if call.args:
            out.append(call.args[0])
        if (kw := _get_kwarg(call, "entries")) is not None:
            out.append(kw)
        return out
    if short == "EditorialFrame":
        for kw_name in ("eyebrow", "caption", "title", "subtitle"):
            if (kw := _get_kwarg(call, kw_name)) is not None:
                out.append(kw)
        return out
    if short in ("GlassCard", "MetricStatCard"):
        if call.args:
            out.append(call.args[0])
        if len(call.args) >= 2:
            out.append(call.args[1])
        for kw_name in (
            "title",
            "body",
            "value",
            "label",
            "eyebrow",
            "delta",
            "text",
            "subtitle",
        ):
            if (kw := _get_kwarg(call, kw_name)) is not None:
                out.append(kw)
        return out
    if short in ON_SCREEN_TEXT_FUNCS:
        if call.args:
            out.append(call.args[0])
        for kw_name in (
            "title",
            "body",
            "text",
            "markup",
            "eyebrow",
            "subtitle",
            "act_label",
            "badge_text",
            "caption",
            "label",
            "value",
            "delta",
        ):
            if (kw := _get_kwarg(call, kw_name)) is not None:
                out.append(kw)
        return out

    if isinstance(call.func, ast.Attribute) and call.func.attr in ON_SCREEN_TEXT_METHODS:
        attr = call.func.attr
        if attr == "add_band":
            if len(call.args) >= 4:
                out.append(call.args[3])
            if (kw := _get_kwarg(call, "label")) is not None:
                out.append(kw)
        elif attr == "get_graph_label":
            if len(call.args) >= 2:
                out.append(call.args[1])
            if (kw := _get_kwarg(call, "label")) is not None:
                out.append(kw)
        elif attr == "get_T_label":
            if len(call.args) >= 3:
                out.append(call.args[2])
            if (kw := _get_kwarg(call, "label")) is not None:
                out.append(kw)
        elif attr == "add_hud_callout":
            if len(call.args) >= 2:
                out.append(call.args[1])
            if (kw := _get_kwarg(call, "label")) is not None:
                out.append(kw)
        elif attr in ("load_editorial_frame", "load_diorama", "mount_video_slot"):
            for kw_name in (
                "eyebrow",
                "caption",
                "fallback_title",
                "fallback_subtitle",
                "title",
                "subtitle",
            ):
                if (kw := _get_kwarg(call, kw_name)) is not None:
                    out.append(kw)
        else:
            if call.args:
                out.append(call.args[0])
            for kw_name in (
                "text",
                "title",
                "label",
                "act_label",
                "badge_text",
                "subtitle",
                "eyebrow",
                "caption",
            ):
                if (kw := _get_kwarg(call, kw_name)) is not None:
                    out.append(kw)
    return out


def _extract_cmu_text_args_for_builtin(call: ast.Call, short: str | None) -> list[ast.AST]:
    """Return text-bearing argument AST nodes for CMU-Serif text constructors."""
    out: list[ast.AST] = []
    if short == "SafeBullets":
        out.extend(call.args)
        return out
    if short in ("EditorialFrame", "load_editorial_frame"):
        for kw_name in (
            "eyebrow",
            "caption",
            "fallback_title",
            "fallback_subtitle",
            "title",
            "subtitle",
        ):
            if (kw := _get_kwarg(call, kw_name)) is not None:
                out.append(kw)
        return out
    if short in ("GlassCard", "MetricStatCard"):
        if call.args:
            out.append(call.args[0])
        if len(call.args) >= 2:
            out.append(call.args[1])
        for kw_name in (
            "title",
            "body",
            "value",
            "label",
            "eyebrow",
            "delta",
            "text",
            "markup",
            "subtitle",
        ):
            if (kw := _get_kwarg(call, kw_name)) is not None:
                out.append(kw)
        return out
    if short in CMU_DEFAULT_TEXT_FUNCS or short in CMU_EXPLICIT_TEXT_FUNCS:
        if call.args:
            out.append(call.args[0])
        for kw_name in (
            "title",
            "body",
            "text",
            "markup",
            "eyebrow",
            "subtitle",
            "act_label",
            "label",
        ):
            if (kw := _get_kwarg(call, kw_name)) is not None:
                out.append(kw)
    return out


def _extract_call_args_by_spec(
    call: ast.Call,
    spec: tuple[frozenset[int], frozenset[str], int | None],
) -> list[ast.AST]:
    """Return call-site argument AST nodes matching ``(pos_indices, kw_names, vararg_start)``."""
    pos_indices, kw_names, vararg_start = spec
    out: list[ast.AST] = []
    for idx, arg in enumerate(call.args):
        if idx in pos_indices or (vararg_start is not None and idx >= vararg_start):
            out.append(arg)
    for kw in call.keywords:
        if kw.arg in kw_names:
            out.append(kw.value)
    return out


def _collect_func_defs(
    tree: ast.AST,
) -> list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, bool]]:
    """Collect module-level helpers and class methods with ``is_method`` flag."""
    found: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, bool]] = []
    body = getattr(tree, "body", [])
    for stmt in body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if stmt.name not in _SKIP_HELPER_NAMES:
                found.append((stmt, False))
        elif isinstance(stmt, ast.ClassDef):
            for cstmt in stmt.body:
                if (
                    isinstance(cstmt, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and cstmt.name not in _SKIP_HELPER_NAMES
                ):
                    is_static = any(
                        _short_call_name(dec) == "staticmethod" for dec in cstmt.decorator_list
                    )
                    found.append((cstmt, not is_static))
    return found


def _iter_shallow_stmts(stmts: list[ast.stmt]) -> list[ast.stmt]:
    """Yield statements inside a function body without descending into nested defs/classes."""
    out: list[ast.stmt] = []
    for stmt in stmts:
        out.append(stmt)
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for attr in ("body", "orelse", "finalbody"):
            sub = getattr(stmt, attr, None)
            if isinstance(sub, list):
                out.extend(_iter_shallow_stmts(sub))
        if isinstance(stmt, ast.Try):
            for handler in stmt.handlers:
                out.extend(_iter_shallow_stmts(handler.body))
    return out


def _iter_shallow_calls_with_taint(
    node: ast.AST,
    tainted_from: dict[str, set[str]],
) -> list[tuple[ast.Call, dict[str, set[str]]]]:
    """Yield ``(call, taint_map)`` inside ``node``, binding comprehension generator targets."""
    out: list[tuple[ast.Call, dict[str, set[str]]]] = []

    def _rec(cur: ast.AST, cur_taint: dict[str, set[str]]) -> None:
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if isinstance(cur, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            comp_taint = dict(cur_taint)
            for gen in cur.generators:
                _rec(gen.iter, comp_taint)
                iter_params = _expr_taint_params(gen.iter, comp_taint)
                _bind_taint_target(gen.target, iter_params, comp_taint)
                for if_node in gen.ifs:
                    _rec(if_node, comp_taint)
            if isinstance(cur, ast.DictComp):
                _rec(cur.key, comp_taint)
                _rec(cur.value, comp_taint)
            else:
                _rec(cur.elt, comp_taint)
            return
        if isinstance(cur, ast.Call):
            out.append((cur, cur_taint))
        for child in ast.iter_child_nodes(cur):
            if isinstance(child, ast.stmt):
                continue
            _rec(child, cur_taint)

    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.stmt):
            continue
        _rec(child, tainted_from)
    return out


def _resolve_scene_context(
    scene_path: Path | None,
    audio_manifest_path: Path | None,
) -> tuple[dict[str, Any] | None, dict[str, dict[str, set[str]]] | None]:
    """Load optional audio manifest (CTL009) and asset index + anchors (CTL012)."""
    manifest_data: dict[str, Any] | None = None
    assets_data: dict[str, dict[str, set[str]]] | None = None

    resolved_manifest = audio_manifest_path
    if resolved_manifest is None and scene_path is not None:
        norm = scene_path.as_posix()
        match = SCENE_PATH_RE.search(norm)
        if match:
            scene_id = match.group(2)
            resolved_scene = scene_path.resolve()
            if len(resolved_scene.parents) > 2:
                candidate = (
                    resolved_scene.parents[2] / "03_audio" / f"{scene_id}_audio_manifest.json"
                )
                if candidate.is_file():
                    resolved_manifest = candidate

    if resolved_manifest is not None and resolved_manifest.is_file():
        try:
            manifest_data = json.loads(resolved_manifest.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            manifest_data = None

    if scene_path is not None:
        assets_dir = scene_path.resolve().parent / "assets"
        index_path = assets_dir / "asset_index.json"
        if index_path.is_file():
            try:
                raw_index = json.loads(index_path.read_text(encoding="utf-8"))
                assets_data = _load_assets_from_index(assets_dir, raw_index)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                assets_data = None

    return manifest_data, assets_data


def _load_assets_from_index(
    assets_dir: Path,
    raw_index: dict[str, Any],
) -> dict[str, dict[str, set[str]]]:
    """Parse ``asset_index.json`` and each referenced ``*.anchors.json``."""
    result: dict[str, dict[str, set[str]]] = {}
    entries = raw_index.get("assets", {})
    items: list[tuple[str, dict[str, Any]]] = []
    if isinstance(entries, dict):
        items = [(k, v) for k, v in entries.items() if isinstance(v, dict)]
    elif isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("asset_id"), str):
                items.append((entry["asset_id"], entry))

    for asset_id, meta in items:
        anchors_keys: set[str] = set()
        routes_keys: set[str] = set()
        candidates: list[Path] = []
        raw_anchors_path = meta.get("anchors_path")
        if isinstance(raw_anchors_path, str):
            p = Path(raw_anchors_path)
            if p.is_absolute():
                candidates.append(p)
            else:
                candidates.append(assets_dir / p.name)
                if len(assets_dir.parents) > 2:
                    candidates.append(assets_dir.parents[2] / p)
        candidates.append(assets_dir / f"{asset_id}.anchors.json")
        for cand in candidates:
            if cand.is_file():
                try:
                    adata = json.loads(cand.read_text(encoding="utf-8"))
                    if isinstance(adata.get("anchors"), dict):
                        anchors_keys = set(adata["anchors"].keys())
                    if isinstance(adata.get("routes"), dict):
                        routes_keys = set(adata["routes"].keys())
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    pass
                break
        result[asset_id] = {"anchors": anchors_keys, "routes": routes_keys}
    return result


def _load_asset_metadata(
    assets_dir: Path,
    raw_index: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Extract V5 producer/template/width_px/layer_count metadata for CTL017 & CTL018."""
    result: dict[str, dict[str, Any]] = {}
    entries = raw_index.get("assets", {})
    items: list[tuple[str, dict[str, Any]]] = []
    if isinstance(entries, dict):
        items = [(k, v) for k, v in entries.items() if isinstance(v, dict)]
    elif isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("asset_id"), str):
                items.append((entry["asset_id"], entry))

    for asset_id, meta in items:
        producer = meta.get("producer") if isinstance(meta.get("producer"), str) else ""
        template = meta.get("template") if isinstance(meta.get("template"), str) else ""
        width_px = meta.get("width_px") if isinstance(meta.get("width_px"), int) else 0
        layer_count = 0
        if isinstance(meta.get("layers"), dict):
            layer_count = max(layer_count, len(meta["layers"]))
        if isinstance(meta.get("layer_paths"), list):
            layer_count = max(layer_count, len(meta["layer_paths"]))
        if isinstance(meta.get("layer_count"), int):
            layer_count = max(layer_count, int(meta["layer_count"]))

        candidates: list[Path] = []
        raw_anchors_path = meta.get("anchors_path")
        if isinstance(raw_anchors_path, str):
            p = Path(raw_anchors_path)
            if p.is_absolute():
                candidates.append(p)
            else:
                candidates.append(assets_dir / p.name)
                if len(assets_dir.parents) > 2:
                    candidates.append(assets_dir.parents[2] / p)
        candidates.append(assets_dir / f"{asset_id}.anchors.json")
        for cand in candidates:
            if cand.is_file():
                try:
                    adata = json.loads(cand.read_text(encoding="utf-8"))
                    if isinstance(adata, dict):
                        if not producer and isinstance(adata.get("producer"), str):
                            producer = adata["producer"]
                        if not template and isinstance(adata.get("template"), str):
                            template = adata["template"]
                        cpx = adata.get("canvas_px")
                        if isinstance(cpx, dict) and isinstance(cpx.get("width"), int):
                            width_px = max(width_px, int(cpx["width"]))
                        if isinstance(adata.get("layers"), dict):
                            layer_count = max(layer_count, len(adata["layers"]))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    pass
                break

        result[asset_id] = {
            "producer": producer,
            "template": template,
            "width_px": width_px,
            "layer_count": layer_count,
        }
    return result


def _resolve_scene_asset_meta(scene_path: Path | None) -> dict[str, dict[str, Any]]:
    if scene_path is None:
        return {}
    assets_dir = scene_path.resolve().parent / "assets"
    index_path = assets_dir / "asset_index.json"
    if not index_path.is_file():
        return {}
    try:
        raw_index = json.loads(index_path.read_text(encoding="utf-8"))
        if isinstance(raw_index, dict):
            return _load_asset_metadata(assets_dir, raw_index)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass
    return {}


# ---------------------------------------------------------------------------
# AST Linter Visitor
# ---------------------------------------------------------------------------


class _SceneLinter(ast.NodeVisitor):
    def __init__(
        self,
        source: str,
        *,
        math_engine: str,
        manifest_data: dict[str, Any] | None,
        assets_data: dict[str, dict[str, set[str]]] | None,
        asset_meta: dict[str, dict[str, Any]] | None = None,
        theme_id: str = ctl_tokens.DEFAULT_THEME_ID,
        theme_polarity: str = "dark_matte",
    ) -> None:
        self.source = source
        self.math_engine = math_engine
        self.theme_id = theme_id
        self.theme_polarity = theme_polarity
        self.string_tokens, self.fstring_tokens = _extract_tokens(source)
        self.diagnostics: list[LintDiagnostic] = []

        # Tracked bindings per lexical scope (non-self.* restored on FunctionDef exit)
        self.image_vars: set[str] = set()
        self.multiply_card_vars: set[str] = set()
        self.vgroup_vars: set[str] = set()
        self.brace_vars: set[str] = set()
        self.card_asset_map: dict[str, str] = {}
        self.filled_vars: dict[str, tuple[Any, ...]] = {}
        self.filled_list_vars: set[str] = set()
        self.rect_vars: set[str] = set()
        self.vgroup_len: dict[str, int] = {}
        self.route_vars: set[str] = set()
        self.route_dot_vars: set[str] = set()
        self.str_vars: dict[str, list[str]] = {}
        self.num_vars: dict[str, float] = {}
        self._in_loop_depth: int = 0
        self._current_fn_param_defaults: dict[str, ast.AST] = {}
        self._assigned_call_target: dict[int, str] = {}

        # Intramodule pre-pass summaries (CTL014, CTL015, CTL016)
        self.func_filled: dict[str, tuple[Any, ...]] = {}
        self.func_text_params: dict[str, tuple[frozenset[int], frozenset[str], int | None]] = {}
        self.func_cmu_text_params: dict[str, tuple[frozenset[int], frozenset[str], int | None]] = {}
        self.func_font_kw: dict[str, str] = {}

        # CTL013 scene-wide route & TracedPath state
        self.has_route_mobject: bool = False
        self.move_along_route_dots: set[str] = set()
        self.traced_path_calls: list[tuple[ast.Call, str | None]] = []

        # CTL017-CTL019 V5 motion & HUD hygiene state
        self.boxed_card_calls: list[ast.Call] = []
        self.swap_header_calls: list[ast.Call] = []
        self.begin_beat_calls: int = 0
        self.morph_or_updater_count: int = 0
        self.fade_out_count: int = 0
        self.editorial_side_zone_vars: dict[str, ast.Call] = {}
        self.ctl017b_reported_calls: set[int] = set()
        self.plate_records: list[tuple[ast.Call, str | None, bool, str | None]] = []
        self.plate_motion_vars: set[str] = set()
        self.chained_plate_motion_calls: set[int] = set()
        self.scene_has_camera_push: bool = False
        self.scene_has_any_plate_motion: bool = False
        self.active_micro_drift: dict[str, ast.AST] = {}
        self.active_camera_updater: ast.AST | None = None
        self.math_active_in_beat: bool = False
        self.unpinned_headers: set[str] = set()
        self.swap_header_unpinned_var: str | None = None

        # CTL021 read-only scene guard & narration-overlap tracking
        self.ctl021_import_aliases: dict[str, str] = {}
        self.current_beat_id: str | None = None

        # Audio manifest context (CTL009, CTL017, CTL018, CTL021)
        self.manifest_beats: set[str] | None = None
        self.manifest_cues: set[str] | None = None
        self.manifest_cue_times: dict[str, float] = {}
        self.manifest_beat_info: dict[str, dict[str, Any]] = {}
        self.manifest_speech_intervals: list[tuple[float, float, str]] = []
        self.total_scene_duration_s: float | None = None
        self.referenced_cues: set[str] = set()
        if isinstance(manifest_data, dict):
            raw_dur = manifest_data.get("total_scene_duration_s")
            if isinstance(raw_dur, (int, float)) and not isinstance(raw_dur, bool) and raw_dur > 0:
                self.total_scene_duration_s = float(raw_dur)
            if isinstance(manifest_data.get("beats"), list):
                self.manifest_beats = set()
                self.manifest_cues = set()
                max_end = 0.0
                for beat in manifest_data["beats"]:
                    if isinstance(beat, dict):
                        bid = beat.get("beat_id")
                        if isinstance(bid, str):
                            self.manifest_beats.add(bid)
                        cues = beat.get("cues")
                        if isinstance(cues, dict):
                            for k, v in cues.items():
                                if isinstance(k, str):
                                    self.manifest_cues.add(k)
                                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                                        self.manifest_cue_times[k] = float(v)
                        end_s = beat.get("timeline_end_s")
                        if (
                            isinstance(end_s, (int, float))
                            and not isinstance(end_s, bool)
                            and end_s > max_end
                        ):
                            max_end = float(end_s)

                        raw_words = beat.get("words") if isinstance(beat.get("words"), list) else []
                        word_spans = [
                            (float(w["start_s"]), float(w["end_s"]))
                            for w in raw_words
                            if isinstance(w, dict)
                            and isinstance(w.get("start_s"), (int, float))
                            and not isinstance(w.get("start_s"), bool)
                            and isinstance(w.get("end_s"), (int, float))
                            and not isinstance(w.get("end_s"), bool)
                            and float(w["end_s"]) > float(w["start_s"])
                            and bool(CTL021_WORD_RE.search(str(w.get("word", w.get("text", "")))))
                        ]
                        spoken_raw = beat.get("spoken_text")
                        has_spoken_text = (
                            bool(CTL021_WORD_RE.search(CTL021_SPOKEN_TAG_RE.sub(" ", spoken_raw)))
                            if isinstance(spoken_raw, str)
                            else None
                        )
                        sp_s = beat.get("speech_start_s")
                        sp_e = beat.get("speech_end_s")
                        has_sp_bounds = (
                            isinstance(sp_s, (int, float))
                            and not isinstance(sp_s, bool)
                            and isinstance(sp_e, (int, float))
                            and not isinstance(sp_e, bool)
                            and float(sp_e) > float(sp_s)
                        )
                        is_silent = has_spoken_text is False and not word_spans
                        beat_lo: float | None = None
                        beat_hi: float | None = None
                        if not is_silent:
                            if has_sp_bounds:
                                beat_lo, beat_hi = float(sp_s), float(sp_e)
                            if word_spans:
                                w_lo = min(s for s, _ in word_spans)
                                w_hi = max(e for _, e in word_spans)
                                beat_lo = w_lo if beat_lo is None else min(beat_lo, w_lo)
                                beat_hi = w_hi if beat_hi is None else max(beat_hi, w_hi)
                            if beat_lo is None and has_spoken_text is True:
                                t_s = beat.get("timeline_start_s")
                                t_e = beat.get("timeline_end_s")
                                h_s = beat.get("visual_hold_s", 0.0)
                                if (
                                    isinstance(t_s, (int, float))
                                    and not isinstance(t_s, bool)
                                    and isinstance(t_e, (int, float))
                                    and not isinstance(t_e, bool)
                                ):
                                    hold_val = (
                                        float(h_s)
                                        if isinstance(h_s, (int, float))
                                        and not isinstance(h_s, bool)
                                        else 0.0
                                    )
                                    calc_end = max(float(t_s), float(t_e) - max(0.0, hold_val))
                                    if calc_end > float(t_s):
                                        beat_lo, beat_hi = float(t_s), calc_end
                        if isinstance(bid, str):
                            has_speech = (not is_silent) and (
                                beat_lo is not None or has_spoken_text is True or bool(word_spans)
                            )
                            self.manifest_beat_info[bid] = {
                                "has_speech": has_speech,
                                "speech_start_s": beat_lo,
                                "speech_end_s": beat_hi,
                            }
                            if beat_lo is not None and beat_hi is not None and beat_hi > beat_lo:
                                self.manifest_speech_intervals.append((beat_lo, beat_hi, bid))
                if self.total_scene_duration_s is None and max_end > 0.0:
                    self.total_scene_duration_s = max_end

        # Asset index & V5 asset metadata context (CTL012, CTL017, CTL018)
        self.assets_data = assets_data
        self.asset_meta = asset_meta or {}

    def _add(
        self,
        rule_id: str,
        severity: str,
        node: ast.AST,
        message: str,
        hint: str,
    ) -> None:
        self.diagnostics.append(
            LintDiagnostic(
                rule_id=rule_id,
                severity=severity,
                line=getattr(node, "lineno", 1),
                col=getattr(node, "col_offset", 0),
                message=message,
                hint=hint,
            )
        )

    def _binding_key(self, node: ast.AST) -> str | None:
        return _static_binding_key(node)

    def _is_image_expr(self, node: ast.AST) -> bool:
        if isinstance(node, ast.Starred):
            return self._is_image_expr(node.value)
        key = self._binding_key(node)
        if key is not None and key in self.image_vars:
            return True
        if isinstance(node, ast.Attribute) and node.attr == "card":
            return self._is_image_expr(node.value)
        if isinstance(node, ast.Call):
            fname = _short_call_name(node.func)
            if fname in IMAGE_CONSTRUCTORS or fname in IMAGE_LOADER_METHODS:
                return True
        return False

    def _is_brace_expr(self, node: ast.AST) -> bool:
        key = self._binding_key(node)
        if key is not None and key in self.brace_vars:
            return True
        if isinstance(node, ast.Call):
            return _short_call_name(node.func) in BRACE_BASE_CLASSES
        return False

    def _resolve_card_asset_id(self, node: ast.AST) -> str | None:
        key = self._binding_key(node)
        if key is not None and key in self.card_asset_map:
            return self.card_asset_map[key]
        if isinstance(node, ast.Attribute) and node.attr == "card":
            return self._resolve_card_asset_id(node.value)
        if isinstance(node, ast.Call) and _short_call_name(node.func) in (
            "load_card",
            "load_editorial_frame",
            "load_diorama",
        ):
            arg0 = node.args[0] if node.args else _get_kwarg(node, "asset_id")
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                return arg0.value
        return None

    def _is_rect_ctor_expr(self, node: ast.AST) -> bool:
        base, _ = _unwrap_transform_chain(node)
        if isinstance(base, ast.Call):
            short = _short_call_name(base.func)
            if short in FILLED_RECT_CLASSES:
                return True
            if isinstance(base.func, ast.Attribute) and base.func.attr == "anchor_rect":
                return True
        return False

    def _classify_filled_expr(
        self,
        node: ast.AST | None,
        *,
        filled_vars: dict[str, tuple[Any, ...]] | None = None,
        filled_list_vars: set[str] | None = None,
        rect_vars: set[str] | None = None,
        num_vars: dict[str, float] | None = None,
    ) -> tuple[Any, ...] | None:
        """Classify whether ``node`` evaluates to a filled shape/container or tuple thereof."""
        if node is None:
            return None
        fvars = self.filled_vars if filled_vars is None else filled_vars
        flists = self.filled_list_vars if filled_list_vars is None else filled_list_vars
        rvars = self.rect_vars if rect_vars is None else rect_vars
        nvars = self.num_vars if num_vars is None else num_vars

        base, set_fill_op = _unwrap_transform_chain(node, nvars)

        key = _static_binding_key(base)
        if key is not None:
            existing = fvars.get(key)
            if set_fill_op is not None:
                if set_fill_op <= 0.0 and existing == ("shape",):
                    return None
                if set_fill_op > 0.0:
                    if existing is not None:
                        return existing
                    if key in rvars:
                        return ("shape",)
            return existing

        if isinstance(base, ast.Attribute) and base.attr == "bg":
            parent_cls = self._classify_filled_expr(
                base.value,
                filled_vars=fvars,
                filled_list_vars=flists,
                rect_vars=rvars,
                num_vars=nvars,
            )
            if parent_cls is not None and parent_cls[0] in ("shape", "vgroup", "spotlight"):
                if set_fill_op is not None and set_fill_op <= 0.0:
                    return None
                return ("shape",)
            return None

        if isinstance(base, ast.Subscript):
            cbase, _ = _unwrap_transform_chain(base.value, nvars)
            ckey = _static_binding_key(cbase)
            if ckey is not None and ckey in flists:
                return ("shape",)
            ccls = self._classify_filled_expr(
                cbase,
                filled_vars=fvars,
                filled_list_vars=flists,
                rect_vars=rvars,
                num_vars=nvars,
            )
            idx_val = _int_const(base.slice)
            if ccls is not None:
                if ccls[0] == "vgroup" and idx_val is not None and idx_val in ccls[1]:
                    return ("shape",)
                if ccls[0] == "spotlight" and idx_val is not None and idx_val != -1:
                    return ("shape",)
            return None

        if isinstance(base, ast.Tuple):
            slots = tuple(
                self._classify_filled_expr(
                    elt,
                    filled_vars=fvars,
                    filled_list_vars=flists,
                    rect_vars=rvars,
                    num_vars=nvars,
                )
                for elt in base.elts
            )
            if any(s is not None for s in slots):
                return ("tuple", slots)
            return None

        if not isinstance(base, ast.Call):
            return None

        short = _short_call_name(base.func)

        if short in FILLED_CONTAINER_CLASSES or short == "load_editorial_frame":
            return ("vgroup", frozenset({0}))

        if short in FILLED_RECT_CLASSES:
            if set_fill_op is not None:
                return ("shape",) if set_fill_op > 0.0 else None
            op_node = _get_kwarg(base, "fill_opacity")
            if op_node is None:
                return ("shape",) if short == "BackgroundRectangle" else None
            num = _numeric_const(op_node, nvars)
            return ("shape",) if num is not None and num > 0.0 else None

        if isinstance(base.func, ast.Attribute) and base.func.attr == "anchor_rect":
            if set_fill_op is not None:
                return ("shape",) if set_fill_op > 0.0 else None
            op_node = _get_kwarg(base, "fill_opacity")
            num = _numeric_const(op_node, nvars)
            return ("shape",) if num is not None and num > 0.0 else None

        if isinstance(base.func, ast.Attribute) and base.func.attr == "spotlight":
            return ("spotlight",)

        if isinstance(base.func, ast.Attribute) and base.func.attr == "badge":
            return ("vgroup", frozenset({0}))

        if short == "VGroup":
            bg_idxs: set[int] = set()
            has_starred_filled = False
            for idx, arg in enumerate(base.args):
                if isinstance(arg, ast.Starred):
                    sbase, _ = _unwrap_transform_chain(arg.value, nvars)
                    skey = _static_binding_key(sbase)
                    if skey is not None and skey in flists:
                        has_starred_filled = True
                    continue
                acls = self._classify_filled_expr(
                    arg,
                    filled_vars=fvars,
                    filled_list_vars=flists,
                    rect_vars=rvars,
                    num_vars=nvars,
                )
                if acls is not None and acls[0] in ("shape", "vgroup", "spotlight"):
                    bg_idxs.add(idx)
            if bg_idxs or has_starred_filled:
                return ("vgroup", frozenset(bg_idxs))
            return None

        if short is not None and short in self.func_filled:
            ret_cls = self.func_filled[short]
            if ret_cls == ("shape",):
                if set_fill_op is not None:
                    return ("shape",) if set_fill_op > 0.0 else None
                op_node = _get_kwarg(base, "fill_opacity")
                if op_node is not None:
                    num = _numeric_const(op_node, nvars)
                    if num is not None and num <= 0.0:
                        return None
            return ret_cls

        return None

    def _is_filled_sequence_expr(
        self,
        node: ast.AST | None,
        *,
        filled_vars: dict[str, tuple[Any, ...]] | None = None,
        filled_list_vars: set[str] | None = None,
        rect_vars: set[str] | None = None,
        num_vars: dict[str, float] | None = None,
    ) -> bool:
        if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
            return all(
                (
                    cls := self._classify_filled_expr(
                        elt,
                        filled_vars=filled_vars,
                        filled_list_vars=filled_list_vars,
                        rect_vars=rect_vars,
                        num_vars=num_vars,
                    )
                )
                is not None
                and cls[0] in ("shape", "vgroup", "spotlight")
                for elt in node.elts
            )
        if isinstance(node, ast.ListComp):
            cls = self._classify_filled_expr(
                node.elt,
                filled_vars=filled_vars,
                filled_list_vars=filled_list_vars,
                rect_vars=rect_vars,
                num_vars=num_vars,
            )
            return cls is not None and cls[0] in ("shape", "vgroup", "spotlight")
        return False

    # ---- 3-Pass Intramodule Pre-Pass (CTL014, CTL015, CTL016) -------------

    def preanalyze(self, tree: ast.AST) -> None:
        """Run 3-pass intramodule AST pre-pass over module helpers & scene methods."""
        func_defs = _collect_func_defs(tree)
        if not func_defs:
            return

        # Pass 1 & 2: Fixpoint filled-container return summaries (supports 1-hop & 2-hop helpers)
        for _ in range(3):
            changed = False
            for fn, is_method in func_defs:
                summary = self._summarize_func_filled(fn, is_method)
                if summary is not None and self.func_filled.get(fn.name) != summary:
                    self.func_filled[fn.name] = summary
                    changed = True
            if not changed:
                break

        # Pass 3: Fixpoint on-screen text & CMU-Serif parameter summaries
        for _ in range(2):
            changed = False
            for fn, is_method in func_defs:
                t_spec, cmu_spec, fwd_font = self._summarize_func_text_params(fn, is_method)
                if t_spec is not None and self.func_text_params.get(fn.name) != t_spec:
                    self.func_text_params[fn.name] = t_spec
                    changed = True
                if cmu_spec is not None and self.func_cmu_text_params.get(fn.name) != cmu_spec:
                    self.func_cmu_text_params[fn.name] = cmu_spec
                    changed = True
                if fwd_font is not None and self.func_font_kw.get(fn.name) != fwd_font:
                    self.func_font_kw[fn.name] = fwd_font
                    changed = True
            if not changed:
                break

    def _summarize_func_filled(
        self,
        fn: ast.FunctionDef | ast.AsyncFunctionDef,
        is_method: bool,
    ) -> tuple[Any, ...] | None:
        _, _, _, param_defaults = _extract_fn_param_map(fn, is_method)
        local_filled: dict[str, tuple[Any, ...]] = {}
        local_filled_lists: set[str] = set()
        local_rect_vars: set[str] = set()
        local_vgroup_vars: set[str] = set()
        local_vgroup_len: dict[str, int] = {}
        local_num_vars: dict[str, float] = {}
        for pname, dflt in param_defaults.items():
            num = _numeric_const(dflt)
            if num is not None:
                local_num_vars[pname] = num

        returns: list[tuple[Any, ...]] = []

        def _walk_block(stmts: list[ast.stmt], in_loop: bool) -> None:
            for stmt in stmts:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                if isinstance(stmt, ast.Assign):
                    for tgt in stmt.targets:
                        self._record_prepass_binding(
                            tgt,
                            stmt.value,
                            local_filled,
                            local_filled_lists,
                            local_rect_vars,
                            local_vgroup_vars,
                            local_vgroup_len,
                            local_num_vars,
                        )
                elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                    self._record_prepass_binding(
                        stmt.target,
                        stmt.value,
                        local_filled,
                        local_filled_lists,
                        local_rect_vars,
                        local_vgroup_vars,
                        local_vgroup_len,
                        local_num_vars,
                    )
                elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                    self._track_prepass_mutation(
                        stmt.value,
                        local_filled,
                        local_filled_lists,
                        local_rect_vars,
                        local_vgroup_vars,
                        local_vgroup_len,
                        local_num_vars,
                        in_loop=in_loop,
                    )
                elif isinstance(stmt, ast.Return) and stmt.value is not None:
                    cls = self._classify_filled_expr(
                        stmt.value,
                        filled_vars=local_filled,
                        filled_list_vars=local_filled_lists,
                        rect_vars=local_rect_vars,
                        num_vars=local_num_vars,
                    )
                    if cls is not None:
                        returns.append(cls)
                elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                    _walk_block(stmt.body, True)
                    _walk_block(stmt.orelse, in_loop)
                elif isinstance(stmt, ast.If):
                    _walk_block(stmt.body, in_loop)
                    _walk_block(stmt.orelse, in_loop)
                elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                    _walk_block(stmt.body, in_loop)
                elif isinstance(stmt, ast.Try):
                    _walk_block(stmt.body, in_loop)
                    for h in stmt.handlers:
                        _walk_block(h.body, in_loop)
                    _walk_block(stmt.orelse, in_loop)
                    _walk_block(stmt.finalbody, in_loop)

        _walk_block(fn.body, False)
        if not returns:
            return None
        return returns[-1]

    def _record_prepass_binding(
        self,
        target: ast.AST,
        value: ast.AST,
        local_filled: dict[str, tuple[Any, ...]],
        local_filled_lists: set[str],
        local_rect_vars: set[str],
        local_vgroup_vars: set[str],
        local_vgroup_len: dict[str, int],
        local_num_vars: dict[str, float],
    ) -> None:
        if isinstance(target, (ast.Tuple, ast.List)):
            val_cls = self._classify_filled_expr(
                value,
                filled_vars=local_filled,
                filled_list_vars=local_filled_lists,
                rect_vars=local_rect_vars,
                num_vars=local_num_vars,
            )
            if val_cls is not None and val_cls[0] == "tuple":
                for elt, slot_cls in zip(target.elts, val_cls[1], strict=False):
                    ekey = _static_binding_key(elt)
                    if ekey is None:
                        continue
                    local_filled.pop(ekey, None)
                    local_filled_lists.discard(ekey)
                    local_rect_vars.discard(ekey)
                    local_vgroup_vars.discard(ekey)
                    local_vgroup_len.pop(ekey, None)
                    local_num_vars.pop(ekey, None)
                    if slot_cls is not None:
                        local_filled[ekey] = slot_cls
            elif isinstance(value, (ast.Tuple, ast.List)):
                for elt, val_elt in zip(target.elts, value.elts, strict=False):
                    self._record_prepass_binding(
                        elt,
                        val_elt,
                        local_filled,
                        local_filled_lists,
                        local_rect_vars,
                        local_vgroup_vars,
                        local_vgroup_len,
                        local_num_vars,
                    )
            return

        key = _static_binding_key(target)
        if key is None:
            return

        num = _numeric_const(value, local_num_vars)
        if num is not None:
            local_num_vars[key] = num
        else:
            local_num_vars.pop(key, None)

        if self._is_rect_ctor_expr(value):
            local_rect_vars.add(key)
        else:
            local_rect_vars.discard(key)

        base, _ = _unwrap_transform_chain(value, local_num_vars)
        if isinstance(base, ast.Call) and _short_call_name(base.func) == "VGroup":
            local_vgroup_vars.add(key)
            local_vgroup_len[key] = len(base.args)
        else:
            local_vgroup_vars.discard(key)
            local_vgroup_len.pop(key, None)

        cls = self._classify_filled_expr(
            value,
            filled_vars=local_filled,
            filled_list_vars=local_filled_lists,
            rect_vars=local_rect_vars,
            num_vars=local_num_vars,
        )
        if cls is not None:
            local_filled[key] = cls
        else:
            local_filled.pop(key, None)

        if self._is_filled_sequence_expr(
            value,
            filled_vars=local_filled,
            filled_list_vars=local_filled_lists,
            rect_vars=local_rect_vars,
            num_vars=local_num_vars,
        ):
            local_filled_lists.add(key)
        else:
            local_filled_lists.discard(key)

    def _track_prepass_mutation(
        self,
        call: ast.Call,
        local_filled: dict[str, tuple[Any, ...]],
        local_filled_lists: set[str],
        local_rect_vars: set[str],
        local_vgroup_vars: set[str],
        local_vgroup_len: dict[str, int],
        local_num_vars: dict[str, float],
        *,
        in_loop: bool,
    ) -> None:
        if not isinstance(call.func, ast.Attribute):
            return
        vkey = _static_binding_key(call.func.value)
        if vkey is None:
            return
        attr = call.func.attr
        if attr == "add" and vkey in local_vgroup_vars:
            cur_len = local_vgroup_len.get(vkey, 0)
            existing = local_filled.get(vkey)
            bg_idxs = (
                set(existing[1]) if existing is not None and existing[0] == "vgroup" else set()
            )
            added_filled = False
            for offset, arg in enumerate(call.args):
                acls = self._classify_filled_expr(
                    arg,
                    filled_vars=local_filled,
                    filled_list_vars=local_filled_lists,
                    rect_vars=local_rect_vars,
                    num_vars=local_num_vars,
                )
                if acls is not None and acls[0] in ("shape", "vgroup", "spotlight"):
                    bg_idxs.add(cur_len + offset)
                    added_filled = True
            local_vgroup_len[vkey] = cur_len + len(call.args)
            if bg_idxs:
                local_filled[vkey] = ("vgroup", frozenset(bg_idxs))
            if in_loop and added_filled and cur_len == 0:
                local_filled_lists.add(vkey)
        elif attr == "append" and call.args:
            acls = self._classify_filled_expr(
                call.args[0],
                filled_vars=local_filled,
                filled_list_vars=local_filled_lists,
                rect_vars=local_rect_vars,
                num_vars=local_num_vars,
            )
            if acls is not None and acls[0] in ("shape", "vgroup", "spotlight"):
                local_filled_lists.add(vkey)
            else:
                local_filled_lists.discard(vkey)
        elif attr == "set_fill" and (vkey in local_rect_vars or vkey in local_filled):
            op_node = _get_kwarg(call, "opacity")
            if op_node is None and len(call.args) >= 2:
                op_node = call.args[1]
            num = _numeric_const(op_node, local_num_vars)
            if num is not None:
                if num > 0.0:
                    if vkey not in local_filled:
                        local_filled[vkey] = ("shape",)
                elif local_filled.get(vkey) == ("shape",):
                    local_filled.pop(vkey, None)

    def _summarize_func_text_params(
        self,
        fn: ast.FunctionDef | ast.AsyncFunctionDef,
        is_method: bool,
    ) -> tuple[
        tuple[frozenset[int], frozenset[str], int | None] | None,
        tuple[frozenset[int], frozenset[str], int | None] | None,
        str | None,
    ]:
        param_to_pos, param_kw_allowed, vararg_name, param_defaults = _extract_fn_param_map(
            fn, is_method
        )
        all_params = set(param_to_pos)
        if vararg_name is not None:
            all_params.add(vararg_name)
        if not all_params:
            return None, None, None

        tainted_from: dict[str, set[str]] = {p: {p} for p in all_params}
        text_params: set[str] = set()
        cmu_params: set[str] = set()
        forwarded_font: str | None = None

        for stmt in _iter_shallow_stmts(fn.body):
            if isinstance(stmt, ast.For):
                iter_taint = _expr_taint_params(stmt.iter, tainted_from)
                _bind_taint_target(stmt.target, iter_taint, tainted_from)
            elif isinstance(stmt, ast.Assign):
                val_taint = _expr_taint_params(stmt.value, tainted_from)
                for tgt in stmt.targets:
                    _bind_taint_target(tgt, val_taint, tainted_from)
            elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                val_taint = _expr_taint_params(stmt.value, tainted_from)
                _bind_taint_target(stmt.target, val_taint, tainted_from)

            for call, call_taint in _iter_shallow_calls_with_taint(stmt, tainted_from):
                short = _short_call_name(call.func)

                # 1. On-screen text parameters (for CTL016)
                text_args = _extract_text_args_for_builtin(call, short)
                if not text_args and short is not None and short in self.func_text_params:
                    text_args = _extract_call_args_by_spec(call, self.func_text_params[short])
                for arg_node in text_args:
                    text_params.update(_expr_taint_params(arg_node, call_taint))

                # 2. CMU-Serif text parameters (for CTL014)
                cmu_args: list[ast.AST] = []
                is_cmu_default = False
                if short in CMU_DEFAULT_TEXT_FUNCS:
                    cmu_args = _extract_cmu_text_args_for_builtin(call, short)
                    font_kw = _get_kwarg(call, "font")
                    if font_kw is None:
                        is_cmu_default = True
                    elif (flag := _is_cmu_font_value(font_kw)) is not None:
                        is_cmu_default = flag
                    elif isinstance(font_kw, ast.Name) and font_kw.id in all_params:
                        forwarded_font = font_kw.id
                        dflt = param_defaults.get(font_kw.id)
                        if dflt is not None and _is_cmu_font_value(dflt) is True:
                            is_cmu_default = True
                elif short in CMU_EXPLICIT_TEXT_FUNCS:
                    cmu_args = _extract_cmu_text_args_for_builtin(call, short)
                    font_kw = _get_kwarg(call, "font")
                    if (flag := _is_cmu_font_value(font_kw)) is not None:
                        is_cmu_default = flag
                    elif isinstance(font_kw, ast.Name) and font_kw.id in all_params:
                        forwarded_font = font_kw.id
                        dflt = param_defaults.get(font_kw.id)
                        if dflt is not None and _is_cmu_font_value(dflt) is True:
                            is_cmu_default = True
                elif short is not None and short in self.func_cmu_text_params:
                    cmu_args = _extract_call_args_by_spec(call, self.func_cmu_text_params[short])
                    font_kw = _get_kwarg(call, "font")
                    if font_kw is None:
                        is_cmu_default = True
                    elif (flag := _is_cmu_font_value(font_kw)) is not None:
                        is_cmu_default = flag
                    elif isinstance(font_kw, ast.Name) and font_kw.id in all_params:
                        forwarded_font = font_kw.id
                        dflt = param_defaults.get(font_kw.id)
                        if dflt is None or _is_cmu_font_value(dflt) is True:
                            is_cmu_default = True
                if is_cmu_default:
                    for arg_node in cmu_args:
                        cmu_params.update(_expr_taint_params(arg_node, call_taint))

        def _build_spec(
            pnames: set[str],
        ) -> tuple[frozenset[int], frozenset[str], int | None] | None:
            if not pnames:
                return None
            pos_idxs: set[int] = set()
            kw_names: set[str] = set()
            vararg_start: int | None = None
            num_pos = sum(1 for v in param_to_pos.values() if v is not None)
            for pname in pnames:
                if pname == vararg_name:
                    vararg_start = num_pos
                    continue
                pos = param_to_pos.get(pname)
                if pos is not None:
                    pos_idxs.add(pos)
                if pname in param_kw_allowed:
                    kw_names.add(pname)
            if not pos_idxs and not kw_names and vararg_start is None:
                return None
            return (frozenset(pos_idxs), frozenset(kw_names), vararg_start)

        return _build_spec(text_params), _build_spec(cmu_params), forwarded_font

    # ---- Per-Function Lexical Scoping -------------------------------------

    def _snapshot_scope(self) -> dict[str, Any]:
        return {
            "image_vars": set(self.image_vars),
            "vgroup_vars": set(self.vgroup_vars),
            "brace_vars": set(self.brace_vars),
            "card_asset_map": dict(self.card_asset_map),
            "filled_vars": dict(self.filled_vars),
            "filled_list_vars": set(self.filled_list_vars),
            "rect_vars": set(self.rect_vars),
            "vgroup_len": dict(self.vgroup_len),
            "route_vars": set(self.route_vars),
            "route_dot_vars": set(self.route_dot_vars),
            "str_vars": dict(self.str_vars),
            "num_vars": dict(self.num_vars),
            "param_defaults": dict(self._current_fn_param_defaults),
            "editorial_side_zone_vars": dict(self.editorial_side_zone_vars),
            "active_micro_drift": dict(self.active_micro_drift),
            "active_camera_updater": self.active_camera_updater,
            "math_active_in_beat": self.math_active_in_beat,
            "unpinned_headers": set(self.unpinned_headers),
            "swap_header_unpinned_var": self.swap_header_unpinned_var,
            "current_beat_id": self.current_beat_id,
        }

    def _restore_scope(self, saved: dict[str, Any]) -> None:
        # Preserve self.* updates made inside the function, restore non-self.* locals
        self.image_vars = {k for k in self.image_vars if k.startswith("self.")} | {
            k for k in saved["image_vars"] if not k.startswith("self.")
        }
        self.vgroup_vars = {k for k in self.vgroup_vars if k.startswith("self.")} | {
            k for k in saved["vgroup_vars"] if not k.startswith("self.")
        }
        self.brace_vars = {k for k in self.brace_vars if k.startswith("self.")} | {
            k for k in saved["brace_vars"] if not k.startswith("self.")
        }
        self.card_asset_map = {
            **{k: v for k, v in saved["card_asset_map"].items() if not k.startswith("self.")},
            **{k: v for k, v in self.card_asset_map.items() if k.startswith("self.")},
        }
        self.filled_vars = {
            **{k: v for k, v in saved["filled_vars"].items() if not k.startswith("self.")},
            **{k: v for k, v in self.filled_vars.items() if k.startswith("self.")},
        }
        self.filled_list_vars = {k for k in self.filled_list_vars if k.startswith("self.")} | {
            k for k in saved["filled_list_vars"] if not k.startswith("self.")
        }
        self.rect_vars = {k for k in self.rect_vars if k.startswith("self.")} | {
            k for k in saved["rect_vars"] if not k.startswith("self.")
        }
        self.vgroup_len = {
            **{k: v for k, v in saved["vgroup_len"].items() if not k.startswith("self.")},
            **{k: v for k, v in self.vgroup_len.items() if k.startswith("self.")},
        }
        self.route_vars = {k for k in self.route_vars if k.startswith("self.")} | {
            k for k in saved["route_vars"] if not k.startswith("self.")
        }
        self.route_dot_vars = {k for k in self.route_dot_vars if k.startswith("self.")} | {
            k for k in saved["route_dot_vars"] if not k.startswith("self.")
        }
        self.str_vars = {
            **{k: v for k, v in saved["str_vars"].items() if not k.startswith("self.")},
            **{k: v for k, v in self.str_vars.items() if k.startswith("self.")},
        }
        self.num_vars = {
            **{k: v for k, v in saved["num_vars"].items() if not k.startswith("self.")},
            **{k: v for k, v in self.num_vars.items() if k.startswith("self.")},
        }
        self._current_fn_param_defaults = saved["param_defaults"]
        self.editorial_side_zone_vars = {
            **{
                k: v
                for k, v in saved["editorial_side_zone_vars"].items()
                if not k.startswith("self.")
            },
            **{k: v for k, v in self.editorial_side_zone_vars.items() if k.startswith("self.")},
        }
        self.active_micro_drift = dict(saved["active_micro_drift"])
        self.active_camera_updater = saved["active_camera_updater"]
        self.math_active_in_beat = saved["math_active_in_beat"]
        self.unpinned_headers = set(saved["unpinned_headers"])
        self.swap_header_unpinned_var = saved["swap_header_unpinned_var"]
        self.current_beat_id = saved["current_beat_id"]

    def _clear_single_binding(self, key: str) -> None:
        self.image_vars.discard(key)
        self.multiply_card_vars.discard(key)
        self.card_asset_map.pop(key, None)
        self.vgroup_vars.discard(key)
        self.brace_vars.discard(key)
        self.filled_vars.pop(key, None)
        self.filled_list_vars.discard(key)
        self.rect_vars.discard(key)
        self.vgroup_len.pop(key, None)
        self.route_vars.discard(key)
        self.route_dot_vars.discard(key)
        self.str_vars.pop(key, None)
        self.num_vars.pop(key, None)
        self.editorial_side_zone_vars.pop(key, None)
        self.unpinned_headers.discard(key)

    def _visit_function_like(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        saved = self._snapshot_scope()
        # Reset per-method flow tracking so sibling methods don't bleed drift/HUD/beat state
        self.active_micro_drift = {}
        self.active_camera_updater = None
        self.math_active_in_beat = False
        self.unpinned_headers = set()
        self.swap_header_unpinned_var = None
        self.current_beat_id = None
        _, _, vararg_name, param_defaults = _extract_fn_param_map(node, False)
        self._current_fn_param_defaults = param_defaults
        # Clear shadowed parameter names from inherited bindings and register numeric defaults
        param_names = (
            [a.arg for a in node.args.posonlyargs]
            + [a.arg for a in node.args.args]
            + [a.arg for a in node.args.kwonlyargs]
        )
        if vararg_name:
            param_names.append(vararg_name)
        if node.args.kwarg:
            param_names.append(node.args.kwarg.arg)
        for pname in param_names:
            self._clear_single_binding(pname)
        for pname, dflt in param_defaults.items():
            num = _numeric_const(dflt)
            if num is not None:
                self.num_vars[pname] = num
        self.generic_visit(node)
        self._restore_scope(saved)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function_like(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function_like(node)

    def visit_For(self, node: ast.For) -> None:
        self.visit(node.iter)
        self.visit(node.target)
        # If iterating over a known filled-container list/literal, bind loop var as filled
        iter_key = self._binding_key(node.iter)
        iter_is_filled = (iter_key is not None and iter_key in self.filled_list_vars) or (
            self._is_filled_sequence_expr(node.iter)
        )
        if isinstance(node.target, ast.Name):
            self._clear_single_binding(node.target.id)
            if iter_is_filled:
                self.filled_vars[node.target.id] = ("shape",)
        self._in_loop_depth += 1
        try:
            for stmt in node.body:
                self.visit(stmt)
        finally:
            self._in_loop_depth -= 1
        for stmt in node.orelse:
            self.visit(stmt)

    def visit_While(self, node: ast.While) -> None:
        self.visit(node.test)
        self._in_loop_depth += 1
        try:
            for stmt in node.body:
                self.visit(stmt)
        finally:
            self._in_loop_depth -= 1
        for stmt in node.orelse:
            self.visit(stmt)

    # ---- Imports (CTL001, CTL007, CTL008, CTL021) -------------------------

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            mod = alias.name
            top = mod.split(".")[0]
            if alias.asname:
                self.ctl021_import_aliases[alias.asname] = mod
            else:
                self.ctl021_import_aliases[top] = top
            if top in BANNED_IMPORTS_CTL001:
                self._add(
                    "CTL001",
                    "ERROR",
                    node,
                    f"Banned ManimGL/plugin import `{mod}`",
                    "Use ManimCE v0.22.1 (`from manim import ...`) and `lecture_kit` helpers.",
                )
            if mod == "manim.camera" or mod.startswith("manim.camera."):
                self._add(
                    "CTL007",
                    "ERROR",
                    node,
                    f"Internal camera import `{mod}` breaks v0.30.0 forward compatibility",
                    "Use `LectureScene` (`MovingCameraScene`) and `self.camera.frame`.",
                )
            if top in BANNED_UNSAFE_IMPORTS:
                self._add(
                    "CTL008",
                    "ERROR",
                    node,
                    f"Unsafe import `{mod}` forbidden inside scene scripts",
                    "Keep `scene.py` pure visual choreography; external I/O belongs in plugin scripts.",
                )
            if (
                mod in ("google.genai", "urllib.request")
                or mod.startswith(("google.genai.", "urllib.request."))
                or top in CTL021_BANNED_NETWORK_TOPS
            ):
                self._add(
                    "CTL021",
                    "ERROR",
                    node,
                    f"Read-only scene guard: live API/network/subprocess import `{mod}` forbidden inside `scene.py`",
                    CTL021_STAGE2B_HINT,
                )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        mod = node.module or ""
        top = mod.split(".")[0]
        if top in BANNED_IMPORTS_CTL001:
            self._add(
                "CTL001",
                "ERROR",
                node,
                f"Banned ManimGL/plugin import from `{mod}`",
                "Use ManimCE v0.22.1 (`from manim import ...`) and `lecture_kit` helpers.",
            )
        if mod == "manim.camera" or mod.startswith("manim.camera."):
            self._add(
                "CTL007",
                "ERROR",
                node,
                f"Internal camera import from `{mod}` breaks v0.30.0 forward compatibility",
                "Use `LectureScene` (`MovingCameraScene`) and `self.camera.frame`.",
            )
        if top in BANNED_UNSAFE_IMPORTS:
            self._add(
                "CTL008",
                "ERROR",
                node,
                f"Unsafe import from `{mod}` forbidden inside scene scripts",
                "Keep `scene.py` pure visual choreography; external I/O belongs in plugin scripts.",
            )
        ctl021_mod_hit = (
            mod in ("google.genai", "urllib.request")
            or mod.startswith(("google.genai.", "urllib.request."))
            or top in CTL021_BANNED_NETWORK_TOPS
        )
        if ctl021_mod_hit:
            self._add(
                "CTL021",
                "ERROR",
                node,
                f"Read-only scene guard: live API/network/subprocess import from `{mod}` forbidden inside `scene.py`",
                CTL021_STAGE2B_HINT,
            )
        for alias in node.names:
            local_name = alias.asname or alias.name
            if local_name != "*":
                self.ctl021_import_aliases[local_name] = (
                    f"{mod}.{alias.name}" if mod else alias.name
                )
            if alias.name in BANNED_NAMES_CTL001:
                self._add(
                    "CTL001",
                    "ERROR",
                    node,
                    f"Banned ManimGL/Pi-creature symbol `{alias.name}`",
                    "Replace with ManimCE v0.22.1 + `lecture_kit` equivalents.",
                )
            if alias.name in CTL022_REMOVED_SYMBOLS:
                self._add(
                    "CTL022",
                    "ERROR",
                    node,
                    f"Removed legacy dark-void symbol `{alias.name}` is forbidden in V6",
                    "Use active V6 theme tokens (`_C.SCRIM_BG`, `_C.CANVAS_BG`, `_C.CARD_BG`).",
                )
            if top == "os" and alias.name in BANNED_OS_CALLS:
                self._add(
                    "CTL008",
                    "ERROR",
                    node,
                    f"Unsafe OS import `from os import {alias.name}` forbidden inside scene scripts",
                    "Scene scripts must not execute shell commands or delete files.",
                )
            if not ctl021_mod_hit and (
                (mod == "google" and alias.name == "genai")
                or (mod == "urllib" and alias.name == "request")
            ):
                self._add(
                    "CTL021",
                    "ERROR",
                    node,
                    f"Read-only scene guard: live API/network import `from {mod} import {alias.name}` forbidden inside `scene.py`",
                    CTL021_STAGE2B_HINT,
                )
        self.generic_visit(node)

    # ---- Classes (CTL001 CONFIG, CTL011 Scene base) -----------------------

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for base in node.bases:
            bname = _short_call_name(base)
            if bname in BANNED_NAMES_CTL001:
                self._add(
                    "CTL001",
                    "ERROR",
                    base,
                    f"Banned ManimGL/Pi-creature base class `{bname}`",
                    "Subclass `LectureScene` from `lecture_kit`.",
                )
            elif bname == "ThreeDScene":
                self._add(
                    "CTL011",
                    "WARNING",
                    base,
                    "Cairo `ThreeDScene` renders slowly (0.5-3 fps)",
                    "Prefer 2D `LectureScene` or pre-rendered Matplotlib/HTML cards.",
                )
            elif bname in RAW_SCENE_BASES:
                self._add(
                    "CTL011",
                    "WARNING",
                    base,
                    f"Scene `{node.name}` inherits raw `{bname}` instead of `LectureScene`",
                    "Inherit `LectureScene` from `lecture_kit` for AudioTimeline & geometry QA.",
                )

        for stmt in node.body:
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name) and target.id == "CONFIG":
                        self._add(
                            "CTL001",
                            "ERROR",
                            stmt,
                            "ManimGL class-level `CONFIG = {...}` dict is ignored in ManimCE",
                            "Set attributes in `setup()` / `__init__()` or via `lecture_kit`.",
                        )
        self.generic_visit(node)

    # ---- Names, Attributes & Constants (CTL001, CTL022) -------------------

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load):
            if node.id in BANNED_NAMES_CTL001:
                self._add(
                    "CTL001",
                    "ERROR",
                    node,
                    f"Banned ManimGL/Pi-creature symbol `{node.id}`",
                    "Replace with ManimCE v0.22.1 + `lecture_kit` equivalents (`Create`, `Formula`, `ProseText`, `config.frame_width`).",
                )
            elif node.id in CTL022_REMOVED_SYMBOLS:
                self._add(
                    "CTL022",
                    "ERROR",
                    node,
                    f"Removed legacy dark-void symbol `{node.id}` is forbidden in V6",
                    "Use active V6 theme tokens (`_C.SCRIM_BG`, `_C.CANVAS_BG`, `_C.CARD_BG`).",
                )
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.ctx, ast.Load):
            if node.attr in BANNED_NAMES_CTL001:
                self._add(
                    "CTL001",
                    "ERROR",
                    node,
                    f"Banned ManimGL/Pi-creature symbol `{node.attr}`",
                    "Replace with ManimCE v0.22.1 + `lecture_kit` equivalents.",
                )
            elif node.attr in CTL022_REMOVED_SYMBOLS:
                self._add(
                    "CTL022",
                    "ERROR",
                    node,
                    f"Removed legacy dark-void attribute `{node.attr}` is forbidden in V6",
                    "Use active V6 theme tokens (`_C.SCRIM_BG`, `_C.CANVAS_BG`, `_C.CARD_BG`).",
                )
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            val = node.value
            val_low = val.lower()
            for preset in CTL022_REMOVED_PRESETS:
                if preset in val_low:
                    self._add(
                        "CTL022",
                        "ERROR",
                        node,
                        f"Removed legacy preset string `{preset}` is forbidden in V6 scenes",
                        "Use one of the 3 V6 themes (`warm_chalkboard`, `engineering_vellum`, `editorial_broadsheet`).",
                    )
                    break
            seen_banned: set[str] = set()
            for match in CTL022_HEX_RE.finditer(val):
                h_up = match.group(0).upper()
                if h_up in CTL022_BANNED_HEXES and h_up not in seen_banned:
                    seen_banned.add(h_up)
                    self._add(
                        "CTL022",
                        "ERROR",
                        node,
                        f"Removed legacy dark-void/neon hex `{match.group(0)}` is forbidden in V6",
                        "Use dynamic theme tokens (`_C.CANVAS_BG`, `_C.CARD_BG`, `_C.PRIMARY`, `_C.WARNING`).",
                    )
        self.generic_visit(node)

    # ---- Assignments & Mutations (CTL005, CTL007, CTL013-016 tracking) ----

    def _is_route_mobject_expr(self, node: ast.AST | None) -> bool:
        if node is None:
            return False
        base, _ = _unwrap_transform_chain(node, self.num_vars)
        key = self._binding_key(base)
        if key is not None and key in self.route_vars:
            return True
        return (
            isinstance(base, ast.Call)
            and isinstance(base.func, ast.Attribute)
            and base.func.attr == "route_mobject"
        )

    def _is_route_dot_expr(self, node: ast.AST | None) -> bool:
        if node is None:
            return False
        base, _ = _unwrap_transform_chain(node, self.num_vars)
        if not isinstance(base, ast.Call) or _short_call_name(base.func) != "Dot":
            return False
        pt_arg = base.args[0] if base.args else _get_kwarg(base, "point")
        if (
            isinstance(pt_arg, ast.Call)
            and isinstance(pt_arg.func, ast.Attribute)
            and pt_arg.func.attr in ("get_start", "get_end", "point_from_proportion")
        ):
            return self._is_route_mobject_expr(pt_arg.func.value)
        return False

    def _record_binding(self, target: ast.AST, value: ast.AST | None) -> None:
        if value is None:
            return
        if isinstance(target, (ast.Tuple, ast.List)):
            val_cls = self._classify_filled_expr(value)
            if val_cls is not None and val_cls[0] == "tuple":
                for elt, slot_cls in zip(target.elts, val_cls[1], strict=False):
                    ekey = self._binding_key(elt)
                    if ekey is None:
                        continue
                    self._clear_single_binding(ekey)
                    if slot_cls is not None:
                        self.filled_vars[ekey] = slot_cls
            elif isinstance(value, (ast.Tuple, ast.List)):
                for elt, val_elt in zip(target.elts, value.elts, strict=False):
                    self._record_binding(elt, val_elt)
            else:
                for elt in target.elts:
                    ekey = self._binding_key(elt)
                    if ekey is not None:
                        self._clear_single_binding(ekey)
            return

        key = self._binding_key(target)
        if key is None:
            return

        if self._is_image_expr(value):
            self.image_vars.add(key)
            asset_id = self._resolve_card_asset_id(value)
            if asset_id is not None:
                self.card_asset_map[key] = asset_id
        else:
            self.image_vars.discard(key)
            self.card_asset_map.pop(key, None)

        if self._is_multiply_card_expr(value):
            self.multiply_card_vars.add(key)
        else:
            self.multiply_card_vars.discard(key)

        base, _ = _unwrap_transform_chain(value, self.num_vars)
        if isinstance(base, ast.Call):
            self._assigned_call_target[id(base)] = key
        if isinstance(base, ast.Call) and _short_call_name(base.func) == "VGroup":
            self.vgroup_vars.add(key)
            self.vgroup_len[key] = len(base.args)
        else:
            self.vgroup_vars.discard(key)
            self.vgroup_len.pop(key, None)

        if self._is_brace_expr(value):
            self.brace_vars.add(key)
        else:
            self.brace_vars.discard(key)

        if self._is_rect_ctor_expr(value):
            self.rect_vars.add(key)
        else:
            self.rect_vars.discard(key)

        num = _numeric_const(value, self.num_vars)
        if num is not None:
            self.num_vars[key] = num
        else:
            self.num_vars.pop(key, None)

        cls = self._classify_filled_expr(value)
        if cls is not None:
            self.filled_vars[key] = cls
        else:
            self.filled_vars.pop(key, None)

        if self._is_filled_sequence_expr(value):
            self.filled_list_vars.add(key)
        else:
            self.filled_list_vars.discard(key)

        if self._is_route_mobject_expr(value):
            self.route_vars.add(key)
        else:
            self.route_vars.discard(key)

        if self._is_route_dot_expr(value):
            self.route_dot_vars.add(key)
        else:
            self.route_dot_vars.discard(key)

        str_vals = _iter_string_literals(value, self.str_vars)
        if str_vals:
            self.str_vars[key] = str_vals
        else:
            self.str_vars.pop(key, None)

    @staticmethod
    def _is_multiply_card_expr(node: ast.AST | None) -> bool:
        if node is None:
            return False
        base, _ = _unwrap_transform_chain(node, {})
        if not isinstance(base, ast.Call):
            return False
        short = _short_call_name(base.func)
        if short not in ("AnchorOverlayCard", "load_card"):
            return False
        bm_kw = _get_kwarg(base, "blend_mode")
        return (
            isinstance(bm_kw, ast.Constant)
            and isinstance(bm_kw.value, str)
            and bm_kw.value.strip().lower() == "multiply"
        )

    def _track_mutating_call(self, node: ast.Call) -> None:
        if not isinstance(node.func, ast.Attribute):
            return
        vkey = self._binding_key(node.func.value)
        if vkey is None:
            return
        attr = node.func.attr
        if attr == "add" and vkey in self.vgroup_vars:
            cur_len = self.vgroup_len.get(vkey, 0)
            existing = self.filled_vars.get(vkey)
            bg_idxs = (
                set(existing[1]) if existing is not None and existing[0] == "vgroup" else set()
            )
            added_filled = False
            for offset, arg in enumerate(node.args):
                acls = self._classify_filled_expr(arg)
                if acls is not None and acls[0] in ("shape", "vgroup", "spotlight"):
                    bg_idxs.add(cur_len + offset)
                    added_filled = True
            self.vgroup_len[vkey] = cur_len + len(node.args)
            if bg_idxs:
                self.filled_vars[vkey] = ("vgroup", frozenset(bg_idxs))
            if self._in_loop_depth > 0 and added_filled and cur_len == 0:
                self.filled_list_vars.add(vkey)
        elif attr == "append" and node.args:
            acls = self._classify_filled_expr(node.args[0])
            if acls is not None and acls[0] in ("shape", "vgroup", "spotlight"):
                self.filled_list_vars.add(vkey)
            else:
                self.filled_list_vars.discard(vkey)
        elif attr == "set_fill" and (vkey in self.rect_vars or vkey in self.filled_vars):
            op_node = _get_kwarg(node, "opacity")
            if op_node is None and len(node.args) >= 2:
                op_node = node.args[1]
            num = _numeric_const(op_node, self.num_vars)
            if num is not None:
                if num > 0.0:
                    if vkey not in self.filled_vars:
                        self.filled_vars[vkey] = ("shape",)
                elif self.filled_vars.get(vkey) == ("shape",):
                    self.filled_vars.pop(vkey, None)

    def _check_points_subscript(self, target: ast.AST, stmt: ast.AST) -> None:
        if (
            isinstance(target, ast.Subscript)
            and isinstance(target.value, ast.Attribute)
            and target.value.attr == "points"
        ):
            self._add(
                "CTL007",
                "ERROR",
                stmt,
                "In-place subscript mutation on `.points[...]` breaks v0.30.0 forward compatibility",
                "Use `.shift()`, `.scale()`, `.apply_function()`, or reassign `mob.points = ...`.",
            )

    def _check_ctl021_depth_parallax_assign(
        self,
        target: ast.AST,
        value: ast.AST | None,
        stmt: ast.AST,
    ) -> None:
        key = _static_binding_key(target)
        if key not in ("depth_parallax_px", "self.depth_parallax_px"):
            return
        num = _numeric_const(value, self.num_vars)
        if num is not None and abs(num) > CTL021_DEPTH_PARALLAX_MAX_PX + 1e-9:
            self._add(
                "CTL021",
                "ERROR",
                stmt,
                f"`{key} = {num:g}` exceeds +/-{int(CTL021_DEPTH_PARALLAX_MAX_PX)}px isometric metric-depth warp ceiling",
                "Keep `abs(depth_parallax_px) <= 6` or use multi-layer `ParallaxDiorama` for camera pans.",
            )

    def _check_ctl022_bg_assign(
        self,
        target: ast.AST,
        value: ast.AST | None,
        stmt: ast.AST,
    ) -> None:
        if value is None:
            return
        dotted = _dotted_name(target) or ""
        if dotted not in (
            "self.camera.background_color",
            "config.background_color",
            "camera.background_color",
        ):
            return
        if _is_pure_black_expr(value):
            self._add(
                "CTL022",
                "ERROR",
                stmt,
                f"Hardcoding pure-black `{dotted}` overrides active V6 theme `{self.theme_id}`",
                "Remove hardcoded BLACK/#000000 background overrides and let `LectureScene` set `_C.CANVAS_BG`.",
            )
            return
        if self.theme_polarity == "light_paper":
            hex_val = _extract_hex_literal_expr(value)
            if (
                hex_val is not None
                and hex_val not in CTL022_BANNED_HEXES
                and ctl_tokens.relative_luminance(hex_val) < 0.20
            ):
                self._add(
                    "CTL022",
                    "ERROR",
                    stmt,
                    f"Dark `{dotted} = {hex_val!r}` violates `{self.theme_id}` light_paper polarity",
                    "Use `_C.CANVAS_BG` so background polarity matches the active V6 light paper theme.",
                )
        elif self.theme_polarity == "dark_matte" and _is_pure_white_expr(value):
            self._add(
                "CTL022",
                "ERROR",
                stmt,
                f"Pure-white `{dotted}` violates `{self.theme_id}` dark_matte polarity",
                "Use `_C.CANVAS_BG` so background polarity matches the active V6 dark matte theme.",
            )

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._check_points_subscript(target, node)
            self._check_ctl021_depth_parallax_assign(target, node.value, node)
            self._check_ctl022_bg_assign(target, node.value, node)
            self._record_binding(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._check_points_subscript(node.target, node)
        self._check_ctl021_depth_parallax_assign(node.target, node.value, node)
        self._check_ctl022_bg_assign(node.target, node.value, node)
        self._record_binding(node.target, node.value)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        tgt = node.target
        is_points = (isinstance(tgt, ast.Attribute) and tgt.attr == "points") or (
            isinstance(tgt, ast.Subscript)
            and isinstance(tgt.value, ast.Attribute)
            and tgt.value.attr == "points"
        )
        if is_points:
            self._add(
                "CTL007",
                "ERROR",
                node,
                "In-place augmented mutation `mob.points += ...` breaks v0.30.0 forward compatibility",
                "Use `.shift()`, `.scale()`, `.apply_function()`, or `mob.points = mob.points + ...`.",
            )
        self.generic_visit(node)

    # ---- Calls (CTL001..CTL022) -------------------------------------------

    def visit_Call(self, node: ast.Call) -> None:
        short = _short_call_name(node.func)
        dotted = _dotted_name(node.func) or ""

        self._track_mutating_call(node)
        self._check_ctl001_call(node, short)
        if self.math_engine == "typst":
            self._check_ctl002_call(node, short)
        self._check_ctl003_call(node, short)
        self._check_ctl004_call(node, short)
        self._check_ctl005_call(node, short)
        self._check_ctl006_call(node, short)
        self._check_ctl008_call(node, short, dotted)
        self._check_ctl009_call(node, short)
        self._check_ctl010_call(node, short)
        self._check_ctl011_call(node, short)
        self._check_ctl012_call(node, short)
        self._check_ctl013_call(node, short)
        self._check_ctl014_call(node, short)
        self._check_ctl015_call(node, short)
        self._check_ctl016_call(node, short)
        self._check_ctl017_call(node, short)
        self._check_ctl018_call(node, short, dotted)
        self._check_ctl019_call(node, short, dotted)
        self._check_ctl020_call(node, short)
        self._check_ctl021_call(node, short, dotted)
        self._check_ctl022_call(node, short)

        self.generic_visit(node)

    def _check_ctl001_call(self, node: ast.Call, short: str | None) -> None:
        if isinstance(node.func, ast.Attribute) and node.func.attr == "get_graph":
            self._add(
                "CTL001",
                "ERROR",
                node,
                "ManimGL `.get_graph(...)` removed in ManimCE v0.22.1",
                "Use `SafeAxes.plot(...)` instead.",
            )
        if short == "Code" and _get_kwarg(node, "code") is not None:
            self._add(
                "CTL001",
                "ERROR",
                node,
                "`Code(code=...)` kwarg is deprecated/removed in ManimCE v0.22.1",
                "Render code via `render_assets.py` `code_card` template + `AnchorOverlayCard`.",
            )

    def _check_ctl002_call(self, node: ast.Call, short: str | None) -> None:
        if short in TEX_DIRECT_CLASSES:
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `{short}(...)` forbidden in typst mode",
                "Use `Formula(...)` or `SafeTypstProse(...)` from `lecture_kit`.",
            )
            return
        if short in TEX_DECIMAL_CLASSES:
            mob_cls = _get_kwarg(node, "mob_class")
            unit_kw = _get_kwarg(node, "unit")
            has_unit = unit_kw is not None and not (
                isinstance(unit_kw, ast.Constant) and unit_kw.value is None
            )
            if not _is_safe_text_ctor(mob_cls) or has_unit:
                self._add(
                    "CTL002",
                    "ERROR",
                    node,
                    f"Hidden TeX call `{short}(...)` shells out to `latex` (default `mob_class=MathTex` or `unit=`)",
                    "Use `SafeDecimal(...)` or `SafeInteger(...)` from `lecture_kit`.",
                )
            return
        if short in TEX_NUMBERLINE_CLASSES:
            if not _is_safe_text_ctor(_get_kwarg(node, "label_constructor")):
                self._add(
                    "CTL002",
                    "ERROR",
                    node,
                    "Hidden TeX call `NumberLine(...)` defaults to `label_constructor=MathTex`",
                    "Use `SafeNumberLine(...)` from `lecture_kit`.",
                )
            return
        if short in TEX_AXES_CLASSES:
            axis_ok = _dict_has_safe_label_ctor(_get_kwarg(node, "axis_config"))
            xy_ok = _dict_has_safe_label_ctor(
                _get_kwarg(node, "x_axis_config")
            ) and _dict_has_safe_label_ctor(_get_kwarg(node, "y_axis_config"))
            if not (axis_ok or xy_ok):
                self._add(
                    "CTL002",
                    "ERROR",
                    node,
                    f"Hidden TeX call `{short}(...)` invokes `MathTex` for axis numbers/labels",
                    "Use `SafeAxes(...)` from `lecture_kit`.",
                )
            return
        if short in TEX_VARIABLE_CLASSES:
            self._add(
                "CTL002",
                "ERROR",
                node,
                "Hidden TeX call `Variable(...)` hardcodes `MathTex` for label and `=`",
                "Use `SafeVariable(...)` from `lecture_kit`.",
            )
            return
        if short in TEX_MATRIX_CLASSES:
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `{short}(...)` hardcodes `MathTex` brackets",
                "Use `SafeMatrix(...)` or `Formula(r'\\begin{bmatrix}...\\end{bmatrix}')`.",
            )
            return
        if short in TEX_BRACE_CLASSES:
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `{short}(...)` invokes `Tex`/`MathTex`",
                "Use `SafeBraceLabel(...)` from `lecture_kit`.",
            )
            return
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in ("get_text", "get_tex")
            and self._is_brace_expr(node.func.value)
        ):
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `Brace.{node.func.attr}(...)` shells out to `Tex`/`MathTex`",
                "Use `SafeBraceLabel(...)` from `lecture_kit`.",
            )
            return
        if short in TEX_PROB_TABLE_CLASSES:
            repl = (
                "SafeBarChart"
                if short == "BarChart"
                else "SafeSampleSpace"
                if short == "SampleSpace"
                else "`comparison_card` template + `AnchorOverlayCard`"
            )
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `{short}(...)` invokes `Tex`/`MathTex` internally",
                f"Use `{repl}` from `lecture_kit`.",
            )
            return
        if short in TEX_MISC_CLASSES:
            repl_map = {
                "Title": "SafeTitle",
                "BulletedList": "SafeBullets",
                "LabeledDot": "SafeLabeledDot",
                "Label": "SafeLabeledDot / ProseText",
                "LabeledLine": "Line + ProseText",
                "LabeledArrow": "Arrow + ProseText",
            }
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `{short}(...)` invokes `Tex`/`MathTex` internally",
                f"Use `{repl_map[short]}` from `lecture_kit`.",
            )
            return
        if short in TEX_GRAPH_CLASSES:
            labels_kw = _get_kwarg(node, "labels")
            if isinstance(labels_kw, ast.Constant) and labels_kw.value is True:
                self._add(
                    "CTL002",
                    "ERROR",
                    node,
                    f"Hidden TeX call `{short}(..., labels=True)` renders vertex labels via `MathTex`",
                    "Use `SafeGraph(...)` from `lecture_kit` or pass `labels={v: ProseText(str(v))}`.",
                )
            return
        if short in TEX_MORPH_CLASSES:
            self._add(
                "CTL002",
                "ERROR",
                node,
                "Hidden TeX call `TransformMatchingTex(...)` requires `MathTex` parts",
                "Use `morph_formula(eq1, eq2, ...)` from `lecture_kit`.",
            )

    def _check_ctl003_call(self, node: ast.Call, short: str | None) -> None:
        if short not in MATH_STRING_FUNCS:
            return
        candidate_nodes: list[ast.AST] = list(node.args)
        for kw in node.keywords:
            if kw.arg in ("expr", "math_expression", "tex_strings"):
                candidate_nodes.append(kw.value)
        for arg in candidate_nodes:
            items = list(arg.elts) if isinstance(arg, (ast.List, ast.Tuple)) else [arg]
            for item in items:
                if isinstance(item, ast.JoinedStr):
                    violated, detail = _check_non_raw_latex_fstring_node(item, self.fstring_tokens)
                    if violated:
                        self._add(
                            "CTL003",
                            "ERROR",
                            item,
                            f"Non-raw LaTeX f-string in `{short}(...)` ({detail})",
                            'Prefix math f-strings with raw literal `rf"..."`.',
                        )
                    continue
                violated, detail = _check_non_raw_latex_node(item, self.string_tokens)
                if violated:
                    self._add(
                        "CTL003",
                        "ERROR",
                        item,
                        f"Non-raw LaTeX string in `{short}(...)` ({detail})",
                        'Prefix math strings with raw literal `r"..."`.',
                    )

    def _check_ctl004_call(self, node: ast.Call, short: str | None) -> None:
        if short == "set_resampling_algorithm":
            arg = node.args[0] if node.args else _get_kwarg(node, "resampling_algorithm")
            if arg is not None and _is_lanczos_expr(arg):
                self._add(
                    "CTL004",
                    "ERROR",
                    node,
                    "`LANCZOS`/`ANTIALIAS` resampling crashes Pillow `PERSPECTIVE` transform in ManimCE",
                    "Keep default `BICUBIC` resampling.",
                )
        resamp_kw = _get_kwarg(node, "resampling_algorithm")
        if resamp_kw is not None and _is_lanczos_expr(resamp_kw):
            self._add(
                "CTL004",
                "ERROR",
                node,
                "`LANCZOS`/`ANTIALIAS` resampling crashes Pillow `PERSPECTIVE` transform in ManimCE",
                "Keep default `BICUBIC` resampling.",
            )

    def _check_ctl005_call(self, node: ast.Call, short: str | None) -> None:
        if short == "VGroup":
            for arg in node.args:
                if self._is_image_expr(arg):
                    self._add(
                        "CTL005",
                        "ERROR",
                        node,
                        "`VGroup(...)` cannot wrap `AnchorOverlayCard` / `ImageMobject` (`TypeError`)",
                        "Use `Group(...)` or `card_group(...)` from `lecture_kit`.",
                    )
                    break
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "add":
            vkey = self._binding_key(node.func.value)
            if vkey is not None and vkey in self.vgroup_vars:
                for arg in node.args:
                    if self._is_image_expr(arg):
                        self._add(
                            "CTL005",
                            "ERROR",
                            node,
                            f"`{vkey}.add(...)` cannot add `AnchorOverlayCard` / `ImageMobject` to a `VGroup`",
                            "Use `Group(...)` or `card_group(...)` from `lecture_kit`.",
                        )
                        break
        elif short in ("Transform", "ReplacementTransform"):
            all_args = list(node.args) + [kw.value for kw in node.keywords]
            for arg in all_args:
                if self._is_image_expr(arg):
                    self._add(
                        "CTL005",
                        "ERROR",
                        node,
                        f"`{short}(...)` fails pixel-array shape assertion on `AnchorOverlayCard` / `ImageMobject`",
                        "Use `FadeTransform(...)` or `swap_cards(...)` from `lecture_kit`.",
                    )
                    break

    def _check_ctl006_call(self, node: ast.Call, short: str | None) -> None:
        if short == "SVGMobject":
            self._add(
                "CTL006",
                "ERROR",
                node,
                "Direct `SVGMobject(...)` silently drops `<text>`, `<foreignObject>`, gradients, and arrowheads",
                "Compile assets via `render_assets.py` to 3x RGBA PNG + `anchors.json` and load via `AnchorOverlayCard`, or use `SafeIcon(...)` for UI icons.",
            )

    def _check_ctl008_call(self, node: ast.Call, short: str | None, dotted: str) -> None:
        if short in BANNED_BUILTIN_CALLS and isinstance(node.func, ast.Name):
            self._add(
                "CTL008",
                "ERROR",
                node,
                f"Unsafe dynamic call `{short}(...)` forbidden inside scene scripts",
                "Keep `scene.py` static and declarative.",
            )
            return
        if dotted.startswith("os.") and short in BANNED_OS_CALLS:
            self._add(
                "CTL008",
                "ERROR",
                node,
                f"Unsafe OS call `{dotted}(...)` forbidden inside scene scripts",
                "Scene scripts must not execute shell commands or delete files.",
            )
            return
        if dotted == "shutil.rmtree":
            self._add(
                "CTL008",
                "ERROR",
                node,
                "Destructive call `shutil.rmtree(...)` forbidden inside scene scripts",
                "Scene scripts must not modify or delete filesystem trees.",
            )
            return
        if isinstance(node.func, ast.Attribute) and node.func.attr in BANNED_PATH_MUTATION_METHODS:
            self._add(
                "CTL008",
                "ERROR",
                node,
                f"Filesystem mutation `.{node.func.attr}(...)` forbidden inside scene scripts",
                "Scene scripts must be read-only visual choreography.",
            )
            return
        if short == "open" and isinstance(node.func, ast.Name):
            mode_node = node.args[1] if len(node.args) >= 2 else _get_kwarg(node, "mode")
            if (
                isinstance(mode_node, ast.Constant)
                and isinstance(mode_node.value, str)
                and any(ch in mode_node.value for ch in ("w", "a", "x", "+"))
            ):
                self._add(
                    "CTL008",
                    "ERROR",
                    node,
                    f"Writable `open(..., {mode_node.value!r})` forbidden inside scene scripts",
                    "Scene scripts must not write arbitrary files.",
                )

    def _check_ctl009_call(self, node: ast.Call, short: str | None) -> None:
        if self.manifest_beats is None or self.manifest_cues is None:
            return
        if short in BEAT_METHODS:
            arg0 = node.args[0] if node.args else _get_kwarg(node, "beat_id")
            if (
                isinstance(arg0, ast.Constant)
                and isinstance(arg0.value, str)
                and arg0.value not in self.manifest_beats
            ):
                avail = ", ".join(sorted(self.manifest_beats))
                self._add(
                    "CTL009",
                    "ERROR",
                    arg0,
                    f"Unknown beat ID `{arg0.value}` in `{short}(...)` (available: {avail})",
                    "Align beat IDs with `03_audio/<scene_id>_audio_manifest.json`.",
                )
        elif short in CUE_SINGLE_METHODS:
            arg0 = node.args[0] if node.args else _get_kwarg(node, "cue_id")
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                self.referenced_cues.add(arg0.value)
                if arg0.value not in self.manifest_cues:
                    avail = ", ".join(sorted(self.manifest_cues))
                    self._add(
                        "CTL009",
                        "ERROR",
                        arg0,
                        f"Unknown audio cue ID `{arg0.value}` in `{short}(...)` (available: {avail})",
                        "Align cue IDs with `03_audio/<scene_id>_audio_manifest.json`.",
                    )
        elif short == "span":
            cue_nodes: list[ast.AST] = []
            if len(node.args) >= 1:
                cue_nodes.append(node.args[0])
            elif (kw := _get_kwarg(node, "start_cue")) is not None:
                cue_nodes.append(kw)
            if len(node.args) >= 2:
                cue_nodes.append(node.args[1])
            elif (kw := _get_kwarg(node, "end_cue")) is not None:
                cue_nodes.append(kw)
            for cnode in cue_nodes:
                if isinstance(cnode, ast.Constant) and isinstance(cnode.value, str):
                    self.referenced_cues.add(cnode.value)
                    if cnode.value not in self.manifest_cues:
                        avail = ", ".join(sorted(self.manifest_cues))
                        self._add(
                            "CTL009",
                            "ERROR",
                            cnode,
                            f"Unknown audio cue ID `{cnode.value}` in `span(...)` (available: {avail})",
                            "Align cue IDs with `03_audio/<scene_id>_audio_manifest.json`.",
                        )
        elif short == "mount_video_slot":
            cue_kw = _get_kwarg(node, "start_cue")
            if isinstance(cue_kw, ast.Constant) and isinstance(cue_kw.value, str):
                self.referenced_cues.add(cue_kw.value)
                if cue_kw.value not in self.manifest_cues:
                    avail = ", ".join(sorted(self.manifest_cues))
                    self._add(
                        "CTL009",
                        "ERROR",
                        cue_kw,
                        f"Unknown audio cue ID `{cue_kw.value}` in `mount_video_slot(...)` (available: {avail})",
                        "Align cue IDs with `03_audio/<scene_id>_audio_manifest.json`.",
                    )

    def _check_ctl010_call(self, node: ast.Call, short: str | None) -> None:
        if short not in TYPST_INK_FUNCS:
            return
        for arg in node.args:
            if (
                isinstance(arg, ast.Constant)
                and isinstance(arg.value, str)
                and PURE_BLACK_RE.search(arg.value)
            ):
                self._add(
                    "CTL010",
                    "ERROR",
                    arg,
                    f"Pure-black Typst ink (`#000000`/`black`) in `{short}(...)` gets flipped to `self.color` by `Typst.init_colors()`",
                    'Use `DARK_INK` (`"#010101"`) or `_C.INK` instead of `#000000`/`black`.',
                )
        color_kw = _get_kwarg(node, "color")
        if color_kw is not None and _is_pure_black_expr(color_kw):
            self._add(
                "CTL010",
                "ERROR",
                color_kw,
                f"Pure-black `color=` in `{short}(...)` gets flipped to `self.color` by `Typst.init_colors()`",
                'Use `DARK_INK` (`"#010101"`) or `_C.INK` instead of `#000000`/`BLACK`.',
            )
        cmap_kw = _get_kwarg(node, "color_map")
        if isinstance(cmap_kw, ast.Dict):
            for val in cmap_kw.values:
                if _is_pure_black_expr(val):
                    self._add(
                        "CTL010",
                        "ERROR",
                        val,
                        f"Pure-black `color_map` entry in `{short}(...)` gets flipped to `self.color` by `Typst.init_colors()`",
                        'Use `DARK_INK` (`"#010101"`) or `_C.INK` instead of `#000000`/`BLACK`.',
                    )

    def _check_ctl011_call(self, node: ast.Call, short: str | None) -> None:
        if short in FRAGILE_PRIMITIVES:
            self._add(
                "CTL011",
                "WARNING",
                node,
                f"Fragile native primitive `{short}(...)` has known Cairo/Pango layout limitations",
                "Prefer `ProseText`/`SafeTypstProse` or build-time `AnchorOverlayCard` templates.",
            )
        elif short == "DiGraph":
            edge_cfg = _get_kwarg(node, "edge_config")
            if _dict_has_key(edge_cfg, "path_arc"):
                self._add(
                    "CTL011",
                    "WARNING",
                    node,
                    "`DiGraph(..., edge_config={'path_arc': ...})` triggers a v0.22.1 reset bug",
                    "Use `d2_diagram` via `render_assets.py` or explicit `CurvedArrow`.",
                )

    def _check_ctl012_call(self, node: ast.Call, short: str | None) -> None:
        if self.assets_data is None:
            return
        if short in ("load_card", "load_editorial_frame", "load_diorama", "mount_video_slot"):
            arg0 = node.args[0] if node.args else _get_kwarg(node, "asset_id")
            if (
                isinstance(arg0, ast.Constant)
                and isinstance(arg0.value, str)
                and arg0.value not in self.assets_data
            ):
                avail = ", ".join(sorted(self.assets_data)) or "<none>"
                self._add(
                    "CTL012",
                    "ERROR",
                    arg0,
                    f"Unknown asset_id `{arg0.value}` in `{short}(...)` (available: {avail})",
                    "Run `render_assets.py` or match `asset_id` in `assets/asset_index.json`.",
                )
            return

        if not isinstance(node.func, ast.Attribute):
            return
        method = node.func.attr
        if method not in ANCHOR_METHODS and method not in ROUTE_METHODS:
            return
        asset_id = self._resolve_card_asset_id(node.func.value)
        if asset_id is None or asset_id not in self.assets_data:
            return

        if method in ANCHOR_METHODS:
            known_anchors = self.assets_data[asset_id]["anchors"]
            arg0 = (
                node.args[0]
                if node.args
                else _get_kwarg(node, "name") or _get_kwarg(node, "anchor_name")
            )
            if arg0 is None:
                return
            items = list(arg0.elts) if isinstance(arg0, (ast.List, ast.Tuple)) else [arg0]
            for item in items:
                if (
                    isinstance(item, ast.Constant)
                    and isinstance(item.value, str)
                    and item.value not in known_anchors
                ):
                    avail = ", ".join(sorted(known_anchors)) or "<none>"
                    self._add(
                        "CTL012",
                        "ERROR",
                        item,
                        f"Unknown anchor `{item.value}` on asset `{asset_id}` in `.{method}(...)` (available: {avail})",
                        "Use an anchor key present in `<asset_id>.anchors.json`.",
                    )
        elif method in ROUTE_METHODS:
            known_routes = self.assets_data[asset_id]["routes"]
            arg0 = node.args[0] if node.args else _get_kwarg(node, "edge_id")
            if (
                isinstance(arg0, ast.Constant)
                and isinstance(arg0.value, str)
                and arg0.value not in known_routes
            ):
                avail = ", ".join(sorted(known_routes)) or "<none>"
                self._add(
                    "CTL012",
                    "ERROR",
                    arg0,
                    f"Unknown route `{arg0.value}` on asset `{asset_id}` in `.{method}(...)` (available: {avail})",
                    "Use a route key present in `<asset_id>.anchors.json`.",
                )

    def _check_ctl013_call(self, node: ast.Call, short: str | None) -> None:
        if isinstance(node.func, ast.Attribute) and node.func.attr == "route_mobject":
            self.has_route_mobject = True
        if short == "MoveAlongPath":
            mob_arg = node.args[0] if len(node.args) >= 1 else _get_kwarg(node, "mobject")
            path_arg = node.args[1] if len(node.args) >= 2 else _get_kwarg(node, "path")
            if mob_arg is not None and self._is_route_mobject_expr(path_arg):
                mkey = self._binding_key(mob_arg)
                if mkey is not None:
                    self.move_along_route_dots.add(mkey)
        elif short == "TracedPath":
            fn_arg = node.args[0] if node.args else _get_kwarg(node, "traced_point_func")
            dot_key: str | None = None
            if isinstance(fn_arg, ast.Attribute):
                dot_key = self._binding_key(fn_arg.value)
            elif fn_arg is not None:
                dot_key = self._binding_key(fn_arg)
            self.traced_path_calls.append((node, dot_key))

    def _check_ctl014_call(self, node: ast.Call, short: str | None) -> None:
        if short is None:
            return
        candidate_args: list[ast.AST] = []
        if short in CMU_DEFAULT_TEXT_FUNCS:
            font_kw = _get_kwarg(node, "font")
            is_cmu = False
            if font_kw is None:
                is_cmu = True
            elif (flag := _is_cmu_font_value(font_kw)) is not None:
                is_cmu = flag
            elif isinstance(font_kw, ast.Name) and font_kw.id in self._current_fn_param_defaults:
                is_cmu = _is_cmu_font_value(self._current_fn_param_defaults[font_kw.id]) is True
            if is_cmu:
                candidate_args = _extract_cmu_text_args_for_builtin(node, short)
        elif short in CMU_EXPLICIT_TEXT_FUNCS:
            font_kw = _get_kwarg(node, "font")
            if _is_cmu_font_value(font_kw) is True:
                candidate_args = _extract_cmu_text_args_for_builtin(node, short)
        elif short in self.func_cmu_text_params:
            font_kw = _get_kwarg(node, self.func_font_kw.get(short, "font"))
            if _is_cmu_font_value(font_kw) is not False:
                candidate_args = _extract_call_args_by_spec(node, self.func_cmu_text_params[short])
        elif short in self.func_text_params and short in self.func_font_kw:
            font_kw = _get_kwarg(node, self.func_font_kw[short])
            if _is_cmu_font_value(font_kw) is True:
                candidate_args = _extract_call_args_by_spec(node, self.func_text_params[short])

        for arg_node in candidate_args:
            for text in _iter_string_literals(arg_node, self.str_vars):
                m = GREEK_UNICODE_RE.search(text)
                if m:
                    self._add(
                        "CTL014",
                        "ERROR",
                        arg_node,
                        f"Greek Unicode glyph `{m.group(0)}` in CMU Serif `{short}(...)` renders as a malformed upright text glyph",
                        'Spell out Greek names ("Kappa", "Alpha") in CMU Serif, or use `Formula(...)` / `ProseText(..., font="Inter")`.',
                    )
                    break

    def _check_ctl015_call(self, node: ast.Call, short: str | None) -> None:
        if short != "Indicate":
            return
        target = node.args[0] if node.args else _get_kwarg(node, "mobject")
        if target is None:
            return
        cls = self._classify_filled_expr(target)
        if cls is not None and cls[0] in ("shape", "vgroup", "spotlight"):
            self._add(
                "CTL015",
                "ERROR",
                node,
                "`Indicate(...)` on a filled container washes out the dark-glass background and interior text",
                "Use border-only `Circumscribe(..., fade_out=True)` on filled cards/pills/boxes; reserve `Indicate(...)` for text, formulas, or unfilled strokes.",
            )

    def _check_ctl016_call(self, node: ast.Call, short: str | None) -> None:
        if short is None:
            return
        candidate_args = _extract_text_args_for_builtin(node, short)
        if not candidate_args and short in self.func_text_params:
            candidate_args = _extract_call_args_by_spec(node, self.func_text_params[short])
        if not candidate_args:
            return

        for arg_node in candidate_args:
            for text in _iter_string_literals(arg_node, self.str_vars):
                m = CTL016_LEAK_RE.search(text)
                if m:
                    self._add(
                        "CTL016",
                        "ERROR",
                        arg_node,
                        f"Standalone visual leak `{m.group(0)}` in `{short}(...)` breaks YouTube self-containment (Rule L11)",
                        "Remove textbook/handout/chapter/figure/page/further-reading banners from on-screen visuals; keep attribution in the YouTube description.",
                    )
                    break

    def _resolve_zone_name(self, node: ast.AST | None) -> str | None:
        if node is None:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value.strip()
        return _short_call_name(node)

    def _check_ctl017_call(self, node: ast.Call, short: str | None) -> None:
        if short is None:
            return

        if short == "begin_beat":
            self.begin_beat_calls += 1
        elif short in CTL017_BOXED_CARD_CLASSES:
            self.boxed_card_calls.append(node)
        elif short == "swap_header":
            self.swap_header_calls.append(node)
        elif short in CTL017_MORPH_OR_UPDATER_FUNCS:
            self.morph_or_updater_count += 1
        elif short == "FadeOut":
            self.fade_out_count += 1

        # CTL017(a): Double-bezel guard on mount_video_slot
        if short == "mount_video_slot":
            arg0 = node.args[0] if node.args else _get_kwarg(node, "asset_id")
            asset_id: str | None = None
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                asset_id = arg0.value
            elif arg0 is not None:
                lits = _iter_string_literals(arg0, self.str_vars)
                if len(lits) == 1:
                    asset_id = lits[0]

            bezel_kw = _get_kwarg(node, "bezel")
            bezel_is_false = isinstance(bezel_kw, ast.Constant) and bezel_kw.value is False
            zone_name = self._resolve_zone_name(_get_kwarg(node, "zone"))
            is_full_bleed = zone_name == "FULL_BLEED"

            meta = self.asset_meta.get(asset_id or "", {})
            template = str(meta.get("template") or "")
            producer = str(meta.get("producer") or "")
            width_px = int(meta.get("width_px") or 0)

            is_act_stinger = bool(
                (asset_id and CTL017_ACT_STINGER_RE.search(asset_id))
                or template.lower().startswith("act_stinger")
            )
            is_1920_html_motion = producer == "html_motion" and width_px >= 1920

            if (is_act_stinger or is_1920_html_motion or is_full_bleed) and not bezel_is_false:
                reason = (
                    "zone=FULL_BLEED"
                    if is_full_bleed
                    else (
                        f"act_stinger asset `{asset_id}`"
                        if is_act_stinger
                        else f"1920px html_motion clip `{asset_id}`"
                    )
                )
                self._add(
                    "CTL017",
                    "ERROR",
                    node,
                    f"`mount_video_slot(...)` on {reason} requires explicit `bezel=False` to avoid double-bezel framing",
                    "Pass `bezel=False, zone=FULL_BLEED` on full-bleed stingers and 1920px html_motion slots.",
                )
            return

        # CTL017(b): Multi-layer editorial plate caged in LEFT_ZONE/RIGHT_ZONE via load_editorial_frame
        if short == "load_editorial_frame":
            arg0 = node.args[0] if node.args else _get_kwarg(node, "asset_id")
            asset_id = (
                arg0.value
                if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str)
                else None
            )
            zone_name = self._resolve_zone_name(_get_kwarg(node, "zone"))
            if zone_name in CTL017_SIDE_ZONES:
                assigned_key = self._assigned_call_target.get(id(node))
                if assigned_key is not None:
                    self.editorial_side_zone_vars[assigned_key] = node
                layer_count = int(self.asset_meta.get(asset_id or "", {}).get("layer_count") or 0)
                if layer_count >= 2:
                    self.ctl017b_reported_calls.add(id(node))
                    self._add(
                        "CTL017",
                        "ERROR",
                        node,
                        f"`load_editorial_frame({asset_id!r}, zone={zone_name})` cages a multi-layer ({layer_count}-layer) plate inside a side bezel",
                        "Mount multi-layer editorial plates full-bleed via `self.load_diorama(...)` / `ParallaxDiorama`.",
                    )
            return

        if isinstance(node.func, ast.Attribute) and node.func.attr == "overlay_layer":
            recv_key = self._binding_key(node.func.value)
            if recv_key is not None and recv_key in self.editorial_side_zone_vars:
                origin_call = self.editorial_side_zone_vars[recv_key]
                if id(origin_call) not in self.ctl017b_reported_calls:
                    self.ctl017b_reported_calls.add(id(origin_call))
                    self._add(
                        "CTL017",
                        "ERROR",
                        origin_call,
                        f"Multi-layer plate `{recv_key}` (`.overlay_layer(...)`) mounted via `load_editorial_frame(..., zone=LEFT_ZONE/RIGHT_ZONE)`",
                        "Use unboxed full-bleed `self.load_diorama(...)` / `ParallaxDiorama` instead of caging multi-layer plates in side zones.",
                    )

    def _check_ctl018_call(self, node: ast.Call, short: str | None, dotted: str) -> None:
        if short is None:
            return

        # Beat boundary resets per-beat math flag (does NOT stop unstopped drift/camera updaters)
        if short in BEAT_METHODS:
            self.math_active_in_beat = False

        # Record plate instantiations for CTL018(b)
        if short in ("ParallaxDiorama", "load_diorama", "load_editorial_frame"):
            assigned_key = self._assigned_call_target.get(id(node))
            arg0 = node.args[0] if node.args else _get_kwarg(node, "asset_id")
            asset_id = (
                arg0.value
                if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str)
                else None
            )
            layer_count = int(self.asset_meta.get(asset_id or "", {}).get("layer_count") or 0)
            is_diorama_or_multi = short in ("ParallaxDiorama", "load_diorama") or layer_count >= 2
            self.plate_records.append((node, assigned_key, is_diorama_or_multi, asset_id))

        # Track motion calls for CTL018(b)
        if short in CTL018_SCENE_CAMERA_MOVE_METHODS:
            recv = node.func.value if isinstance(node.func, ast.Attribute) else None
            if recv is None or (isinstance(recv, ast.Name) and recv.id == "self"):
                self.scene_has_camera_push = True
                self.scene_has_any_plate_motion = True

        if isinstance(node.func, ast.Attribute) and node.func.attr in CTL018_PLATE_MOTION_METHODS:
            self.scene_has_any_plate_motion = True
            recv_key = self._binding_key(node.func.value)
            if recv_key is not None:
                self.plate_motion_vars.add(recv_key)
            elif isinstance(node.func.value, ast.Call):
                self.chained_plate_motion_calls.add(id(node.func.value))

        # CTL018(a): Micro-drift & camera-frame updater scope guard (NEVER during math beats)
        if isinstance(node.func, ast.Attribute) and node.func.attr == "start_micro_drift":
            recv_key = self._binding_key(node.func.value) or "<drift>"
            self.active_micro_drift[recv_key] = node
            if self.math_active_in_beat:
                self._add(
                    "CTL018",
                    "ERROR",
                    node,
                    "`start_micro_drift()` started during a math/axes beat risks Cairo subpixel shimmer on equations",
                    "Restrict `start_micro_drift()` strictly to diorama beats and call `.stop_micro_drift()` before math.",
                )
            return

        if isinstance(node.func, ast.Attribute) and node.func.attr == "stop_micro_drift":
            recv_key = self._binding_key(node.func.value)
            if recv_key is not None:
                self.active_micro_drift.pop(recv_key, None)
            else:
                self.active_micro_drift.clear()
            return

        if isinstance(node.func, ast.Attribute) and node.func.attr == "add_updater":
            if dotted.endswith("camera.frame.add_updater"):
                self.active_camera_updater = node
                if self.math_active_in_beat:
                    self._add(
                        "CTL018",
                        "ERROR",
                        node,
                        "Continuous `camera.frame.add_updater(...)` active during a math/axes beat",
                        "Remove camera-frame continuous updaters before rendering `Formula`/`MathTypst`/`SafeAxes`.",
                    )
            return

        if isinstance(node.func, ast.Attribute) and node.func.attr in (
            "clear_updaters",
            "remove_updater",
        ):
            if dotted.endswith(("camera.frame.clear_updaters", "camera.frame.remove_updater")):
                self.active_camera_updater = None
            else:
                recv_key = self._binding_key(node.func.value)
                if recv_key is not None:
                    self.active_micro_drift.pop(recv_key, None)
            return

        if short in CTL018_MATH_CALLS:
            self.math_active_in_beat = True
            if self.active_micro_drift:
                self._add(
                    "CTL018",
                    "ERROR",
                    node,
                    f"`{short}(...)` invoked while `start_micro_drift()` is still active (missing `.stop_micro_drift()`)",
                    "Call `.stop_micro_drift()` on the diorama before any `Formula`/`MathTypst`/`morph_formula`/`SafeAxes` beat.",
                )
            if self.active_camera_updater is not None:
                self._add(
                    "CTL018",
                    "ERROR",
                    node,
                    f"`{short}(...)` invoked while continuous `camera.frame.add_updater(...)` is active",
                    "Call `self.camera.frame.clear_updaters()` before math derivation beats.",
                )

    def _check_ctl019_call(self, node: ast.Call, short: str | None, dotted: str) -> None:
        if short is None:
            return

        if short == "HeaderBar":
            pin_kw = _get_kwarg(node, "hud_pinned")
            if isinstance(pin_kw, ast.Constant) and pin_kw.value is False:
                assigned_key = self._assigned_call_target.get(id(node))
                self.unpinned_headers.add(assigned_key or "<headerbar_unpinned>")
            return

        if short == "swap_header":
            pin_kw = _get_kwarg(node, "hud_pinned")
            assigned_key = self._assigned_call_target.get(id(node))
            if isinstance(pin_kw, ast.Constant) and pin_kw.value is False:
                self.unpinned_headers.add("<swap_header>")
                if assigned_key is not None:
                    self.unpinned_headers.add(assigned_key)
                    self.swap_header_unpinned_var = assigned_key
            else:
                # Swapping to a pinned header replaces the prior swap_header
                self.unpinned_headers.discard("<swap_header>")
                if self.swap_header_unpinned_var is not None:
                    self.unpinned_headers.discard(self.swap_header_unpinned_var)
                    self.swap_header_unpinned_var = None
            return

        if short == "hide_header":
            self.unpinned_headers.clear()
            self.swap_header_unpinned_var = None
            return

        if short in ("FadeOut", "exit_mob", "remove"):
            targets: list[ast.AST] = list(node.args)
            if (mob_kw := _get_kwarg(node, "mobject")) is not None:
                targets.append(mob_kw)
            for tgt in targets:
                tkey = self._binding_key(tgt)
                if tkey is not None and tkey in self.unpinned_headers:
                    self.unpinned_headers.discard(tkey)
                    if tkey == self.swap_header_unpinned_var:
                        self.unpinned_headers.discard("<swap_header>")
                        self.swap_header_unpinned_var = None
            return

        is_zoom_call = short in CTL019_ZOOM_METHODS
        is_frame_width_zoom = (
            isinstance(node.func, ast.Attribute)
            and "camera.frame.animate" in dotted
            and (
                (node.func.attr == "set" and _get_kwarg(node, "width") is not None)
                or node.func.attr == "set_width"
            )
        )
        if (is_zoom_call or is_frame_width_zoom) and self.unpinned_headers:
            zoom_label = f"{dotted}(...)" if dotted else f"{short}(...)"
            self._add(
                "CTL019",
                "ERROR",
                node,
                f"Camera zoom `{zoom_label}` while unpinned `HeaderBar(..., hud_pinned=False)` is active risks clipping header outside SAFE_FRAME",
                "Keep default `hud_pinned=True` on `HeaderBar`/`swap_header`, or call `self.hide_header()` / `FadeOut(header)` before zooming.",
            )

    def _check_ctl020_call(self, node: ast.Call, short: str | None) -> None:
        if short is None:
            return
        is_target_func = short in CTL020_TEXT_FUNCS
        is_target_method = (
            isinstance(node.func, ast.Attribute) and node.func.attr in CTL020_TEXT_METHODS
        )
        if not (is_target_func or is_target_method):
            return

        candidate_args = _extract_text_args_for_builtin(node, short)
        for arg_node in candidate_args:
            for text in _iter_string_literals(arg_node, self.str_vars):
                m = CTL020_ASCII_OP_RE.search(text)
                if m:
                    self._add(
                        "CTL020",
                        "ERROR",
                        arg_node,
                        f"Raw ASCII comparison/arrow token `{m.group(0)}` in display text `{short}(...)` renders poorly in prose typography",
                        'Replace with Unicode `≤`, `≥`, `≠`, `→`, `←`, `↔`, `⇒` (`font="Inter"` or `Formula(...)`).',
                    )
                    break

    def _resolve_ctl021_canonical(self, dotted: str) -> str:
        if not dotted:
            return ""
        parts = dotted.split(".")
        head = parts[0]
        if head in self.ctl021_import_aliases:
            mapped = self.ctl021_import_aliases[head]
            return ".".join([mapped, *parts[1:]]) if len(parts) > 1 else mapped
        return dotted

    def _expr_targets_experiment_json(self, node: ast.AST | None) -> bool:
        if node is None:
            return False
        fragments: list[str] = []
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                fragments.append(sub.value)
            elif isinstance(sub, (ast.Name, ast.Attribute)):
                key = _static_binding_key(sub)
                if key is not None and key in self.str_vars:
                    fragments.extend(self.str_vars[key])
        if any(CTL021_EXP_JSON_RE.search(frag) for frag in fragments):
            return True
        has_exp_dir = any(
            frag.strip("/\\").lower() == "experiments"
            or "/experiments" in frag.replace("\\", "/").lower()
            for frag in fragments
        )
        has_json_leaf = any(frag.strip().lower().endswith(".json") for frag in fragments)
        return has_exp_dir and has_json_leaf

    def _check_ctl021_call(self, node: ast.Call, short: str | None, dotted: str) -> None:
        # Track active lexical beat for mount_video_slot(..., strip_audio=False)
        if short == "begin_beat":
            arg0 = node.args[0] if node.args else _get_kwarg(node, "beat_id")
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                self.current_beat_id = arg0.value
            else:
                self.current_beat_id = "<dynamic_beat>"
        elif short == "finish_beat":
            self.current_beat_id = None

        # (f) Isometric metric-depth warp ceiling: abs(depth_parallax_px) <= 6
        dp_kw = _get_kwarg(node, "depth_parallax_px")
        if dp_kw is not None:
            dp_num = _numeric_const(dp_kw, self.num_vars)
            if dp_num is not None and abs(dp_num) > CTL021_DEPTH_PARALLAX_MAX_PX + 1e-9:
                self._add(
                    "CTL021",
                    "ERROR",
                    dp_kw,
                    f"`depth_parallax_px={dp_num:g}` exceeds +/-{int(CTL021_DEPTH_PARALLAX_MAX_PX)}px isometric metric-depth warp ceiling",
                    "Keep `abs(depth_parallax_px) <= 6` or use multi-layer `ParallaxDiorama` for camera pans.",
                )

        canonical = self._resolve_ctl021_canonical(dotted)
        candidates = (canonical, dotted) if canonical and canonical != dotted else (dotted,)

        # (a) Live network / AI API client calls
        for cand in candidates:
            if not cand:
                continue
            if cand in CTL021_LIVE_API_EXACT or cand.startswith(CTL021_LIVE_API_PREFIXES):
                self._add(
                    "CTL021",
                    "ERROR",
                    node,
                    f"Read-only scene guard: live API/network call `{dotted or cand}(...)` forbidden inside `scene.py`",
                    CTL021_STAGE2B_HINT,
                )
                return

        # (b) Subprocess execution (subprocess.run / Popen / call / check_output)
        for cand in candidates:
            if cand.startswith("subprocess.") and cand.split(".")[-1] in CTL021_SUBPROCESS_FUNCS:
                self._add(
                    "CTL021",
                    "ERROR",
                    node,
                    f"Read-only scene guard: subprocess call `{dotted or cand}(...)` forbidden inside `scene.py`",
                    CTL021_STAGE2B_HINT,
                )
                return

        # (c) File writes (.write_text / .write_bytes / writable open)
        if isinstance(node.func, ast.Attribute) and node.func.attr in CTL021_WRITE_METHODS:
            self._add(
                "CTL021",
                "ERROR",
                node,
                f"Read-only scene guard: file write `.{node.func.attr}(...)` forbidden inside `scene.py`",
                CTL021_STAGE2B_HINT,
            )
            return

        is_builtin_open = short == "open" and isinstance(node.func, ast.Name)
        is_method_open = isinstance(node.func, ast.Attribute) and node.func.attr == "open"
        if is_builtin_open or is_method_open:
            mode_node = (
                (node.args[1] if len(node.args) >= 2 else _get_kwarg(node, "mode"))
                if is_builtin_open
                else (node.args[0] if len(node.args) >= 1 else _get_kwarg(node, "mode"))
            )
            is_write_mode = (
                isinstance(mode_node, ast.Constant)
                and isinstance(mode_node.value, str)
                and any(ch in mode_node.value for ch in ("w", "a", "x", "+"))
            )
            if is_write_mode:
                assert isinstance(mode_node, ast.Constant)
                self._add(
                    "CTL021",
                    "ERROR",
                    node,
                    f"Read-only scene guard: writable `open(..., {mode_node.value!r})` forbidden inside `scene.py`",
                    CTL021_STAGE2B_HINT,
                )
                return
            # (d) Direct raw open() of experiments/*.json bypassing self.load_experiment()
            target_expr = (
                (node.args[0] if node.args else _get_kwarg(node, "file"))
                if is_builtin_open
                else node.func.value
            )
            if self._expr_targets_experiment_json(target_expr):
                self._add(
                    "CTL021",
                    "ERROR",
                    node,
                    "Direct file read of frozen experiment JSON bypasses SHA-256 verification and DAG tracking",
                    "Use `self.load_experiment(exp_id)` so `artifact_sha256` is verified and `experiment_refs.json` is recorded.",
                )
                return

        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in CTL021_READ_METHODS
            and self._expr_targets_experiment_json(node.func.value)
        ):
            self._add(
                "CTL021",
                "ERROR",
                node,
                f"Direct `.{node.func.attr}()` read of frozen experiment JSON bypasses SHA-256 verification and DAG tracking",
                "Use `self.load_experiment(exp_id)` so `artifact_sha256` is verified and `experiment_refs.json` is recorded.",
            )
            return

        # (e) Unseeded RNG calls (random.* / np.random.rand* / unseeded default_rng())
        for cand in candidates:
            if not cand:
                continue
            if cand.startswith("random.") and cand.split(".")[-1] in CTL021_UNSEEDED_RANDOM_FUNCS:
                self._add(
                    "CTL021",
                    "ERROR",
                    node,
                    f"Unseeded RNG call `{dotted or cand}(...)` breaks deterministic scene renders",
                    "Use explicit seeded `np.random.default_rng(42)` or compute stochastic data in Stage 2b (`run_experiments.py`) and read via `self.load_experiment(exp_id)`.",
                )
                return
            if cand.startswith(("numpy.random.", "np.random.")):
                fn_name = cand.split(".")[-1]
                if fn_name in CTL021_UNSEEDED_NP_RANDOM_FUNCS:
                    self._add(
                        "CTL021",
                        "ERROR",
                        node,
                        f"Unseeded NumPy RNG call `{dotted or cand}(...)` breaks deterministic scene renders",
                        "Use explicit seeded `np.random.default_rng(42)` or read frozen Stage 2b data via `self.load_experiment(exp_id)`.",
                    )
                    return
                if fn_name == "default_rng":
                    seed_arg = node.args[0] if node.args else _get_kwarg(node, "seed")
                    if seed_arg is None or (
                        isinstance(seed_arg, ast.Constant) and seed_arg.value is None
                    ):
                        self._add(
                            "CTL021",
                            "ERROR",
                            node,
                            "Unseeded `np.random.default_rng()` without an explicit integer seed breaks deterministic renders",
                            "Pass a fixed constant integer seed like `np.random.default_rng(42)`.",
                        )
                        return

        # (g) mount_video_slot(..., strip_audio=False) overlap with spoken narration
        if short == "mount_video_slot":
            strip_kw = _get_kwarg(node, "strip_audio")
            if isinstance(strip_kw, ast.Constant) and strip_kw.value is False:
                start_s_kw = _get_kwarg(node, "start_s")
                start_cue_kw = _get_kwarg(node, "start_cue")
                dur_kw = _get_kwarg(node, "duration_s")
                t0: float | None = None
                if (
                    isinstance(start_cue_kw, ast.Constant)
                    and isinstance(start_cue_kw.value, str)
                    and start_cue_kw.value in self.manifest_cue_times
                ):
                    t0 = self.manifest_cue_times[start_cue_kw.value]
                elif start_s_kw is not None:
                    t0 = _numeric_const(start_s_kw, self.num_vars)
                dur = _numeric_const(dur_kw, self.num_vars)

                if t0 is not None and dur is not None and self.manifest_speech_intervals:
                    t1 = t0 + max(0.0, dur)
                    for sp_start, sp_end, bid in self.manifest_speech_intervals:
                        if min(t1, sp_end) - max(t0, sp_start) > 1e-6:
                            self._add(
                                "CTL021",
                                "ERROR",
                                node,
                                f"`mount_video_slot(..., strip_audio=False)` interval [{t0:.2f}s, {t1:.2f}s] overlaps spoken narration in beat `{bid}` [{sp_start:.2f}s, {sp_end:.2f}s]",
                                "Keep default `strip_audio=True` during narrated beats; `strip_audio=False` is allowed ONLY in silent cold opens or stingers.",
                            )
                            return
                    return

                if self.current_beat_id is not None:
                    beat_info = self.manifest_beat_info.get(self.current_beat_id)
                    if beat_info is not None:
                        if beat_info.get("has_speech"):
                            self._add(
                                "CTL021",
                                "ERROR",
                                node,
                                f"`mount_video_slot(..., strip_audio=False)` called inside narrated beat `{self.current_beat_id}`",
                                "Keep default `strip_audio=True` during narrated beats; `strip_audio=False` is allowed ONLY in silent cold opens or stingers.",
                            )
                    else:
                        self._add(
                            "CTL021",
                            "WARNING",
                            node,
                            f"`mount_video_slot(..., strip_audio=False)` called inside beat `{self.current_beat_id}` without a verified silent audio manifest",
                            "Verify beat has 0.0s spoken narration (cold open / silent stinger) or keep default `strip_audio=True`.",
                        )

    def _check_ctl022_call(self, node: ast.Call, short: str | None) -> None:
        if self.theme_polarity != "light_paper":
            return

        # 22b: Explicit WHITE / #FFFFFF text/math on light_paper themes
        if short in CTL022_LIGHT_TEXT_CTORS:
            color_kw = _get_kwarg(node, "color")
            if color_kw is not None and _is_pure_white_expr(color_kw):
                self._add(
                    "CTL022",
                    "ERROR",
                    color_kw,
                    f"Explicit `color=WHITE`/`#FFFFFF` in `{short}(...)` is invisible on light_paper theme `{self.theme_id}`",
                    "Omit `color=` (defaults to `_C.INK`) or pass `_C.INK` / `_C.MUTED`.",
                )

        # 22c: Rotating a multiply-composited AnchorOverlayCard falls back from axis-aligned NumPy multiply
        if isinstance(node.func, ast.Attribute) and node.func.attr == "rotate":
            recv = node.func.value
            recv_key = self._binding_key(recv)
            if (recv_key is not None and recv_key in self.multiply_card_vars) or (
                self._is_multiply_card_expr(recv)
            ):
                self._add(
                    "CTL022",
                    "WARNING",
                    node,
                    "`.rotate(...)` on a `blend_mode='multiply'` `AnchorOverlayCard` falls back from the axis-aligned NumPy multiply blitter",
                    "Keep multiply-composited light-paper plates axis-aligned or pre-rotate during asset build.",
                )

    def finalize(self) -> None:
        if self.manifest_cues is not None:
            for cue in sorted(self.manifest_cues - self.referenced_cues):
                self.diagnostics.append(
                    LintDiagnostic(
                        rule_id="CTL009",
                        severity="WARNING",
                        line=1,
                        col=0,
                        message=f"Manifest audio cue `{cue}` is never referenced in scene.py",
                        hint="Sync visual events to cues via `self.timeline.wait_until(...)` or `span(...)`.",
                    )
                )

        route_dots = self.move_along_route_dots | self.route_dot_vars
        for call_node, dot_key in self.traced_path_calls:
            if self.has_route_mobject or (dot_key is not None and dot_key in route_dots):
                self._add(
                    "CTL013",
                    "ERROR",
                    call_node,
                    "`TracedPath(...)` chamfers 90° orthogonal D2 route corners at discrete frame steps",
                    "Use `route, dot, anim = card.trace_route(edge_id, ...)` from `lecture_kit` for exact 90° corners and pixel-locked arc-length dot sync.",
                )

        # CTL017(c): Boxed cards > 5/min (manifest duration) & swap_header > 1 per 2.5 beats
        if (
            self.total_scene_duration_s is not None
            and self.total_scene_duration_s > 0.0
            and self.boxed_card_calls
        ):
            duration_min = self.total_scene_duration_s / 60.0
            cards_per_min = len(self.boxed_card_calls) / duration_min
            if cards_per_min > 5.0 + 1e-9:
                self._add(
                    "CTL017",
                    "ERROR",
                    self.boxed_card_calls[-1],
                    f"Boxed card density is {cards_per_min:.1f}/min ({len(self.boxed_card_calls)} cards in {self.total_scene_duration_s:.1f}s > 5.0/min cap)",
                    "Replace stacked `GlassCard`/`MetricStatCard`/`CalloutBanner` walls with unboxed `ParallaxDiorama` callouts, visual morphs, or `WebScene`.",
                )

        beat_count = len(self.manifest_beats) if self.manifest_beats else self.begin_beat_calls
        if (
            beat_count > 0
            and len(self.swap_header_calls) >= 2
            and len(self.swap_header_calls) > (beat_count / 2.5) + 1e-9
        ):
            self._add(
                "CTL017",
                "ERROR",
                self.swap_header_calls[-1],
                f"`swap_header()` called {len(self.swap_header_calls)} times across {beat_count} beat(s) (exceeds 1 per 2.5 beats cap)",
                "Keep one persistent HUD `HeaderBar` across related beats or use `self.hide_header()` on full-bleed cinema shots.",
            )

        # CTL017(d): Advisory morph/updater hygiene (> 60s w/ 0 transforms OR FadeOut:morph > 12:1)
        emitted_ctl017d = False
        if (
            self.total_scene_duration_s is not None
            and self.total_scene_duration_s > 60.0
            and self.morph_or_updater_count == 0
        ):
            emitted_ctl017d = True
            self.diagnostics.append(
                LintDiagnostic(
                    rule_id="CTL017",
                    severity="WARNING",
                    line=1,
                    col=0,
                    message=f"Long Manim scene ({self.total_scene_duration_s:.1f}s > 60.0s) has 0 transforms/updaters",
                    hint="Use `ReplacementTransform`, `TransformMatchingShapes`, `morph_formula`, `always_redraw`, or `stage.handoff` for continuous visual threads.",
                )
            )
        if not emitted_ctl017d and (
            (
                self.morph_or_updater_count > 0
                and self.fade_out_count > 12 * self.morph_or_updater_count
            )
            or (self.morph_or_updater_count == 0 and self.fade_out_count > 12)
        ):
            ratio_desc = (
                f"{self.fade_out_count}:{self.morph_or_updater_count}"
                f" ({self.fade_out_count / self.morph_or_updater_count:.1f}:1)"
                if self.morph_or_updater_count > 0
                else f"{self.fade_out_count}:0"
            )
            self.diagnostics.append(
                LintDiagnostic(
                    rule_id="CTL017",
                    severity="WARNING",
                    line=1,
                    col=0,
                    message=f"`FadeOut`-to-morph ratio {ratio_desc} exceeds 12:1 cap",
                    hint="Replace full-stage `FadeOut` clears with object-permanence transforms (`stage.handoff`, `stage.dock`, `ReplacementTransform`, `morph_formula`).",
                )
            )

        # CTL018(b): Static diorama / long-scene editorial plate warning
        for call_node, var_key, is_diorama_or_multi, asset_id in self.plate_records:
            if is_diorama_or_multi:
                subject = True
            elif self.total_scene_duration_s is not None:
                subject = self.total_scene_duration_s >= 15.0
            else:
                subject = beat_count >= 2
            if not subject:
                continue

            is_animated = (
                id(call_node) in self.chained_plate_motion_calls
                or (var_key is not None and var_key in self.plate_motion_vars)
                or self.scene_has_camera_push
                or (var_key is None and self.scene_has_any_plate_motion)
            )
            if not is_animated:
                label = f"`{asset_id}`" if asset_id else "plate"
                self._add(
                    "CTL018",
                    "WARNING",
                    call_node,
                    f"Static {label} has zero camera moves (`dolly_to`/`pan_to`/`camera_push`), zero `reveal_layer`/`overlay_layer`, and zero `start_micro_drift()`",
                    "Choreograph diorama/editorial plates with `dolly_to()`, `pan_to()`, `reveal_layer()`, `camera_push()`, or bounded `start_micro_drift()`.",
                )


# ---------------------------------------------------------------------------
# Public Linting Functions
# ---------------------------------------------------------------------------


def lint_source(
    source: str,
    *,
    path: str | Path = "<memory>",
    audio_manifest: str | Path | None = None,
    math_engine: str | None = None,
    theme_id: str | None = None,
) -> LintReport:
    """Lint Python scene source text against AST rules ``CTL001``–``CTL022``."""
    resolved_engine = math_engine or os.environ.get("CTL_MATH_ENGINE", "typst")
    report = LintReport(path=str(path), math_engine=resolved_engine)
    try:
        tree = ast.parse(source, filename=str(path))
    except (SyntaxError, ValueError) as exc:
        if isinstance(exc, SyntaxError):
            report.syntax_error = f"SyntaxError at line {exc.lineno}: {exc.msg}"
        else:
            report.syntax_error = f"ValueError: {exc}"
        return report

    scene_path = Path(path) if str(path) != "<memory>" else None
    manifest_path = Path(audio_manifest) if audio_manifest is not None else None
    manifest_data, assets_data = _resolve_scene_context(scene_path, manifest_path)
    asset_meta = _resolve_scene_asset_meta(scene_path)
    resolved_theme_id, resolved_polarity, theme_err = _resolve_scene_theme_polarity(
        scene_path,
        theme_id=theme_id,
    )

    visitor = _SceneLinter(
        source,
        math_engine=resolved_engine,
        manifest_data=manifest_data,
        assets_data=assets_data,
        asset_meta=asset_meta,
        theme_id=resolved_theme_id,
        theme_polarity=resolved_polarity,
    )
    if theme_err is not None:
        visitor.diagnostics.append(
            LintDiagnostic(
                rule_id="CTL022",
                severity="ERROR",
                line=1,
                col=0,
                message=theme_err,
                hint="Configure one of the 3 V6 themes (`warm_chalkboard`, `engineering_vellum`, `editorial_broadsheet`).",
            )
        )
    visitor.preanalyze(tree)
    visitor.visit(tree)
    visitor.finalize()
    report.diagnostics = sorted(
        visitor.diagnostics,
        key=lambda d: (0 if d.severity == "ERROR" else 1, d.line, d.col, d.rule_id),
    )
    return report


def lint_file(
    path: str | Path,
    *,
    audio_manifest: str | Path | None = None,
    math_engine: str | None = None,
    theme_id: str | None = None,
) -> LintReport:
    """Read and lint a ``scene.py`` file."""
    target = Path(path)
    source = target.read_text(encoding="utf-8")
    return lint_source(
        source,
        path=target,
        audio_manifest=audio_manifest,
        math_engine=math_engine,
        theme_id=theme_id,
    )


# ---------------------------------------------------------------------------
# Antigravity PostToolUse Hook Handler (`--hook`)
# ---------------------------------------------------------------------------


def _load_lint_web_scene_module() -> Any:
    """Load sibling ``lint_web_scene.py`` via stdlib ``importlib.util`` (zero non-stdlib imports)."""
    existing = sys.modules.get("lint_web_scene")
    if existing is not None:
        return existing
    web_linter_path = Path(__file__).resolve().with_name("lint_web_scene.py")
    if not web_linter_path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("lint_web_scene", web_linter_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["lint_web_scene"] = mod
    spec.loader.exec_module(mod)
    return mod


def _extract_hook_target_path(payload: dict[str, Any]) -> tuple[Path | None, str]:
    """Extract and resolve target path from Antigravity PostToolUse protojson.

    Resolves relative paths strictly against ``payload["cwd"]`` (never ``os.getcwd()``).
    """
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return None, ""
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return None, ""

    raw_path: str | None = None
    for key in HOOK_PATH_KEYS:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            raw_path = val.strip()
            break
    if not raw_path:
        return None, ""

    norm_raw = raw_path.replace("\\", "/")
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate, candidate.as_posix()

    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        resolved = (Path(cwd) / candidate).resolve()
        return resolved, resolved.as_posix()
    return None, norm_raw


def handle_hook_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Process one Antigravity ``PostToolUse`` stdin JSON payload.

    Matches both ``04_scenes/<scene_id>/scene.py`` (`CTL001`–`CTL022`) and
    ``04_scenes/<scene_id>/scene.html`` (`WCTL001`–`WCTL008` via sibling ``lint_web_scene.py``).
    Returns ``{}`` on fast-exit, non-scene files, or ``error_count == 0``, and
    returns ``{"overwriteResult": "..."}`` (single key only) when ``error_count >= 1``.
    """
    if not isinstance(payload, dict):
        return {}
    if payload.get("error"):
        return {}

    resolved_path, norm_path = _extract_hook_target_path(payload)
    if resolved_path is None:
        return {}
    is_py_scene = bool(SCENE_PATH_RE.search(norm_path))
    is_web_scene = bool(WEB_SCENE_PATH_RE.search(norm_path))
    if not (is_py_scene or is_web_scene):
        return {}
    if not resolved_path.is_file():
        return {}

    linter_tag = "lint_scene.py"
    try:
        if is_web_scene:
            web_mod = _load_lint_web_scene_module()
            if web_mod is None:
                return {}
            report = web_mod.lint_web_file(resolved_path)
            linter_tag = "lint_web_scene.py"
        else:
            report = lint_file(resolved_path)
    except (OSError, UnicodeDecodeError):
        return {}
    if report.error_count == 0:
        return {}

    # Format concise display path relative to cwd if possible
    display_path = norm_path
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        try:
            display_path = resolved_path.relative_to(Path(cwd).resolve()).as_posix()
        except ValueError:
            pass

    lines: list[str] = [f"Saved {display_path}.", ""]
    if report.syntax_error:
        lines.append(f"[{linter_tag}] SYNTAX ERROR — fix before rendering:")
        lines.append(f"- {report.syntax_error}")
    else:
        err_word = "ERROR" if report.error_count == 1 else "ERRORS"
        warn_suffix = (
            f", {report.warning_count} WARNING{'S' if report.warning_count != 1 else ''}"
            if report.warning_count
            else ""
        )
        lines.append(
            f"[{linter_tag}] {report.error_count} {err_word}{warn_suffix} — fix before rendering:"
        )
        for diag in report.diagnostics:
            prefix = "[WARN] " if diag.severity == "WARNING" else ""
            lines.append(f"- L{diag.line} {prefix}[{diag.rule_id}] {diag.message} -> {diag.hint}")

    return {"overwriteResult": "\n".join(lines)}


def run_hook() -> int:
    """Read stdin protojson, emit strict PostToolUse JSON to stdout, fail-open exit 0."""
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            print("{}")
            return 0
        payload = json.loads(raw)
        result = handle_hook_payload(payload)
        print(json.dumps(result, ensure_ascii=False))
    except Exception:  # noqa: BLE001  # Antigravity PostToolUse hooks must always fail open
        print("{}")
    return 0


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lint_scene.py",
        description="Stdlib-only AST linter for ManimCE v0.22.1 lecture scenes (CTL001-CTL022).",
    )
    parser.add_argument(
        "scene_path",
        nargs="?",
        type=Path,
        help="Path to 04_scenes/<scene_id>/scene.py (omitted in --hook mode).",
    )
    parser.add_argument(
        "--hook",
        action="store_true",
        help="Run in Antigravity PostToolUse protojson hook mode (reads stdin, exits 0).",
    )
    parser.add_argument(
        "--audio-manifest",
        type=Path,
        default=None,
        help="Optional explicit path to 03_audio/<scene_id>_audio_manifest.json.",
    )
    parser.add_argument(
        "--math-engine",
        choices=("typst", "latex"),
        default=None,
        help="Math engine mode (default: CTL_MATH_ENGINE env or 'typst').",
    )
    parser.add_argument(
        "--theme",
        default=None,
        help=(
            "Optional V6 theme override (warm_chalkboard, engineering_vellum, editorial_broadsheet)."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON lint report on stdout.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.hook:
        return run_hook()

    if args.scene_path is None:
        parser.error("scene_path is required unless --hook is specified")

    if not args.scene_path.is_file():
        err = {
            "passed": False,
            "error_count": 1,
            "syntax_error": f"File not found: {args.scene_path}",
        }
        if args.as_json:
            print(json.dumps(err, indent=2))
        else:
            print(f"FAIL: File not found: {args.scene_path}", file=sys.stderr)
        return 2

    try:
        report = lint_file(
            args.scene_path,
            audio_manifest=args.audio_manifest,
            math_engine=args.math_engine,
            theme_id=args.theme,
        )
    except (OSError, UnicodeDecodeError) as exc:
        if args.as_json:
            print(json.dumps({"passed": False, "error_count": 1, "syntax_error": str(exc)}))
        else:
            print(f"FAIL: Unreadable file: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    elif report.syntax_error:
        print(f"FAIL: {report.path}: {report.syntax_error}", file=sys.stderr)
    elif report.error_count > 0:
        print(
            f"FAIL: {report.path} ({report.error_count} error(s), {report.warning_count} warning(s))",
            file=sys.stderr,
        )
        for diag in report.diagnostics:
            print(f"  {diag.severity}: {diag.format_line()}", file=sys.stderr)
    else:
        warn_str = f" ({report.warning_count} warning(s))" if report.warning_count else ""
        print(f"OK: {report.path}{warn_str}")
        for diag in report.diagnostics:
            print(f"  WARNING: {diag.format_line()}", file=sys.stderr)

    if report.syntax_error:
        return 2
    return 0 if report.error_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
