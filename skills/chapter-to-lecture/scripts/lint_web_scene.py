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
      and `ctl_tokens` CSS inclusion (`tokens.css` or `--ctl-bg-void`).
    - WCTL005 (ERROR; off-palette hex WARNING): Ban bright/white background overrides and remote
      web fonts; warn on hardcoded hex colors outside `ctl_tokens.json`.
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

FALLBACK_CTL_TOKEN_HEXES: frozenset[str] = frozenset(
    {
        "#000000",
        "#06090F",
        "#030509",
        "#0B111C",
        "#04060A",
        "#0D1117",
        "#131924",
        "#0B0F17",
        "#161B22",
        "#30363D",
        "#010101",
        "#05080E",
        "#58C4DD",
        "#FFFF00",
        "#5CD0B3",
        "#83C167",
        "#FC6255",
        "#FF862F",
        "#F0AC5F",
        "#9A72AC",
        "#D147BD",
        "#FFFFFF",
        "#DDDDDD",
        "#BBBBBB",
        "#888888",
        "#444444",
        "#222222",
        "#F0F6FC",
        "#9BA3B0",
    }
)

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

# WCTL004: Required hooks
_CTL_SET_TIME_DEF_RE = re.compile(
    r"(?:window|globalThis)\s*\.\s*__ctlSetTime\s*="
    r"|Object\s*\.\s*defineProperty\s*\(\s*(?:window|globalThis)\s*,\s*['\"]__ctlSetTime['\"]"
)
_CTL_BG_VOID_RE = re.compile(r"--ctl-bg-void\b")

# WCTL005: Bright/white backgrounds, remote fonts, off-palette hexes
_CSS_BG_DECL_RE = re.compile(
    r"(?<![a-zA-Z0-9_-])background(?:-color)?\s*:\s*([^;{}]+)",
    re.IGNORECASE,
)
_BRIGHT_NAMED_COLORS_RE = re.compile(
    r"\b(?:white|ivory|snow|ghostwhite|whitesmoke|floralwhite|seashell|beige|"
    r"linen|antiquewhite|oldlace|cornsilk|aliceblue|azure|mintcream|honeydew|"
    r"lavenderblush|lightyellow|papayawhip|blanchedalmond|cream)\b",
    re.IGNORECASE,
)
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
# Pure-Stdlib Helpers (Token Palette, Comment Stripping, HTML Parsing)
# ---------------------------------------------------------------------------


def _load_allowed_token_hexes() -> frozenset[str]:
    """Load uppercase ``#RRGGBB`` color set from ``ctl_tokens.json`` using stdlib only."""
    candidates: list[Path] = []
    for env_key in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            candidates.append(
                Path(env_val).expanduser().resolve()
                / "skills"
                / "chapter-to-lecture"
                / "assets"
                / "ctl_tokens.json"
            )
    candidates.append(Path(__file__).resolve().parents[1] / "assets" / "ctl_tokens.json")

    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        colors: set[str] = set()
        for section in ("surfaces", "palette"):
            block = data.get(section)
            if isinstance(block, dict):
                for val in block.values():
                    if isinstance(val, str):
                        norm = _normalize_hex_to_rrggbb(val)
                        if norm:
                            colors.add(norm)
        if colors:
            return frozenset(colors)

    return FALLBACK_CTL_TOKEN_HEXES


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


def _is_bright_white_rgb(r: int, g: int, b: int) -> bool:
    """Return True for white / off-white / cream / light-grey bright backgrounds.

    Saturated canonical accents (e.g. YELLOW #FFFF00, CORAL #FC6255, GOLD #F0AC5F)
    have low minimum channel values and are NOT flagged as bright white backgrounds.
    """
    luma = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    return min(r, g, b) >= 200 and luma >= 0.75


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
        self.url_attrs: list[tuple[int, int, str, str, str]] = []  # (line, col, tag, attr, val)
        self.inline_styles: list[tuple[int, int, str]] = []  # (line, col, css)
        self.svg_color_attrs: list[tuple[int, int, str, str]] = []  # (line, col, attr, val)
        self.data_cues: list[tuple[int, int, str]] = []  # (line, col, cue_id)
        self.script_blocks: list[tuple[int, int, str]] = []  # (line, col, js)
        self.style_blocks: list[tuple[int, int, str]] = []  # (line, col, css)
        self.visible_texts: list[tuple[int, int, str]] = []  # (line, col, text)

        self._tag_depths: dict[str, int] = {}
        self._cur_raw_tag: str | None = None
        self._cur_raw_start: tuple[int, int] = (1, 0)
        self._cur_raw_chunks: list[str] = []

    def _in_non_text_tag(self) -> bool:
        return any(self._tag_depths.get(tag, 0) > 0 for tag in _NON_TEXT_TAGS)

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
            if kl == "style" and val.strip():
                self.inline_styles.append((line, col, val))
            if kl in ("fill", "stroke") and val.strip():
                self.svg_color_attrs.append((line, col, kl, val.strip()))
            if kl == "data-cue" and val.strip():
                self.data_cues.append((line, col, val.strip()))
            if kl.startswith("on") and val.strip():
                self.script_blocks.append((line, col, val))

        if t == "link":
            href = attr_map.get("href", "").strip().lower()
            if href.endswith("/tokens.css") or href == "tokens.css":
                self.has_tokens_css_link = True

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        self.handle_starttag(tag, attrs)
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
    allowed_hexes: frozenset[str],
    flagged_off_palette: set[str],
    diags: list[WebLintDiagnostic],
) -> bool:
    """Lint one CSS block (or inline style) for WCTL002, WCTL003, WCTL005.

    Returns True if ``--ctl-bg-void`` was observed in this CSS block.
    """
    css = _strip_css_comments(css_raw)
    has_bg_void = bool(_CTL_BG_VOID_RE.search(css))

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

    # WCTL005: Bright/white background overrides (ERROR)
    bright_bg_hexes: set[str] = set()
    for bg_match in _CSS_BG_DECL_RE.finditer(css):
        val = bg_match.group(1)
        ln, col = _offset_to_line_col(css, bg_match.start(), base_line, base_col)
        bright_hit: str | None = None

        named = _BRIGHT_NAMED_COLORS_RE.search(val)
        if named:
            bright_hit = named.group(0)

        if bright_hit is None:
            for hm in _HEX_LITERAL_RE.finditer(val):
                raw_hex = hm.group(0)
                if _hex_alpha_fraction(raw_hex) < 0.5:
                    continue
                norm_hex = _normalize_hex_to_rrggbb(raw_hex)
                if norm_hex is None:
                    continue
                r = int(norm_hex[1:3], 16)
                g = int(norm_hex[3:5], 16)
                b = int(norm_hex[5:7], 16)
                if _is_bright_white_rgb(r, g, b):
                    bright_hit = raw_hex
                    bright_bg_hexes.add(norm_hex)
                    break

        if bright_hit is None:
            for rm in _RGB_FUNC_RE.finditer(val):
                r, g, b = int(rm.group(1)), int(rm.group(2)), int(rm.group(3))
                alpha = float(rm.group(4)) if rm.group(4) is not None else 1.0
                if alpha >= 0.5 and _is_bright_white_rgb(r, g, b):
                    bright_hit = rm.group(0)
                    break

        if bright_hit is not None:
            _add_diag(
                diags,
                "WCTL005",
                "ERROR",
                ln,
                col,
                f"Bright/white background override (`{bright_hit}`) violates obsidian Visual Bible lock",
                "Use obsidian surfaces from `ctl_tokens.json` (`var(--ctl-bg-void)`, `var(--ctl-card-bg)`).",
            )

    # WCTL005: Hardcoded hex colors outside ctl_tokens.json (WARNING)
    for hm in _HEX_LITERAL_RE.finditer(css):
        raw_hex = hm.group(0)
        norm_hex = _normalize_hex_to_rrggbb(raw_hex)
        if norm_hex is None or norm_hex in allowed_hexes or norm_hex in bright_bg_hexes:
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
            f"Hardcoded off-palette hex color `{raw_hex}` not in `ctl_tokens.json`",
            "Use CSS custom properties from `https://ctl.local/tokens.css` (`var(--ctl-...)`).",
        )

    return has_bg_void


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
            "Remove `UnrealBloomPass` and rely on Step-4 FFmpeg luminance bloom.",
        )

    return has_set_time


def lint_web_source(
    html_text: str,
    *,
    path: str | Path | None = None,
    audio_manifest: str | Path | None = None,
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
    allowed_hexes = _load_allowed_token_hexes()
    flagged_off_palette: set[str] = set()
    diags: list[WebLintDiagnostic] = []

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
    has_bg_void_css = False
    for ln, col, css in collector.style_blocks:
        if _check_css_block(
            css,
            ln,
            col,
            allowed_hexes=allowed_hexes,
            flagged_off_palette=flagged_off_palette,
            diags=diags,
        ):
            has_bg_void_css = True

    for ln, col, css in collector.inline_styles:
        if _check_css_block(
            css,
            ln,
            col,
            allowed_hexes=allowed_hexes,
            flagged_off_palette=flagged_off_palette,
            diags=diags,
        ):
            has_bg_void_css = True

    # WCTL005: Check SVG fill/stroke hex attributes against ctl_tokens.json
    for ln, col, attr, val in collector.svg_color_attrs:
        for hm in _HEX_LITERAL_RE.finditer(val):
            raw_hex = hm.group(0)
            norm_hex = _normalize_hex_to_rrggbb(raw_hex)
            if norm_hex is None or norm_hex in allowed_hexes or norm_hex in flagged_off_palette:
                continue
            flagged_off_palette.add(norm_hex)
            _add_diag(
                diags,
                "WCTL005",
                "WARNING",
                ln,
                col,
                f"Hardcoded off-palette SVG `{attr}` hex color `{raw_hex}` not in `ctl_tokens.json`",
                "Use palette hex values or CSS custom properties from `ctl_tokens.json`.",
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
    if not collector.has_tokens_css_link and not has_bg_void_css:
        _add_diag(
            diags,
            "WCTL004",
            "ERROR",
            1,
            0,
            "Missing `ctl_tokens` CSS inclusion (`tokens.css` link or `--ctl-bg-void` custom property)",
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
) -> WebLintReport:
    """Read and lint a ``scene.html`` file against ``WCTL001``–``WCTL008``."""
    target = Path(path)
    html_text = target.read_text(encoding="utf-8")
    return lint_web_source(html_text, path=target, audio_manifest=audio_manifest)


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
        report = lint_web_file(args.scene_html, audio_manifest=args.audio_manifest)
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
