"""Dual-stage WebScene linter & DOM Gate C (`lint_web_scene.py`, `WCTL001`–`WCTL008`).

Stage 1 (Static HTML/CSS/JS Lint — **100% Python stdlib top-level imports!**):
  Safe to run inside ``uv run --no-project`` Antigravity ``PostToolUse`` hooks via
  ``lint_scene.py --hook`` on ``04_scenes/<scene_id>/scene.html``.
  Rules:
    - WCTL001 (ERROR): Ban non-deterministic JS (`Math.random`, `Date.now`, `new Date`,
      `performance.now`, `crypto.getRandomValues`, `crypto.randomUUID`) and unseeded `rough.*` calls.
    - WCTL002 (ERROR): Ban external network URLs (outside `https://ctl.local/` and W3C XML/SVG
      namespaces) and `fetch()`/`XMLHttpRequest`/`WebSocket` to non-`ctl.local` origins.
    - WCTL003 (ERROR): Ban wall-clock animation timers (`requestAnimationFrame` loops, `setInterval`,
      `setTimeout`, CSS `@keyframes`/`animation:`/`transition:`, `d3.transition()`).
    - WCTL004 (ERROR): Require `window.__ctlSetTime` definition, `#scene-root` or `#motion-root`,
      and `ctl_tokens` CSS inclusion (`tokens.css` or `--ctl-bg-canvas`); ban removed legacy
      dark-void CSS tokens, presets, and legacy hexes.
    - WCTL005 (ERROR; off-palette hex WARNING): Polarity- & selector-aware background and
      WCAG contrast guard across all 3 V6 themes (`warm_chalkboard`, `engineering_vellum` with
      recessed `dark_inset` code panels, `editorial_broadsheet`), plus remote web font ban and
      off-palette hex warnings.
    - WCTL006 (ERROR): Standalone & text hygiene (`L11`/`CTL016`/`CTL020` parity) on rendered
      non-`<code>`/`<pre>` text nodes.
    - WCTL007 (ERROR): Validate every `ctl.at("cue_id", ...)` and `data-cue="cue_id"` against
      `03_audio/<scene_id>_audio_manifest.json` cues (when manifest is present).
    - WCTL008 (ERROR): WebGL2 SwiftShader guard — ban `WebGLRenderer({ ... alpha: true ... })`
      and ban `UnrealBloomPass`.

Stage 2 (Runtime DOM Gate C — `run_dom_gate_c()`):
  Strictly lazy function-scoped `numpy`/`PIL` imports; audits live Playwright pages for scroll
  overflow, caption safe-zone clearance (`<= (925 / 1080) * height_px`), `[data-no-overlap]`
  pairwise `IoU <= 0.02` & `IoMin <= 0.05`, typography floor (`>= 24px` body, `>= 17px` mono
  at 1080p), and 2-pass seek determinism (`p99.9 diff <= 2`, `mean <= 0.15`).
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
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
# Constants & Patterns (100% stdlib)
# ---------------------------------------------------------------------------

WEB_SCENE_PATH_RE = re.compile(r"(^|/)04_scenes/([^/]+)/scene\.html$")

ALLOWED_EXTERNAL_URL_PREFIXES: tuple[str, ...] = (
    "https://ctl.local/",
    "http://www.w3.org/2000/svg",
    "https://www.w3.org/2000/svg",
    "http://www.w3.org/1999/xlink",
    "https://www.w3.org/1999/xlink",
    "http://www.w3.org/1999/xhtml",
    "https://www.w3.org/1999/xhtml",
    "http://www.w3.org/1998/Math/MathML",
    "https://www.w3.org/1998/Math/MathML",
    "http://www.w3.org/2000/xmlns/",
    "http://www.w3.org/XML/1998/namespace",
)

# Default warm_chalkboard token hex fallback (used only if bundled themes/ctl_tokens.json unreadable)
FALLBACK_CTL_TOKEN_HEXES: frozenset[str] = frozenset(
    {
        "#19231F",
        "#202D28",
        "#25342E",
        "#131B18",
        "#465C52",
        "#34463E",
        "#121A17",
        "#111815",
        "#2C4038",
        "#161F1C",
        "#F2EDE2",
        "#F0EBE0",
        "#BCC2B7",
        "#E2DED3",
        "#85938B",
        "#93D2EC",
        "#7AD8C5",
        "#8DD4A0",
        "#F2CF6D",
        "#FAA99B",
        "#CBB3EB",
        "#F5B878",
        "#EFA9CE",
        "#1D3529",
        "#3A2322",
        "#2D524A",
        "#56969C",
        "#E8E4D9",
        "#010101",
        "#FFFFFF",
    }
)

# Centralized legacy denylist imported from pure-stdlib ctl_tokens (zero duplicated literals)
BANNED_LEGACY_HEXES: frozenset[str] = ctl_tokens.BANNED_OBSIDIAN_HEXES
BANNED_LEGACY_ACCENT_HEXES: frozenset[str] = ctl_tokens.BANNED_OBSIDIAN_ACCENT_HEXES
REMOVED_LEGACY_PRESETS: frozenset[str] = ctl_tokens.REMOVED_LEGACY_PRESETS

# WCTL001: Non-deterministic JS & unseeded rough.js
_NONDET_JS_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bMath\s*\.\s*random\s*\("), "Math.random()"),
    (re.compile(r"\bDate\s*\.\s*now\s*\("), "Date.now()"),
    (re.compile(r"\bnew\s+Date\s*\("), "new Date()"),
    (re.compile(r"\bperformance\s*\.\s*now\s*\("), "performance.now()"),
    (re.compile(r"\bcrypto\s*\.\s*getRandomValues\s*\("), "crypto.getRandomValues()"),
    (re.compile(r"\bcrypto\s*\.\s*randomUUID\s*\("), "crypto.randomUUID()"),
)
_ROUGH_CALL_RE = re.compile(
    r"\brough\s*\.\s*(svg|canvas|generator|line|rectangle|ellipse|circle|"
    r"linearPath|polygon|arc|curve|path)\s*\("
)
_ROUGH_SEED_INT_RE = re.compile(r"\bseed\s*:\s*-?\d+\b")

# WCTL002: External URLs & network APIs
_HTTP_URL_RE = re.compile(r"https?://[^\s\"'`<>)\]}]+", re.IGNORECASE)
_PROTO_REL_URL_RE = re.compile(r"(?:^|[\s\"'(])(//[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/[^\s\"'<>)\]}]+)")
_FETCH_CALL_RE = re.compile(r"\bfetch\s*\(")
_XHR_OPEN_RE = re.compile(r"\.\s*open\s*\(")
_XHR_CTOR_RE = re.compile(r"\bnew\s+XMLHttpRequest\s*\(")
_WS_CTOR_RE = re.compile(r"\bnew\s+(?:WebSocket|EventSource)\s*\(")
_CTL_LOCAL_STR_RE = re.compile(r"""^\s*["'`]https://ctl\.local(?:/|["'`])""", re.IGNORECASE)

# WCTL003: Wall-clock timers & CSS/D3 animations
_RAF_CALL_RE = re.compile(r"\brequestAnimationFrame\s*\(")
_SET_INTERVAL_RE = re.compile(r"\bsetInterval\s*\(")
_SET_TIMEOUT_RE = re.compile(r"\bsetTimeout\s*\(")
_D3_TRANSITION_RE = re.compile(r"(?:\bd3\s*)?\.\s*transition\s*\(")
_CSS_KEYFRAMES_RE = re.compile(r"@(?:-webkit-|-moz-)?keyframes\b", re.IGNORECASE)
_CSS_ANIMATION_PROP_RE = re.compile(
    r"(?<![a-zA-Z0-9_-])animation(?:-name|-duration|-delay|-iteration-count)?\s*:\s*([^;{}]+)",
    re.IGNORECASE,
)
_CSS_TRANSITION_PROP_RE = re.compile(
    r"(?<![a-zA-Z0-9_-])transition(?:-property|-duration|-timing-function|-delay)?\s*:\s*([^;{}]+)",
    re.IGNORECASE,
)
_CSS_DISABLED_ANIM_RE = re.compile(
    r"^\s*(?:none|unset|initial|inherit)(?:\s*!important)?\s*$",
    re.IGNORECASE,
)

# WCTL004: Required hooks & removed legacy CSS custom properties
_CTL_SET_TIME_DEF_RE = re.compile(
    r"(?:window|globalThis)\s*\.\s*__ctlSetTime\s*="
    r"|Object\s*\.\s*defineProperty\s*\(\s*(?:window|globalThis)\s*,\s*['\"]__ctlSetTime['\"]"
)
_CTL_BG_CANVAS_RE = re.compile(r"--ctl-bg-canvas\b")
_REMOVED_LEGACY_CSS_VAR_RE = re.compile(
    r"--ctl-(?:bg-" + r"void|bg-dim|obs" + r"idian[a-z0-9_-]*)\b",
    re.IGNORECASE,
)

# WCTL005: Polarity- & selector-aware backgrounds, contrast, remote fonts, off-palette hexes
_CODE_INSET_SELECTOR_RE = re.compile(
    r"(?:\.code-frame\b|#xterm-container\b|\.xterm\b|\.xterm-viewport\b|"
    r"\.terminal-frame\b|\[data-code-inset\b|pre\.code-inset\b)",
    re.IGNORECASE,
)
_STAGE_ROOT_SELECTOR_RE = re.compile(
    r"(?:^|[\s,>+~])(?:html|body|#scene-root|#motion-root|\.ctl-stage)\b",
    re.IGNORECASE,
)
_CSS_VAR_REF_RE = re.compile(r"var\(\s*(--ctl-[a-zA-Z0-9_-]+)\s*(?:,[^)]+)?\)")
_PURE_WHITE_NAMED_RE = re.compile(r"\bwhite\b", re.IGNORECASE)
_DARK_NAMED_COLORS_RE = re.compile(
    r"\b(?:black|midnightblue|darkslategray|darkslategrey)\b", re.IGNORECASE
)
_BRIGHT_NAMED_COLORS_RE = re.compile(
    r"\b(?:white|ivory|snow|ghostwhite|whitesmoke|floralwhite|seashell|beige|"
    r"linen|antiquewhite|oldlace|cornsilk|aliceblue|azure|mintcream|honeydew|"
    r"lavenderblush|lightyellow|papayawhip|blanchedalmond|cream)\b",
    re.IGNORECASE,
)
_NAMED_COLOR_HEX: dict[str, str] = {
    "white": "#FFFFFF",
    "black": "#000000",
    "ivory": "#FFFFF0",
    "snow": "#FFFAFA",
    "ghostwhite": "#F8F8FF",
    "whitesmoke": "#F5F5F5",
    "floralwhite": "#FFFAF0",
    "seashell": "#FFF5EE",
    "beige": "#F5F5DC",
    "linen": "#FAF0E6",
    "antiquewhite": "#FAEBD7",
    "oldlace": "#FDF5E6",
    "cornsilk": "#FFF8DC",
    "aliceblue": "#F0F8FF",
    "azure": "#F0FFFF",
    "mintcream": "#F5FFFA",
    "honeydew": "#F0FFF0",
    "lavenderblush": "#FFF0F5",
    "lightyellow": "#FFFFE0",
    "papayawhip": "#FFEFD5",
    "blanchedalmond": "#FFEBCD",
    "cream": "#FFFDD0",
    "midnightblue": "#191970",
    "darkslategray": "#2F4F4F",
    "darkslategrey": "#2F4F4F",
}
_HEX_LITERAL_RE = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
_RGB_FUNC_RE = re.compile(
    r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*([0-9]*\.?[0-9]+))?\s*\)",
    re.IGNORECASE,
)
_CSS_FONT_FACE_BLOCK_RE = re.compile(r"@font-face\s*\{([^}]*)\}", re.IGNORECASE | re.DOTALL)
_CSS_IMPORT_RE = re.compile(r"@import\s+(?:url\(\s*)?['\"]?([^'\"\)\s;]+)", re.IGNORECASE)
_REMOTE_FONT_HOST_RE = re.compile(
    r"fonts\.googleapis\.com|fonts\.gstatic\.com|use\.typekit\.net|fonts\.bunny\.net|fast\.fonts\.net",
    re.IGNORECASE,
)

# WCTL006: Standalone leaks & raw ASCII operators in rendered non-code text nodes
_WCTL006_LEAK_RE = re.compile(
    r"(?:"
    r"\bfurther\s+reading\b"
    r"|\b(?:(?:companion|reference|handout|printable)\s+)?(?:study|cheat)\s+sheets?\b"
    r"|\bbook\s+(?:signpost|pointer|co-?pilot|handoff|companion|homework)\b"
    r"|\btextbook\s+(?:co-?pilot|handoff|companion|homework)\b"
    r"|\bcompanion\s+reading\b"
    r"|\bchapter\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b"
    r"|(?<!\.)\bch\.\s*\d+\b"
    r"|\b(?:figure|fig\.?|table|section|sec\.?|listing|box)\s+\d+(?:\s*[-–.]\s*\d+)?\b"
    r"|\btrace\s*(?:#\s*|number\s+)\d+\b"
    r"|(?<!\.)\bpp?\.\s*\d+(?:\s*[-–]\s*\d+)?\b"
    r"|\bpages?\s+\d+(?:\s*[-–]\s*\d+)?\b"
    r")",
    re.IGNORECASE,
)
_WCTL006_ASCII_OP_RE = re.compile(r"<->|<=|>=|!=|->|<-|=>")

# WCTL007: Audio cue lookups
_CTL_AT_CALL_RE = re.compile(
    r"\b(?:ctl|WebLectureKit)\s*\.\s*at\s*\(\s*(['\"])([^'\"]+)\1",
)

# WCTL008: WebGL2 SwiftShader guard
_WEBGL_RENDERER_RE = re.compile(r"\bnew\s+(?:[A-Za-z_$][\w$]*\s*\.\s*)?WebGLRenderer\s*\(")
_WEBGL_ALPHA_TRUE_RE = re.compile(r"\balpha\s*:\s*true\b")
_UNREAL_BLOOM_RE = re.compile(r"\bUnrealBloomPass\b")

_URL_ATTRS: frozenset[str] = frozenset({"src", "href", "xlink:href", "action", "poster", "data"})
_NON_TEXT_TAGS: frozenset[str] = frozenset(
    {"script", "style", "code", "pre", "noscript", "template"}
)
_VOID_HTML_TAGS: frozenset[str] = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


# ---------------------------------------------------------------------------
# Diagnostic & Report Data Structures
# ---------------------------------------------------------------------------


@dataclass
class WebLintDiagnostic:
    rule_id: str
    severity: str  # "ERROR" | "WARNING"
    line: int
    col: int
    message: str
    hint: str

    def format_line(self) -> str:
        return f"- L{self.line} [{self.rule_id}] {self.message} -> {self.hint}"


@dataclass
class WebLintReport:
    path: str
    diagnostics: list[WebLintDiagnostic] = field(default_factory=list)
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
            "passed": self.passed,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "syntax_error": self.syntax_error,
            "diagnostics": [asdict(d) for d in self.diagnostics],
        }


# ---------------------------------------------------------------------------
# Pure-Stdlib Helpers (Theme Resolution, CSS Rule Scanner, Comment Stripping)
# ---------------------------------------------------------------------------


def _load_allowed_token_hexes(*, theme_id: str | None = None) -> frozenset[str]:
    """Load uppercase ``#RRGGBB`` color set for ``theme_id`` (default warm_chalkboard) via stdlib."""
    try:
        colors = ctl_tokens.all_token_hex_colors(theme_id=theme_id)
        if colors:
            return frozenset(colors)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        pass
    return FALLBACK_CTL_TOKEN_HEXES


def _build_theme_css_var_map(theme: Mapping[str, Any]) -> dict[str, str]:
    """Map ``--ctl-*`` custom property names to uppercase ``#RRGGBB`` values for contrast checks."""
    out: dict[str, str] = {}
    try:
        css = ctl_tokens.render_css_variables(theme)
    except (KeyError, ValueError, TypeError):
        return out
    for line in css.splitlines():
        stripped = line.strip()
        if not stripped.startswith("--ctl-") or ":" not in stripped:
            continue
        var_name, raw_val = stripped.split(":", 1)
        hex_val = _normalize_hex_to_rrggbb(raw_val.rstrip(";").strip())
        if hex_val is not None:
            out[var_name.strip()] = hex_val
    return out


def _resolve_web_scene_theme(
    scene_path: Path | None,
    *,
    theme_id: str | None = None,
    html_data_theme: str | None = None,
) -> tuple[str, str, str, frozenset[str], str, str, dict[str, str], str | None]:
    """Resolve active V6 theme context via pure-stdlib ``ctl_tokens``.

    Returns ``(theme_id, polarity, code_polarity, allowed_hexes, canvas_bg, surface_code,
    theme_css_vars, theme_error_msg)``.
    """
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
    if (
        explicit is None
        and workspace is None
        and not os.environ.get("CTL_THEME", "").strip()
        and isinstance(html_data_theme, str)
        and html_data_theme.strip()
    ):
        explicit = html_data_theme.strip()

    theme_error: str | None = None
    theme_dict: dict[str, Any] | None = None
    try:
        theme_dict = ctl_tokens.resolve_theme_dict(workspace, explicit_theme=explicit)
    except ctl_tokens.ObsidianThemeRemovedError as exc:
        theme_error = str(exc)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        if explicit is not None:
            theme_error = str(exc)

    if theme_dict is None:
        try:
            theme_dict = ctl_tokens.load_theme_dict(ctl_tokens.DEFAULT_THEME_ID)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return (
                ctl_tokens.DEFAULT_THEME_ID,
                "dark_matte",
                "match_theme",
                FALLBACK_CTL_TOKEN_HEXES,
                "#19231F",
                "#131B18",
                {},
                theme_error,
            )

    resolved_id = str(theme_dict.get("theme_id", ctl_tokens.DEFAULT_THEME_ID))
    polarity = str(theme_dict.get("polarity", "dark_matte"))
    sub_engines = theme_dict.get("sub_engines") or {}
    code_polarity = str(sub_engines.get("code_polarity", "match_theme"))
    surfaces = theme_dict.get("surfaces") or {}
    canvas_bg = str(surfaces.get("canvas_bg", "#19231F")).upper()
    surface_code = str(surfaces.get("surface_code", "#131B18")).upper()
    allowed_hexes = (
        frozenset(ctl_tokens.all_token_hex_colors(theme_dict)) or FALLBACK_CTL_TOKEN_HEXES
    )
    css_vars = _build_theme_css_var_map(theme_dict)
    return (
        resolved_id,
        polarity,
        code_polarity,
        allowed_hexes,
        canvas_bg,
        surface_code,
        css_vars,
        theme_error,
    )


def _normalize_hex_to_rrggbb(raw: str) -> str | None:
    s = raw.strip()
    if not s.startswith("#"):
        return None
    body = s[1:]
    if len(body) == 3 and all(c in "0123456789abcdefABCDEF" for c in body):
        return f"#{body[0] * 2}{body[1] * 2}{body[2] * 2}".upper()
    if len(body) == 6 and all(c in "0123456789abcdefABCDEF" for c in body):
        return f"#{body}".upper()
    if len(body) == 8 and all(c in "0123456789abcdefABCDEF" for c in body):
        return f"#{body[:6]}".upper()
    return None


def _hex_alpha_fraction(raw: str) -> float:
    s = raw.strip()
    if len(s) == 9 and s.startswith("#"):
        return int(s[7:9], 16) / 255.0
    return 1.0


def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, r)):02X}{max(0, min(255, g)):02X}{max(0, min(255, b)):02X}"


def _is_pure_white_rgb(r: int, g: int, b: int) -> bool:
    return r >= 254 and g >= 254 and b >= 254


def _is_bright_white_rgb(r: int, g: int, b: int) -> bool:
    """Return True for white / off-white / cream / light-grey bright backgrounds.

    Saturated theme accents (e.g. butter ochre #F2CF6D, soft coral #FAA99B)
    have low minimum channel values and are NOT flagged as bright paper backgrounds.
    """
    luma = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    return min(r, g, b) >= 200 and luma >= 0.75


def _is_dark_rgb(r: int, g: int, b: int) -> bool:
    luma = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    return luma <= 0.18


def _iter_css_rule_blocks(
    css: str,
    *,
    base_offset: int = 0,
) -> list[tuple[str, int, str]]:
    """Pure-stdlib CSS block scanner returning ``(selector, body_offset, body_text)`` tuples.

    Recurses into ``@media`` / ``@supports`` / ``@layer`` wrapper blocks and skips
    ``@font-face`` / ``@keyframes`` blocks.
    """
    blocks: list[tuple[str, int, str]] = []
    n = len(css)
    i = 0
    seg_start = 0
    in_quote: str | None = None

    while i < n:
        ch = css[i]
        if in_quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            in_quote = ch
            i += 1
            continue
        if ch == ";":
            seg_start = i + 1
            i += 1
            continue
        if ch == "{":
            selector = css[seg_start:i].strip()
            depth = 1
            j = i + 1
            body_quote: str | None = None
            while j < n and depth > 0:
                c = css[j]
                if body_quote is not None:
                    if c == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if c == body_quote:
                        body_quote = None
                    j += 1
                    continue
                if c in ("'", '"'):
                    body_quote = c
                    j += 1
                    continue
                if c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                j += 1
            body_end = j - 1 if depth == 0 else n
            body = css[i + 1 : body_end]
            sel_low = selector.lower()
            if sel_low.startswith(("@media", "@supports", "@layer", "@container")):
                blocks.extend(_iter_css_rule_blocks(body, base_offset=base_offset + i + 1))
            elif not sel_low.startswith("@"):
                blocks.append((selector, base_offset + i + 1, body))
            i = j
            seg_start = i
            continue
        i += 1

    return blocks


def _iter_css_declarations(
    body: str,
    body_offset: int,
) -> list[tuple[str, str, int]]:
    """Parse ``prop: value;`` pairs from a CSS declaration block with exact offsets."""
    decls: list[tuple[str, str, int]] = []
    n = len(body)
    i = 0
    decl_start = 0
    in_quote: str | None = None
    paren_depth = 0

    def _flush(start: int, end: int) -> None:
        raw = body[start:end]
        if ":" not in raw:
            return
        colon_idx = raw.find(":")
        prop = raw[:colon_idx].strip().lower()
        val = raw[colon_idx + 1 :].strip()
        if not prop or not val:
            return
        lead_ws = len(raw) - len(raw.lstrip())
        decls.append((prop, val, body_offset + start + lead_ws))

    while i < n:
        ch = body[i]
        if in_quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            in_quote = ch
            i += 1
            continue
        if ch == "(":
            paren_depth += 1
        elif ch == ")" and paren_depth > 0:
            paren_depth -= 1
        elif ch == ";" and paren_depth == 0:
            _flush(decl_start, i)
            decl_start = i + 1
        i += 1
    if decl_start < n:
        _flush(decl_start, n)
    return decls


def _extract_css_color_tokens(
    val: str,
    *,
    theme_css_vars: Mapping[str, str],
) -> list[tuple[str, float, str, bool]]:
    """Extract ``(hex_rrggbb, alpha, raw_token, is_from_var)`` colors from a CSS property value."""
    tokens: list[tuple[str, float, str, bool]] = []
    for vm in _CSS_VAR_REF_RE.finditer(val):
        vname = vm.group(1)
        resolved = theme_css_vars.get(vname)
        if resolved is not None:
            tokens.append((resolved, 1.0, vm.group(0), True))
    for hm in _HEX_LITERAL_RE.finditer(val):
        raw_hex = hm.group(0)
        norm = _normalize_hex_to_rrggbb(raw_hex)
        if norm is not None:
            tokens.append((norm, _hex_alpha_fraction(raw_hex), raw_hex, False))
    for rm in _RGB_FUNC_RE.finditer(val):
        r, g, b = int(rm.group(1)), int(rm.group(2)), int(rm.group(3))
        alpha = float(rm.group(4)) if rm.group(4) is not None else 1.0
        tokens.append((_rgb_to_hex(r, g, b), alpha, rm.group(0), False))
    # Remove function calls and var() before checking named color keywords
    scrubbed = _CSS_VAR_REF_RE.sub(" ", val)
    scrubbed = re.sub(r"[a-zA-Z0-9_-]+\([^)]*\)", " ", scrubbed)
    for m in re.finditer(r"\b([a-zA-Z]+)\b", scrubbed):
        kw = m.group(1).lower()
        if kw in _NAMED_COLOR_HEX:
            tokens.append((_NAMED_COLOR_HEX[kw], 1.0, m.group(1), False))
    return tokens


def _offset_to_line_col(text: str, offset: int, base_line: int, base_col: int) -> tuple[int, int]:
    prefix = text[:offset]
    nl_count = prefix.count("\n")
    if nl_count == 0:
        return base_line, base_col + offset
    last_nl = prefix.rfind("\n")
    return base_line + nl_count, offset - last_nl - 1


def _strip_js_comments(code: str) -> str:
    """Strip ``//`` and ``/*...*/`` JS comments while preserving newlines and string literals."""
    out: list[str] = []
    n = len(code)
    i = 0
    in_quote: str | None = None
    while i < n:
        ch = code[i]
        if in_quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(code[i + 1])
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue

        if ch in ("'", '"', "`"):
            in_quote = ch
            out.append(ch)
            i += 1
            continue

        if ch == "/" and i + 1 < n and code[i + 1] == "/":
            out.append("  ")
            i += 2
            while i < n and code[i] != "\n":
                out.append(" ")
                i += 1
            continue

        if ch == "/" and i + 1 < n and code[i + 1] == "*":
            out.append("  ")
            i += 2
            while i < n:
                if code[i] == "*" and i + 1 < n and code[i + 1] == "/":
                    out.append("  ")
                    i += 2
                    break
                out.append("\n" if code[i] == "\n" else " ")
                i += 1
            continue

        out.append(ch)
        i += 1
    return "".join(out)


def _strip_css_comments(css: str) -> str:
    """Strip ``/*...*/`` CSS comments while preserving newlines and string literals."""
    out: list[str] = []
    n = len(css)
    i = 0
    in_quote: str | None = None
    while i < n:
        ch = css[i]
        if in_quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(css[i + 1])
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue

        if ch in ("'", '"'):
            in_quote = ch
            out.append(ch)
            i += 1
            continue

        if ch == "/" and i + 1 < n and css[i + 1] == "*":
            out.append("  ")
            i += 2
            while i < n:
                if css[i] == "*" and i + 1 < n and css[i + 1] == "/":
                    out.append("  ")
                    i += 2
                    break
                out.append("\n" if css[i] == "\n" else " ")
                i += 1
            continue

        out.append(ch)
        i += 1
    return "".join(out)


def _extract_balanced_parens(text: str, open_paren_idx: int) -> str:
    """Extract substring strictly inside matching ``(...)`` starting at ``open_paren_idx``."""
    n = len(text)
    if open_paren_idx < 0 or open_paren_idx >= n or text[open_paren_idx] != "(":
        return ""
    depth = 0
    in_quote: str | None = None
    i = open_paren_idx
    while i < n:
        ch = text[i]
        if in_quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            in_quote = ch
            i += 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_paren_idx + 1 : i]
        i += 1
    return text[open_paren_idx + 1 :]


def _is_allowed_url(url: str) -> bool:
    low = url.strip().lower()
    if low == "https://ctl.local":
        return True
    return any(low.startswith(prefix.lower()) for prefix in ALLOWED_EXTERNAL_URL_PREFIXES)


def _resolve_audio_manifest_cues(
    scene_path: Path | None,
    audio_manifest: str | Path | None,
) -> set[str] | None:
    """Load valid audio cue IDs from explicit or auto-discovered scene audio manifest."""
    resolved: Path | None = Path(audio_manifest) if audio_manifest is not None else None
    if resolved is None and scene_path is not None:
        norm = scene_path.as_posix()
        match = WEB_SCENE_PATH_RE.search(norm)
        if match:
            scene_id = match.group(2)
            full_path = scene_path.resolve()
            if len(full_path.parents) > 2:
                candidate = full_path.parents[2] / "03_audio" / f"{scene_id}_audio_manifest.json"
                if candidate.is_file():
                    resolved = candidate

    if resolved is None or not resolved.is_file():
        return None

    try:
        data = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None

    cues: set[str] = set()
    top_cues = data.get("cues")
    if isinstance(top_cues, dict):
        cues.update(str(k) for k in top_cues)
    beats = data.get("beats")
    if isinstance(beats, list):
        for beat in beats:
            if isinstance(beat, dict) and isinstance(beat.get("cues"), dict):
                cues.update(str(k) for k in beat["cues"])
    return cues


class _WebSceneHTMLCollector(HTMLParser):
    """Lightweight stdlib HTML parser separating scripts, styles, attributes, and visible text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.element_ids: set[str] = set()
        self.has_tokens_css_link: bool = False
        self.html_data_theme: str | None = None
        self.url_attrs: list[tuple[int, int, str, str, str]] = []  # (line, col, tag, attr, val)
        self.inline_styles: list[tuple[int, int, str]] = []  # (line, col, css)
        self.inline_style_entries: list[
            tuple[int, int, str, str]
        ] = []  # (line, col, selector, css)
        self.svg_color_attrs: list[tuple[int, int, str, str]] = []  # (line, col, attr, val)
        self.data_cues: list[tuple[int, int, str]] = []  # (line, col, cue_id)
        self.script_blocks: list[tuple[int, int, str]] = []  # (line, col, js)
        self.style_blocks: list[tuple[int, int, str]] = []  # (line, col, css)
        self.visible_texts: list[tuple[int, int, str]] = []  # (line, col, text)

        self._tag_depths: dict[str, int] = {}
        self._el_stack: list[tuple[str, str]] = []
        self._cur_raw_tag: str | None = None
        self._cur_raw_start: tuple[int, int] = (1, 0)
        self._cur_raw_chunks: list[str] = []

    def _in_non_text_tag(self) -> bool:
        return any(self._tag_depths.get(tag, 0) > 0 for tag in _NON_TEXT_TAGS)

    @staticmethod
    def _build_el_selector(tag: str, attr_map: Mapping[str, str]) -> str:
        parts = [tag]
        el_id = attr_map.get("id", "").strip()
        if el_id:
            parts.append(f"#{el_id}")
        cls_raw = attr_map.get("class", "").strip()
        if cls_raw:
            parts.extend(f".{tok}" for tok in cls_raw.split() if tok)
        if "data-code-inset" in attr_map:
            parts.append("[data-code-inset]")
        return "".join(parts)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        line, col = self.getpos()
        if t in _NON_TEXT_TAGS:
            self._tag_depths[t] = self._tag_depths.get(t, 0) + 1
        if t in ("script", "style"):
            self._cur_raw_tag = t
            self._cur_raw_start = (line, col)
            self._cur_raw_chunks = []

        attr_map: dict[str, str] = {}
        for k, v in attrs:
            if k is None:
                continue
            kl = k.lower()
            val = v or ""
            attr_map[kl] = val
            if kl == "id" and val.strip():
                self.element_ids.add(val.strip())
            if kl in _URL_ATTRS and val.strip():
                self.url_attrs.append((line, col, t, kl, val.strip()))
            if kl in ("fill", "stroke") and val.strip():
                self.svg_color_attrs.append((line, col, kl, val.strip()))
            if kl == "data-cue" and val.strip():
                self.data_cues.append((line, col, val.strip()))
            if kl.startswith("on") and val.strip():
                self.script_blocks.append((line, col, val))

        if self.html_data_theme is None and attr_map.get("data-theme", "").strip():
            el_id = attr_map.get("id", "").strip()
            if t in ("html", "body") or el_id in ("scene-root", "motion-root"):
                self.html_data_theme = attr_map["data-theme"].strip()

        el_sel = self._build_el_selector(t, attr_map)
        self._el_stack.append((t, el_sel))
        selector_ctx = " ".join(sel for _, sel in self._el_stack)

        style_val = attr_map.get("style", "")
        if style_val.strip():
            self.inline_styles.append((line, col, style_val))
            self.inline_style_entries.append((line, col, selector_ctx, style_val))

        if t == "link":
            href = attr_map.get("href", "").strip().lower()
            if href.endswith("/tokens.css") or href == "tokens.css":
                self.has_tokens_css_link = True

        if t in _VOID_HTML_TAGS and self._el_stack and self._el_stack[-1][0] == t:
            self._el_stack.pop()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        self.handle_starttag(tag, attrs)
        if t not in _VOID_HTML_TAGS and self._el_stack and self._el_stack[-1][0] == t:
            self._el_stack.pop()
        if t in _NON_TEXT_TAGS:
            self._tag_depths[t] = max(0, self._tag_depths.get(t, 0) - 1)
        if t in ("script", "style") and self._cur_raw_tag == t:
            self._cur_raw_tag = None
            self._cur_raw_chunks = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style") and self._cur_raw_tag == t:
            body = "".join(self._cur_raw_chunks)
            if t == "script":
                self.script_blocks.append((self._cur_raw_start[0], self._cur_raw_start[1], body))
            else:
                self.style_blocks.append((self._cur_raw_start[0], self._cur_raw_start[1], body))
            self._cur_raw_tag = None
            self._cur_raw_chunks = []
        if t in _NON_TEXT_TAGS:
            self._tag_depths[t] = max(0, self._tag_depths.get(t, 0) - 1)
        for idx in range(len(self._el_stack) - 1, -1, -1):
            if self._el_stack[idx][0] == t:
                del self._el_stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if self._cur_raw_tag is not None:
            self._cur_raw_chunks.append(data)
            return
        if self._in_non_text_tag():
            return
        if data.strip():
            line, col = self.getpos()
            self.visible_texts.append((line, col, data))


# ---------------------------------------------------------------------------
# Stage 1: Static WebScene Linter (`WCTL001`–`WCTL008`)
# ---------------------------------------------------------------------------


def _add_diag(
    diags: list[WebLintDiagnostic],
    rule_id: str,
    severity: str,
    line: int,
    col: int,
    message: str,
    hint: str,
) -> None:
    diags.append(
        WebLintDiagnostic(
            rule_id=rule_id,
            severity=severity,
            line=max(1, line),
            col=max(0, col),
            message=message,
            hint=hint,
        )
    )


def _check_css_block(
    css_raw: str,
    base_line: int,
    base_col: int,
    *,
    theme_id: str,
    polarity: str,
    code_polarity: str,
    canvas_bg: str,
    surface_code: str,
    theme_css_vars: Mapping[str, str],
    allowed_hexes: frozenset[str],
    flagged_off_palette: set[str],
    diags: list[WebLintDiagnostic],
    inline_selector: str | None = None,
) -> bool:
    """Lint one CSS block (or inline style) for WCTL002, WCTL003, WCTL004, WCTL005.

    Returns True if ``--ctl-bg-canvas`` was observed in this CSS block.
    """
    _ = code_polarity
    css = _strip_css_comments(css_raw)
    has_bg_canvas = bool(_CTL_BG_CANVAS_RE.search(css))

    # WCTL004: Removed legacy CSS custom properties (--ctl-bg-void, --ctl-bg-dim, etc.)
    for match in _REMOVED_LEGACY_CSS_VAR_RE.finditer(css):
        ln, col = _offset_to_line_col(css, match.start(), base_line, base_col)
        _add_diag(
            diags,
            "WCTL004",
            "ERROR",
            ln,
            col,
            f"Removed legacy CSS custom property `{match.group(0)}` is forbidden in V6",
            "Replace with canonical V6 variables (`--ctl-bg-canvas`, `--ctl-surface`, `--ctl-scrim`) from `https://ctl.local/tokens.css`.",
        )

    # WCTL002: External URLs in CSS
    for match in _HTTP_URL_RE.finditer(css):
        url = match.group(0).rstrip(";,)")
        if not _is_allowed_url(url):
            ln, col = _offset_to_line_col(css, match.start(), base_line, base_col)
            _add_diag(
                diags,
                "WCTL002",
                "ERROR",
                ln,
                col,
                f"External network URL `{url}` forbidden in offline WebScene CSS",
                "Serve all assets and fonts strictly from `https://ctl.local/`.",
            )
    for match in _PROTO_REL_URL_RE.finditer(css):
        url = match.group(1).rstrip(";,)")
        ln, col = _offset_to_line_col(css, match.start(1), base_line, base_col)
        _add_diag(
            diags,
            "WCTL002",
            "ERROR",
            ln,
            col,
            f"Protocol-relative external URL `{url}` forbidden in offline WebScene CSS",
            "Serve all assets strictly from `https://ctl.local/`.",
        )

    # WCTL003: CSS @keyframes, animation:, transition:
    for match in _CSS_KEYFRAMES_RE.finditer(css):
        ln, col = _offset_to_line_col(css, match.start(), base_line, base_col)
        _add_diag(
            diags,
            "WCTL003",
            "ERROR",
            ln,
            col,
            "CSS `@keyframes` wall-clock animation forbidden in deterministic WebScene",
            "Drive all motion deterministically from `window.__ctlSetTime(t)` via `WebLectureKit`.",
        )
    for match in _CSS_ANIMATION_PROP_RE.finditer(css):
        val = match.group(1).strip()
        if not _CSS_DISABLED_ANIM_RE.match(val):
            ln, col = _offset_to_line_col(css, match.start(), base_line, base_col)
            _add_diag(
                diags,
                "WCTL003",
                "ERROR",
                ln,
                col,
                f"CSS `animation` declaration (`{val[:48]}`) runs on wall-clock time",
                "Remove CSS animations (or set `animation: none`) and drive frames via `window.__ctlSetTime(t)`.",
            )
    for match in _CSS_TRANSITION_PROP_RE.finditer(css):
        val = match.group(1).strip()
        if not _CSS_DISABLED_ANIM_RE.match(val):
            ln, col = _offset_to_line_col(css, match.start(), base_line, base_col)
            _add_diag(
                diags,
                "WCTL003",
                "ERROR",
                ln,
                col,
                f"CSS `transition` declaration (`{val[:48]}`) introduces stateful wall-clock lag",
                "Remove CSS transitions (or set `transition: none`) and interpolate in `window.__ctlSetTime(t)`.",
            )

    # WCTL005: Remote web fonts via @import or @font-face
    for match in _CSS_IMPORT_RE.finditer(css):
        target = match.group(1).strip()
        if target.startswith(("http://", "https://", "//")) and not _is_allowed_url(target):
            ln, col = _offset_to_line_col(css, match.start(), base_line, base_col)
            _add_diag(
                diags,
                "WCTL005",
                "ERROR",
                ln,
                col,
                f"Remote stylesheet/font `@import` (`{target}`) forbidden in offline WebScene",
                "Load bundled local fonts from `https://ctl.local/fonts/` and `https://ctl.local/tokens.css`.",
            )
    for block_match in _CSS_FONT_FACE_BLOCK_RE.finditer(css):
        body = block_match.group(1)
        for url_m in _HTTP_URL_RE.finditer(body):
            url = url_m.group(0).rstrip(";,)")
            if not _is_allowed_url(url):
                abs_off = block_match.start(1) + url_m.start()
                ln, col = _offset_to_line_col(css, abs_off, base_line, base_col)
                _add_diag(
                    diags,
                    "WCTL005",
                    "ERROR",
                    ln,
                    col,
                    f"Remote web font URL `{url}` inside `@font-face` forbidden",
                    "Serve bundled fonts strictly from `https://ctl.local/fonts/`.",
                )

    # WCTL005: Polarity- & selector-aware background & contrast checks
    rule_blocks = (
        [(inline_selector, 0, css)] if inline_selector is not None else _iter_css_rule_blocks(css)
    )
    bg_error_hexes: set[str] = set()
    bg_error_decl_spans: list[tuple[int, int]] = []

    for selector, body_off, body in rule_blocks:
        decls = _iter_css_declarations(body, body_off)
        is_code_inset = bool(_CODE_INSET_SELECTOR_RE.search(selector))
        is_stage_root = bool(_STAGE_ROOT_SELECTOR_RE.search(selector))

        rule_bg_hex: str | None = None
        rule_bg_raw: str | None = None
        rule_bg_had_error = False
        rule_fg_hex: str | None = None
        rule_fg_raw: str | None = None
        rule_fg_off: int = body_off

        for prop, val, decl_off in decls:
            if prop in ("background", "background-color"):
                ln, col = _offset_to_line_col(css, decl_off, base_line, base_col)
                tokens = _extract_css_color_tokens(val, theme_css_vars=theme_css_vars)
                opaque_tokens = [tok for tok in tokens if tok[1] >= 0.5]
                if len(opaque_tokens) == 1:
                    rule_bg_hex = opaque_tokens[0][0]
                    rule_bg_raw = opaque_tokens[0][2]
                elif len(opaque_tokens) > 1:
                    rule_bg_hex = None
                    rule_bg_raw = None

                decl_end = decl_off + len(prop) + len(val) + 2
                hit_error = False
                for hex_val, alpha, raw_tok, is_var in opaque_tokens:
                    _ = alpha
                    # Check 1: Hard legacy dark-void hex ban across ALL 3 themes & ALL selectors
                    if not is_var and hex_val in BANNED_LEGACY_HEXES:
                        bg_error_hexes.add(hex_val)
                        bg_error_decl_spans.append((decl_off, decl_end))
                        hit_error = True
                        _add_diag(
                            diags,
                            "WCTL005",
                            "ERROR",
                            ln,
                            col,
                            f"Removed legacy dark-void background hex `{raw_tok}` forbidden in V6",
                            "Use active theme surfaces (`var(--ctl-bg-canvas)`, `var(--ctl-surface)`, `var(--ctl-surface-code)`).",
                        )
                        break

                    # Check 2: Pure-white glare ban across ALL 3 warm V6 themes
                    r, g, b = ctl_tokens.hex_to_rgb(hex_val)
                    if not is_var and _is_pure_white_rgb(r, g, b):
                        bg_error_hexes.add(hex_val)
                        bg_error_decl_spans.append((decl_off, decl_end))
                        hit_error = True
                        _add_diag(
                            diags,
                            "WCTL005",
                            "ERROR",
                            ln,
                            col,
                            f"Pure-white glare background override (`{raw_tok}`) forbidden across V6 themes",
                            "Use warm theme surfaces (`var(--ctl-bg-canvas)` or `var(--ctl-surface)`) instead of pure white.",
                        )
                        break

                    # Check 3: dark_matte (warm_chalkboard) forbids bright/paper backgrounds
                    if polarity == "dark_matte" and not is_var and _is_bright_white_rgb(r, g, b):
                        bg_error_hexes.add(hex_val)
                        bg_error_decl_spans.append((decl_off, decl_end))
                        hit_error = True
                        _add_diag(
                            diags,
                            "WCTL005",
                            "ERROR",
                            ln,
                            col,
                            f"Bright/paper background override (`{raw_tok}`) violates `{theme_id}` dark_matte polarity",
                            "Use `var(--ctl-bg-canvas)` or `var(--ctl-surface)` from `https://ctl.local/tokens.css`.",
                        )
                        break

                    # Check 4: light_paper forbids dark overrides EXCEPT recessed code insets
                    if (
                        polarity == "light_paper"
                        and _is_dark_rgb(r, g, b)
                        and not is_code_inset
                        and (not is_var or is_stage_root)
                    ):
                        bg_error_hexes.add(hex_val)
                        bg_error_decl_spans.append((decl_off, decl_end))
                        hit_error = True
                        _add_diag(
                            diags,
                            "WCTL005",
                            "ERROR",
                            ln,
                            col,
                            f"Dark background override (`{raw_tok}`) on `{selector or 'element'}` violates `{theme_id}` light_paper polarity",
                            "Use `var(--ctl-bg-canvas)` / `var(--ctl-surface)`, or scope recessed dark consoles to `.code-frame` / `#xterm-container` / `[data-code-inset]`.",
                        )
                        break
                if hit_error:
                    rule_bg_had_error = True

            elif prop == "color":
                tokens = _extract_css_color_tokens(val, theme_css_vars=theme_css_vars)
                opaque_tokens = [tok for tok in tokens if tok[1] >= 0.5]
                if len(opaque_tokens) == 1:
                    rule_fg_hex = opaque_tokens[0][0]
                    rule_fg_raw = opaque_tokens[0][2]
                    rule_fg_off = decl_off

        # Polarity- & selector-aware WCAG text contrast check (>= 4.5:1)
        if rule_fg_hex is not None and not rule_bg_had_error:
            fg_ln, fg_col = _offset_to_line_col(css, rule_fg_off, base_line, base_col)
            if rule_bg_hex is not None:
                cr = ctl_tokens.wcag_contrast_ratio(rule_fg_hex, rule_bg_hex)
                if cr < 4.5:
                    _add_diag(
                        diags,
                        "WCTL005",
                        "ERROR",
                        fg_ln,
                        fg_col,
                        (
                            f"Low text contrast (`{rule_fg_raw}` on `{rule_bg_raw}` = {cr:.2f}:1 < 4.5:1) "
                            f"in `{selector or 'inline style'}` for theme `{theme_id}`"
                        ),
                        "Use active theme ink/surface token pairs (`var(--ctl-text-primary)` / `var(--ctl-code-ink)`).",
                    )
            elif is_code_inset:
                cr = ctl_tokens.wcag_contrast_ratio(rule_fg_hex, surface_code)
                if cr < 4.5:
                    _add_diag(
                        diags,
                        "WCTL005",
                        "ERROR",
                        fg_ln,
                        fg_col,
                        (
                            f"Low code-inset text contrast (`{rule_fg_raw}` on `{theme_id}` "
                            f"surface_code `{surface_code}` = {cr:.2f}:1 < 4.5:1) in `{selector}`"
                        ),
                        "Use `var(--ctl-code-ink)` or active theme syntax tokens inside recessed code containers.",
                    )
            elif is_stage_root:
                cr = ctl_tokens.wcag_contrast_ratio(rule_fg_hex, canvas_bg)
                if cr < 4.5:
                    _add_diag(
                        diags,
                        "WCTL005",
                        "ERROR",
                        fg_ln,
                        fg_col,
                        (
                            f"Low stage-root text contrast (`{rule_fg_raw}` on `{theme_id}` "
                            f"canvas_bg `{canvas_bg}` = {cr:.2f}:1 < 4.5:1) in `{selector}`"
                        ),
                        "Use `var(--ctl-text-primary)` so text polarity matches the active theme.",
                    )

    # WCTL004 (banned legacy hexes outside flagged bg spans) & WCTL005 (off-palette hex WARNING)
    all_banned_hexes = BANNED_LEGACY_HEXES | BANNED_LEGACY_ACCENT_HEXES
    for hm in _HEX_LITERAL_RE.finditer(css):
        raw_hex = hm.group(0)
        norm_hex = _normalize_hex_to_rrggbb(raw_hex)
        if norm_hex is None:
            continue
        in_bg_err_span = any(s <= hm.start() <= e for s, e in bg_error_decl_spans)
        if norm_hex in all_banned_hexes:
            if not in_bg_err_span:
                ln, col = _offset_to_line_col(css, hm.start(), base_line, base_col)
                _add_diag(
                    diags,
                    "WCTL004",
                    "ERROR",
                    ln,
                    col,
                    f"Removed legacy dark-void/neon hex `{raw_hex}` is forbidden in V6 CSS",
                    "Use active V6 theme CSS custom properties from `https://ctl.local/tokens.css`.",
                )
            continue
        if norm_hex in allowed_hexes or norm_hex in bg_error_hexes or in_bg_err_span:
            continue
        if norm_hex in flagged_off_palette:
            continue
        flagged_off_palette.add(norm_hex)
        ln, col = _offset_to_line_col(css, hm.start(), base_line, base_col)
        _add_diag(
            diags,
            "WCTL005",
            "WARNING",
            ln,
            col,
            f"Hardcoded off-palette hex color `{raw_hex}` not in active theme `{theme_id}`",
            "Use CSS custom properties from `https://ctl.local/tokens.css` (`var(--ctl-...)`).",
        )

    return has_bg_canvas


def _check_js_block(
    js_raw: str,
    base_line: int,
    base_col: int,
    *,
    manifest_cues: set[str] | None,
    diags: list[WebLintDiagnostic],
) -> bool:
    """Lint one JS block for WCTL001, WCTL002, WCTL003, WCTL004, WCTL007, WCTL008.

    Returns True if ``window.__ctlSetTime`` was defined in this script block.
    """
    js = _strip_js_comments(js_raw)
    has_set_time = bool(_CTL_SET_TIME_DEF_RE.search(js))

    # WCTL001: Non-deterministic JS calls
    for pat, label in _NONDET_JS_PATTERNS:
        for match in pat.finditer(js):
            ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
            _add_diag(
                diags,
                "WCTL001",
                "ERROR",
                ln,
                col,
                f"Non-deterministic JS call `{label}` breaks frame-accurate seek determinism",
                "Use `ctl.mulberry32(seed)` and virtual timestamp `t` from `window.__ctlSetTime(t)`.",
            )

    # WCTL001: Unseeded rough.* calls
    for match in _ROUGH_CALL_RE.finditer(js):
        open_idx = match.end() - 1
        args_str = _extract_balanced_parens(js, open_idx)
        if not _ROUGH_SEED_INT_RE.search(args_str):
            ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
            _add_diag(
                diags,
                "WCTL001",
                "ERROR",
                ln,
                col,
                f"Unseeded `rough.{match.group(1)}(...)` call produces non-deterministic stroke jitter",
                "Pass an explicit integer `{ seed: 42 }` option or use `ctl.roughSvg(svgEl, 42)`.",
            )

    # WCTL002: External URLs & network calls
    for match in _HTTP_URL_RE.finditer(js):
        url = match.group(0).rstrip(";,)")
        if not _is_allowed_url(url):
            ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
            _add_diag(
                diags,
                "WCTL002",
                "ERROR",
                ln,
                col,
                f"External network URL `{url}` forbidden in offline WebScene script",
                "Load local assets/data strictly from `https://ctl.local/` or `window.__ctlData`.",
            )

    for match in _FETCH_CALL_RE.finditer(js):
        open_idx = match.end() - 1
        args_str = _extract_balanced_parens(js, open_idx)
        if not _CTL_LOCAL_STR_RE.match(args_str):
            ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
            _add_diag(
                diags,
                "WCTL002",
                "ERROR",
                ln,
                col,
                "`fetch(...)` targeting non-`https://ctl.local/` origin forbidden",
                "Read frozen data from `window.__ctlData` or fetch strictly from `https://ctl.local/`.",
            )

    xhr_ctors = list(_XHR_CTOR_RE.finditer(js))
    if xhr_ctors:
        xhr_opens = list(_XHR_OPEN_RE.finditer(js))
        if not xhr_opens:
            m = xhr_ctors[0]
            ln, col = _offset_to_line_col(js, m.start(), base_line, base_col)
            _add_diag(
                diags,
                "WCTL002",
                "ERROR",
                ln,
                col,
                "`XMLHttpRequest` forbidden unless explicitly targeting `https://ctl.local/`",
                "Read frozen data from `window.__ctlData` or fetch strictly from `https://ctl.local/`.",
            )
        else:
            for om in xhr_opens:
                args_str = _extract_balanced_parens(js, om.end() - 1)
                parts = args_str.split(",", 1)
                url_part = parts[1] if len(parts) > 1 else ""
                if not _CTL_LOCAL_STR_RE.match(url_part):
                    ln, col = _offset_to_line_col(js, om.start(), base_line, base_col)
                    _add_diag(
                        diags,
                        "WCTL002",
                        "ERROR",
                        ln,
                        col,
                        "`XMLHttpRequest.open(...)` targeting non-`https://ctl.local/` origin forbidden",
                        "Read frozen data from `window.__ctlData` or target `https://ctl.local/` only.",
                    )

    for match in _WS_CTOR_RE.finditer(js):
        ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
        _add_diag(
            diags,
            "WCTL002",
            "ERROR",
            ln,
            col,
            f"Network socket call `{match.group(0).strip()}` forbidden in offline WebScene",
            "Keep WebScenes 100% offline with frozen `window.__ctlData` payloads.",
        )

    # WCTL003: Wall-clock animation timers & d3.transition()
    for match in _RAF_CALL_RE.finditer(js):
        ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
        _add_diag(
            diags,
            "WCTL003",
            "ERROR",
            ln,
            col,
            "Raw `requestAnimationFrame(...)` loop forbidden in WebScene script",
            "Use `await ctl.flush()` (WebLectureKit.flush) for DOM settle and drive frames via `window.__ctlSetTime(t)`.",
        )
    for match in _SET_INTERVAL_RE.finditer(js):
        ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
        _add_diag(
            diags,
            "WCTL003",
            "ERROR",
            ln,
            col,
            "`setInterval(...)` wall-clock timer forbidden in deterministic WebScene",
            "Compute frame state purely as a function of `t` inside `window.__ctlSetTime(t)`.",
        )
    for match in _SET_TIMEOUT_RE.finditer(js):
        ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
        _add_diag(
            diags,
            "WCTL003",
            "ERROR",
            ln,
            col,
            "`setTimeout(...)` wall-clock timer forbidden in deterministic WebScene",
            "Schedule time-based events via `ctl.createTimeline()` / `ctl.progress(t, ...)`.",
        )
    for match in _D3_TRANSITION_RE.finditer(js):
        ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
        _add_diag(
            diags,
            "WCTL003",
            "ERROR",
            ln,
            col,
            "`.transition()` wall-clock D3 animation forbidden in deterministic WebScene",
            "Interpolate D3 attributes synchronously from `t` via `ctl.progress()` / `d3.interpolate()`.",
        )

    # WCTL007: Validate ctl.at("cue_id", ...) against audio manifest cues
    if manifest_cues is not None:
        avail = ", ".join(sorted(manifest_cues)) or "<none>"
        for match in _CTL_AT_CALL_RE.finditer(js):
            cue_id = match.group(2)
            if cue_id not in manifest_cues:
                ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
                _add_diag(
                    diags,
                    "WCTL007",
                    "ERROR",
                    ln,
                    col,
                    f"Unknown audio cue `{cue_id}` in `ctl.at(...)` (available: {avail})",
                    "Match cue IDs in `03_audio/<scene_id>_audio_manifest.json`.",
                )

    # WCTL008: WebGL2 SwiftShader guard
    for match in _WEBGL_RENDERER_RE.finditer(js):
        open_idx = match.end() - 1
        args_str = _extract_balanced_parens(js, open_idx)
        if _WEBGL_ALPHA_TRUE_RE.search(args_str):
            ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
            _add_diag(
                diags,
                "WCTL008",
                "ERROR",
                ln,
                col,
                "`WebGLRenderer({ alpha: true })` triggers severe SwiftShader software compositing penalties",
                "Use an opaque 720p antialiased `WebGLRenderer({ alpha: false, antialias: true })` canvas under a 1080p DOM HUD.",
            )
    for match in _UNREAL_BLOOM_RE.finditer(js):
        ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
        _add_diag(
            diags,
            "WCTL008",
            "ERROR",
            ln,
            col,
            "`UnrealBloomPass` is banned in WebScene due to SwiftShader GPU frame-time penalties",
            "Remove `UnrealBloomPass`; V6 themes disable optical bloom in favor of clean matte contrast.",
        )

    # WCTL004: Removed legacy dark-void CSS vars, presets & banned hexes inside JS
    for match in _REMOVED_LEGACY_CSS_VAR_RE.finditer(js):
        ln, col = _offset_to_line_col(js, match.start(), base_line, base_col)
        _add_diag(
            diags,
            "WCTL004",
            "ERROR",
            ln,
            col,
            f"Removed legacy CSS token `{match.group(0)}` referenced in WebScene script",
            "Use `--ctl-bg-canvas` / `--ctl-surface` / `--ctl-scrim` from `https://ctl.local/tokens.css`.",
        )
    all_banned_hexes = BANNED_LEGACY_HEXES | BANNED_LEGACY_ACCENT_HEXES
    for hm in _HEX_LITERAL_RE.finditer(js):
        raw_hex = hm.group(0)
        norm_hex = _normalize_hex_to_rrggbb(raw_hex)
        if norm_hex in all_banned_hexes:
            ln, col = _offset_to_line_col(js, hm.start(), base_line, base_col)
            _add_diag(
                diags,
                "WCTL004",
                "ERROR",
                ln,
                col,
                f"Removed legacy dark-void/neon hex `{raw_hex}` forbidden in WebScene script",
                "Read active V6 theme colors from CSS custom properties (`getComputedStyle(document.documentElement)`) or `window.__ctlData`.",
            )
    js_low = js.lower()
    for preset in REMOVED_LEGACY_PRESETS:
        idx = js_low.find(preset)
        if idx != -1:
            ln, col = _offset_to_line_col(js, idx, base_line, base_col)
            _add_diag(
                diags,
                "WCTL004",
                "ERROR",
                ln,
                col,
                f"Removed legacy preset `{preset}` is forbidden in V6 WebScenes",
                "Use one of the 3 V6 themes (`warm_chalkboard`, `engineering_vellum`, `editorial_broadsheet`).",
            )

    return has_set_time


def lint_web_source(
    html_text: str,
    *,
    path: str | Path | None = None,
    audio_manifest: str | Path | None = None,
    theme_id: str | None = None,
) -> WebLintReport:
    """Lint WebScene HTML source against static rules ``WCTL001``–``WCTL008`` (100% stdlib)."""
    path_str = str(path) if path is not None else "<memory>"
    report = WebLintReport(path=path_str)
    if "\x00" in html_text:
        report.syntax_error = "ValueError: source HTML contains null byte"
        return report

    collector = _WebSceneHTMLCollector()
    try:
        collector.feed(html_text)
        collector.close()
    except Exception as exc:  # noqa: BLE001
        report.syntax_error = f"HTML parse error: {exc}"
        return report

    scene_path = Path(path) if path is not None and str(path) != "<memory>" else None
    manifest_cues = _resolve_audio_manifest_cues(scene_path, audio_manifest)
    (
        resolved_theme_id,
        polarity,
        code_polarity,
        allowed_hexes,
        canvas_bg,
        surface_code,
        theme_css_vars,
        theme_error,
    ) = _resolve_web_scene_theme(
        scene_path,
        theme_id=theme_id,
        html_data_theme=collector.html_data_theme,
    )
    flagged_off_palette: set[str] = set()
    diags: list[WebLintDiagnostic] = []

    if theme_error:
        _add_diag(
            diags,
            "WCTL004",
            "ERROR",
            1,
            0,
            theme_error,
            "Configure one of the 3 V6 themes (`warm_chalkboard`, `engineering_vellum`, `editorial_broadsheet`).",
        )

    # Check raw HTML attributes / markup for removed legacy preset strings
    html_low = html_text.lower()
    for preset in REMOVED_LEGACY_PRESETS:
        idx = html_low.find(preset)
        if idx != -1 and not theme_error:
            ln, col = _offset_to_line_col(html_text, idx, 1, 0)
            _add_diag(
                diags,
                "WCTL004",
                "ERROR",
                ln,
                col,
                f"Removed legacy preset `{preset}` is forbidden in V6 WebScenes",
                "Use `warm_chalkboard`, `engineering_vellum`, or `editorial_broadsheet`.",
            )

    # Check HTML URL attributes (WCTL002 & WCTL005 remote font links)
    for ln, col, tag, attr, val in collector.url_attrs:
        low_val = val.lower()
        if low_val.startswith(("http://", "https://")):
            if not _is_allowed_url(val):
                _add_diag(
                    diags,
                    "WCTL002",
                    "ERROR",
                    ln,
                    col,
                    f"External URL `{val}` in `<{tag} {attr}=...>` forbidden in offline WebScene",
                    "Serve all scripts, styles, fonts, and media strictly from `https://ctl.local/`.",
                )
            if _REMOTE_FONT_HOST_RE.search(val):
                _add_diag(
                    diags,
                    "WCTL005",
                    "ERROR",
                    ln,
                    col,
                    f"Remote web font stylesheet/asset `{val}` forbidden",
                    "Use bundled local fonts via `https://ctl.local/fonts/`.",
                )
        elif low_val.startswith("//"):
            _add_diag(
                diags,
                "WCTL002",
                "ERROR",
                ln,
                col,
                f"Protocol-relative external URL `{val}` in `<{tag} {attr}=...>` forbidden",
                "Serve all resources strictly from `https://ctl.local/`.",
            )
            if _REMOTE_FONT_HOST_RE.search(val):
                _add_diag(
                    diags,
                    "WCTL005",
                    "ERROR",
                    ln,
                    col,
                    f"Remote web font URL `{val}` forbidden",
                    "Use bundled local fonts via `https://ctl.local/fonts/`.",
                )

    # Check <style> blocks and inline style="..." attributes
    has_bg_canvas_css = False
    for ln, col, css in collector.style_blocks:
        if _check_css_block(
            css,
            ln,
            col,
            theme_id=resolved_theme_id,
            polarity=polarity,
            code_polarity=code_polarity,
            canvas_bg=canvas_bg,
            surface_code=surface_code,
            theme_css_vars=theme_css_vars,
            allowed_hexes=allowed_hexes,
            flagged_off_palette=flagged_off_palette,
            diags=diags,
        ):
            has_bg_canvas_css = True

    for ln, col, selector_ctx, css in collector.inline_style_entries:
        if _check_css_block(
            css,
            ln,
            col,
            theme_id=resolved_theme_id,
            polarity=polarity,
            code_polarity=code_polarity,
            canvas_bg=canvas_bg,
            surface_code=surface_code,
            theme_css_vars=theme_css_vars,
            allowed_hexes=allowed_hexes,
            flagged_off_palette=flagged_off_palette,
            diags=diags,
            inline_selector=selector_ctx,
        ):
            has_bg_canvas_css = True

    # WCTL004 (banned legacy hexes) & WCTL005 (off-palette WARNING) on SVG fill/stroke
    all_banned_hexes = BANNED_LEGACY_HEXES | BANNED_LEGACY_ACCENT_HEXES
    for ln, col, attr, val in collector.svg_color_attrs:
        for hm in _HEX_LITERAL_RE.finditer(val):
            raw_hex = hm.group(0)
            norm_hex = _normalize_hex_to_rrggbb(raw_hex)
            if norm_hex is None:
                continue
            if norm_hex in all_banned_hexes:
                _add_diag(
                    diags,
                    "WCTL004",
                    "ERROR",
                    ln,
                    col,
                    f"Removed legacy dark-void/neon SVG `{attr}` hex `{raw_hex}` forbidden in V6",
                    "Use active V6 theme colors or CSS custom properties from `https://ctl.local/tokens.css`.",
                )
                continue
            if norm_hex in allowed_hexes or norm_hex in flagged_off_palette:
                continue
            flagged_off_palette.add(norm_hex)
            _add_diag(
                diags,
                "WCTL005",
                "WARNING",
                ln,
                col,
                f"Hardcoded off-palette SVG `{attr}` hex color `{raw_hex}` not in active theme `{resolved_theme_id}`",
                "Use palette hex values or CSS custom properties from `https://ctl.local/tokens.css`.",
            )

    # Check <script> blocks
    has_ctl_set_time = False
    for ln, col, js in collector.script_blocks:
        if _check_js_block(
            js,
            ln,
            col,
            manifest_cues=manifest_cues,
            diags=diags,
        ):
            has_ctl_set_time = True

    # WCTL004: Required WebScene contract hooks
    if not has_ctl_set_time:
        _add_diag(
            diags,
            "WCTL004",
            "ERROR",
            1,
            0,
            "Missing `window.__ctlSetTime` definition required by WebScene virtual-clock renderer",
            "Define `window.__ctlSetTime = (t) => { ... };` (or async) in a `<script>` block.",
        )
    if "scene-root" not in collector.element_ids and "motion-root" not in collector.element_ids:
        _add_diag(
            diags,
            "WCTL004",
            "ERROR",
            1,
            0,
            "Missing root container `#scene-root` (or `#motion-root`)",
            'Add `<div id="scene-root">...</div>` as the canonical WebScene stage root.',
        )
    if not collector.has_tokens_css_link and not has_bg_canvas_css:
        _add_diag(
            diags,
            "WCTL004",
            "ERROR",
            1,
            0,
            "Missing `ctl_tokens` CSS inclusion (`tokens.css` link or `--ctl-bg-canvas` custom property)",
            'Include `<link rel="stylesheet" href="https://ctl.local/tokens.css">` in `<head>`.',
        )

    # WCTL006: Standalone & ASCII text hygiene on visible non-code/pre text nodes
    for ln, col, text in collector.visible_texts:
        leak = _WCTL006_LEAK_RE.search(text)
        if leak:
            hit_ln, hit_col = _offset_to_line_col(text, leak.start(), ln, col)
            _add_diag(
                diags,
                "WCTL006",
                "ERROR",
                hit_ln,
                hit_col,
                f"Standalone visual leak `{leak.group(0)}` in WebScene text breaks YouTube self-containment",
                "Remove book/chapter/figure/page/further-reading/study-sheet references from on-screen visuals.",
            )
        op = _WCTL006_ASCII_OP_RE.search(text)
        if op:
            hit_ln, hit_col = _offset_to_line_col(text, op.start(), ln, col)
            _add_diag(
                diags,
                "WCTL006",
                "ERROR",
                hit_ln,
                hit_col,
                f"Raw ASCII comparison/arrow token `{op.group(0)}` in rendered WebScene text",
                "Replace with typographic Unicode (`≤`, `≥`, `≠`, `→`, `←`, `↔`, `⇒`), KaTeX, or wrap code in `<code>`/`<pre>`.",
            )

    # WCTL007: Validate data-cue="..." HTML attributes against audio manifest
    if manifest_cues is not None:
        avail = ", ".join(sorted(manifest_cues)) or "<none>"
        for ln, col, cue_id in collector.data_cues:
            if cue_id not in manifest_cues:
                _add_diag(
                    diags,
                    "WCTL007",
                    "ERROR",
                    ln,
                    col,
                    f"Unknown audio cue `{cue_id}` in `data-cue` attribute (available: {avail})",
                    "Match cue IDs in `03_audio/<scene_id>_audio_manifest.json`.",
                )

    report.diagnostics = sorted(
        diags,
        key=lambda d: (0 if d.severity == "ERROR" else 1, d.line, d.col, d.rule_id),
    )
    return report


def lint_web_file(
    path: str | Path,
    *,
    audio_manifest: str | Path | None = None,
    theme_id: str | None = None,
) -> WebLintReport:
    """Read and lint a ``scene.html`` file against ``WCTL001``–``WCTL008``."""
    target = Path(path)
    html_text = target.read_text(encoding="utf-8")
    return lint_web_source(
        html_text,
        path=target,
        audio_manifest=audio_manifest,
        theme_id=theme_id,
    )


# ---------------------------------------------------------------------------
# Stage 2: Runtime DOM Geometry & Determinism Gate C (Lazy NumPy/PIL)
# ---------------------------------------------------------------------------

_DOM_GATE_C_PROBE_JS = """(cfg) => {
  const root = document.querySelector('#scene-root, #motion-root') || document.documentElement;
  const scrollWidth = root.scrollWidth;
  const clientWidth = root.clientWidth || cfg.widthPx;
  const scrollHeight = root.scrollHeight;
  const clientHeight = root.clientHeight || cfg.heightPx;

  const isVisible = (el) => {
    if (!el || el.nodeType !== 1) return false;
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const cs = window.getComputedStyle(cur);
      if (cs.display === 'none' || cs.visibility === 'hidden') return false;
      const op = parseFloat(cs.opacity);
      if (!Number.isNaN(op) && op <= 0.05) return false;
      cur = cur.parentElement;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0.5 && r.height > 0.5;
  };

  const describeEl = (el) => {
    const tag = el.tagName.toLowerCase();
    const id = el.id ? '#' + el.id : '';
    const anchor = el.getAttribute('data-anchor') ? `[data-anchor="${el.getAttribute('data-anchor')}"]` : '';
    const cls = typeof el.className === 'string' && el.className.trim()
      ? '.' + el.className.trim().split(/\\s+/).slice(0, 2).join('.')
      : '';
    return tag + id + cls + anchor;
  };

  // 1. Overflow
  const overflowViolations = [];
  if (scrollWidth > clientWidth + 1) {
    overflowViolations.push({
      axis: 'x',
      scroll: scrollWidth,
      client: clientWidth,
      overflow_px: scrollWidth - clientWidth,
    });
  }
  if (scrollHeight > clientHeight + 1) {
    overflowViolations.push({
      axis: 'y',
      scroll: scrollHeight,
      client: clientHeight,
      overflow_px: scrollHeight - clientHeight,
    });
  }

  // 2. Caption safe-zone check
  const captionSelector = '[data-no-overlap], [data-hud], [data-callout], h1, h2, .katex-display';
  const captionViolations = [];
  for (const el of document.querySelectorAll(captionSelector)) {
    if (!isVisible(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.bottom > cfg.captionSafeY) {
      captionViolations.push({
        element: describeEl(el),
        bottom_px: Math.round(r.bottom * 100) / 100,
        limit_px: Math.round(cfg.captionSafeY * 100) / 100,
        intrusion_px: Math.round((r.bottom - cfg.captionSafeY) * 100) / 100,
      });
    }
  }

  // 3. Pairwise [data-no-overlap] check (excluding ancestor/descendant pairs)
  const noOverlapEls = Array.from(document.querySelectorAll('[data-no-overlap]')).filter(isVisible);
  const overlapViolations = [];
  for (let i = 0; i < noOverlapEls.length; i++) {
    const a = noOverlapEls[i];
    const ra = a.getBoundingClientRect();
    const areaA = ra.width * ra.height;
    for (let j = i + 1; j < noOverlapEls.length; j++) {
      const b = noOverlapEls[j];
      if (a.contains(b) || b.contains(a)) continue;
      const rb = b.getBoundingClientRect();
      const ix = Math.max(0, Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left));
      const iy = Math.max(0, Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top));
      const inter = ix * iy;
      if (inter <= 0) continue;
      const areaB = rb.width * rb.height;
      const union = areaA + areaB - inter;
      const minArea = Math.min(areaA, areaB);
      const iou = union > 0 ? inter / union : 0;
      const iomin = minArea > 0 ? inter / minArea : 0;
      if (iou > 0.02 || iomin > 0.05) {
        overlapViolations.push({
          element_a: describeEl(a),
          element_b: describeEl(b),
          iou: Math.round(iou * 10000) / 10000,
          iomin: Math.round(iomin * 10000) / 10000,
        });
      }
    }
  }

  // 4. Typography floor check
  const typographyViolations = [];
  for (const el of document.querySelectorAll('.ctl-body, p, .callout-label')) {
    if (!isVisible(el)) continue;
    if (el.closest('code, pre, .xterm')) continue;
    if (!(el.textContent || '').trim()) continue;
    const fs = parseFloat(window.getComputedStyle(el).fontSize);
    if (!Number.isNaN(fs) && fs < cfg.minBodyPx - 0.05) {
      typographyViolations.push({
        kind: 'body',
        element: describeEl(el),
        font_size_px: Math.round(fs * 100) / 100,
        min_px: Math.round(cfg.minBodyPx * 100) / 100,
      });
    }
  }
  for (const el of document.querySelectorAll('.xterm, code, pre')) {
    if (!isVisible(el)) continue;
    if (!el.classList.contains('xterm') && !(el.textContent || '').trim()) continue;
    const fs = parseFloat(window.getComputedStyle(el).fontSize);
    if (!Number.isNaN(fs) && fs < cfg.minMonoPx - 0.05) {
      typographyViolations.push({
        kind: 'mono',
        element: describeEl(el),
        font_size_px: Math.round(fs * 100) / 100,
        min_px: Math.round(cfg.minMonoPx * 100) / 100,
      });
    }
  }

  return {
    overflow: overflowViolations,
    caption_safe_zone: captionViolations,
    overlap: overlapViolations,
    typography: typographyViolations,
  };
}"""


def _collect_sample_timestamps(
    cues: Mapping[str, float] | Sequence[float] | None,
    duration_s: float,
) -> list[float]:
    dur = max(0.0, float(duration_s))
    raw: list[float] = [0.0, 0.5 * dur, max(0.0, dur - 0.1)]
    if isinstance(cues, Mapping):
        cue_vals = list(cues.values())
    elif cues is not None:
        cue_vals = list(cues)
    else:
        cue_vals = []
    for val in cue_vals:
        try:
            t_cue = float(val)
        except (TypeError, ValueError):
            continue
        t_sample = min(dur, max(0.0, t_cue + 0.35))
        raw.append(t_sample)

    dedup = sorted({round(t, 4) for t in raw})
    return dedup


def run_dom_gate_c(
    page: Any,
    *,
    cues: Mapping[str, float] | Sequence[float] | None = None,
    duration_s: float,
    width_px: int,
    height_px: int,
    scene_id: str | None = None,
) -> dict[str, Any]:
    """Run Playwright runtime DOM geometry & 2-pass seek determinism Gate C.

    Strictly lazy-imports ``numpy`` and ``PIL`` inside this function so the module's
    top-level imports remain 100% Python stdlib for ``uv run --no-project`` hooks.
    """
    import numpy as np
    from PIL import Image

    dur = max(0.0, float(duration_s))
    w_px = int(width_px)
    h_px = int(height_px)
    scale = h_px / 1080.0
    caption_safe_y_px = (925.0 / 1080.0) * float(h_px)
    min_body_px = 24.0 * scale
    min_mono_px = 17.0 * scale

    sampled_ts = _collect_sample_timestamps(cues, dur)
    probe_cfg = {
        "widthPx": w_px,
        "heightPx": h_px,
        "captionSafeY": caption_safe_y_px,
        "minBodyPx": min_body_px,
        "minMonoPx": min_mono_px,
    }

    overflow_all: list[dict[str, Any]] = []
    caption_all: list[dict[str, Any]] = []
    overlap_all: list[dict[str, Any]] = []
    typography_all: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    def _seek(t_val: float) -> None:
        page.evaluate(
            "async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }",
            float(t_val),
        )

    for t_s in sampled_ts:
        _seek(t_s)
        probe = page.evaluate(_DOM_GATE_C_PROBE_JS, probe_cfg)
        for item in probe.get("overflow", []):
            rec = {"kind": "DOM_OVERFLOW", "t": t_s, **item}
            overflow_all.append(rec)
            errors.append(rec)
        for item in probe.get("caption_safe_zone", []):
            rec = {"kind": "CAPTION_ZONE_INTRUSION", "t": t_s, **item}
            caption_all.append(rec)
            errors.append(rec)
        for item in probe.get("overlap", []):
            rec = {"kind": "DOM_OVERLAP", "t": t_s, **item}
            overlap_all.append(rec)
            errors.append(rec)
        for item in probe.get("typography", []):
            rec = {"kind": "TYPOGRAPHY_FLOOR", "t": t_s, **item}
            typography_all.append(rec)
            errors.append(rec)

    # 2-Pass Seek Determinism Check: 0.0 -> 0.9*dur -> 0.5*dur (A) vs repeat (B)
    t_high = round(0.9 * dur, 4)
    t_mid = round(0.5 * dur, 4)

    _seek(0.0)
    _seek(t_high)
    _seek(t_mid)
    png_a = page.screenshot(type="png")

    _seek(0.0)
    _seek(t_high)
    _seek(t_mid)
    png_b = page.screenshot(type="png")

    arr_a = np.asarray(Image.open(io.BytesIO(png_a)).convert("RGB"), dtype=np.int16)
    arr_b = np.asarray(Image.open(io.BytesIO(png_b)).convert("RGB"), dtype=np.int16)

    if arr_a.shape != arr_b.shape:
        det_passed = False
        p99_9 = 255
        mean_diff = 255.0
        max_diff = 255
        errors.append(
            {
                "kind": "SEEK_NONDETERMINISM",
                "t": t_mid,
                "detail": f"Screenshot shape mismatch: {arr_a.shape} vs {arr_b.shape}",
            }
        )
    else:
        diff = np.abs(arr_a - arr_b)
        p99_9 = int(np.percentile(diff, 99.9))
        mean_diff = float(diff.mean())
        max_diff = int(diff.max())
        det_passed = p99_9 <= 2 and mean_diff <= 0.15
        if not det_passed:
            errors.append(
                {
                    "kind": "SEEK_NONDETERMINISM",
                    "t": t_mid,
                    "p99_9_diff": p99_9,
                    "mean_diff": round(mean_diff, 6),
                    "max_diff": max_diff,
                }
            )

    return {
        "schema_version": "1.0",
        "scene_id": scene_id,
        "width_px": w_px,
        "height_px": h_px,
        "duration_s": dur,
        "caption_safe_y_px": round(caption_safe_y_px, 2),
        "sampled_timestamps": sampled_ts,
        "passed": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "checks": {
            "overflow": {
                "passed": len(overflow_all) == 0,
                "violations": overflow_all,
            },
            "caption_safe_zone": {
                "passed": len(caption_all) == 0,
                "violations": caption_all,
            },
            "overlap": {
                "passed": len(overlap_all) == 0,
                "violations": overlap_all,
            },
            "typography": {
                "passed": len(typography_all) == 0,
                "violations": typography_all,
            },
            "determinism": {
                "passed": det_passed,
                "t_mid": t_mid,
                "p99_9_diff": p99_9,
                "mean_diff": round(mean_diff, 6),
                "max_diff": max_diff,
            },
        },
    }


# ---------------------------------------------------------------------------
# Standalone CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lint_web_scene.py",
        description="Stdlib-only static WebScene linter (WCTL001-WCTL008) & DOM Gate C.",
    )
    parser.add_argument(
        "scene_html",
        type=Path,
        help="Path to 04_scenes/<scene_id>/scene.html.",
    )
    parser.add_argument(
        "--audio-manifest",
        type=Path,
        default=None,
        help="Optional explicit path to 03_audio/<scene_id>_audio_manifest.json.",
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

    if not args.scene_html.is_file():
        err = {
            "passed": False,
            "error_count": 1,
            "syntax_error": f"File not found: {args.scene_html}",
        }
        if args.as_json:
            print(json.dumps(err, indent=2))
        else:
            print(f"FAIL: File not found: {args.scene_html}", file=sys.stderr)
        return 2

    try:
        report = lint_web_file(
            args.scene_html,
            audio_manifest=args.audio_manifest,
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
