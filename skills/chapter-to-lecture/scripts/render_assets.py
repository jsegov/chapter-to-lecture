"""Build-time static asset compiler for ``chapter-to-lecture`` (Stage 4).

Compiles ``director_storyboard.json`` ``scenes[].assets[]`` into content-addressed
3x transparent dark-mode RGBA PNGs + unified v1.0 ``AssetAnchorsManifest`` JSONs
under ``04_scenes/<scene_id>/assets/`` via three 100% local producers:
  1. ``html_card`` — Playwright reusing local Chrome (``channel="chrome"`` -> ``msedge``
     -> ``chromium-headless-shell``) + Jinja2 + Pygments + offline ``file://`` static ``.ttf`` fonts.
  2. ``d2_diagram`` — ``d2lang v0.12.1`` (TALA layout, theme 201, native Go PNG,
     ``--stdout-format=json`` + SVG ``viewBox`` zero-drift coordinate projection).
  3. ``mpl_chart`` — Matplotlib + Seaborn (``3b1b_dark.mplstyle``, 300 DPI,
     ``transparent=True``, ``layout="constrained"``, exact ``ax.transData`` anchors).

CLI usage:
    python render_assets.py --workspace <dir> --scenes all|<ids>
        [--spec-file <specs.json>] [--card-engine playwright|takumi] [--force] [--json]
"""

from __future__ import annotations

import argparse
import contextlib
import difflib
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.util import ClassNotFound

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from schemas import (
    AssetAnchorsManifest,
    AssetCacheRecord,
    AssetQaChecks,
    CanvasPx,
    NormalizedBox,
    canonical_sha256,
    compute_asset_spec_hash,
    compute_assets_bundle_hash,
    file_sha256,
    load_project_manifest,
    save_json_atomic,
    save_project_manifest,
    short_hash,
)

# ---------------------------------------------------------------------------
# Exceptions & Path Resolution
# ---------------------------------------------------------------------------


class AssetRenderError(RuntimeError):
    """Base error raised when an asset fails compilation or QA."""


class CardOverflowError(AssetRenderError):
    """Raised when an HTML card overflows ``#card-root`` or has a zero-size anchor."""


class MissingAnchorError(AssetRenderError):
    """Raised when ``expected_anchors`` or ``expected_routes`` are missing from output."""


def resolve_plugin_root() -> Path:
    for env_var in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        root = os.environ.get(env_var)
        if root and Path(root).is_dir():
            return Path(root).resolve()
    return Path(__file__).resolve().parents[3]


def resolve_fonts_dir() -> Path:
    return resolve_plugin_root() / "assets" / "fonts"


def resolve_templates_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "templates"


def _compute_font_dir_hash(fonts_dir: Path) -> str:
    entries = {p.name: file_sha256(p) for p in sorted(fonts_dir.glob("*.ttf"))}
    return canonical_sha256(entries)


def _clamp01(val: float) -> float:
    return max(0.0, min(1.0, float(val)))


def _atomic_link_or_copy(src: Path, dst: Path) -> None:
    """Publish stable ``<asset_id>.png`` / ``.anchors.json`` pointing to versioned cache."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f"{dst.name}.tmp.{os.getpid()}")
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


# ---------------------------------------------------------------------------
# Pluggable CardRenderer Protocol & Playwright Backend
# ---------------------------------------------------------------------------


class CardRenderer(Protocol):
    """Pluggable HTML-to-PNG + DOM anchor extractor protocol."""

    def render_card(
        self,
        html: str,
        *,
        width_px: int,
        dpr: int,
        out_png: Path,
        expected_anchors: list[str],
    ) -> dict[str, Any]: ...

    def close(self) -> None: ...


class PlaywrightCardRenderer:
    """Playwright Chromium renderer reusing system Chrome (zero extra download)."""

    def __init__(self) -> None:
        self._pw: Any = None
        self._browser: Any = None
        self.browser_channel: str | None = None

    def _ensure_browser(self) -> Any:
        if self._browser is not None:
            return self._browser
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        launch_attempts: list[tuple[str, dict[str, Any]]] = [
            ("chrome", {"channel": "chrome", "headless": True}),
            ("msedge", {"channel": "msedge", "headless": True}),
            ("chromium-headless-shell", {"headless": True}),
        ]
        last_exc: Exception | None = None
        for label, kwargs in launch_attempts:
            try:
                self._browser = self._pw.chromium.launch(**kwargs)
                self.browser_channel = label
                return self._browser
            except Exception as exc:  # noqa: BLE001  # Fallback across browser channels
                last_exc = exc
        raise AssetRenderError(
            f"Unable to launch Playwright Chromium (tried chrome, msedge, headless shell): {last_exc}"
        ) from last_exc

    def render_card(
        self,
        html: str,
        *,
        width_px: int,
        dpr: int,
        out_png: Path,
        expected_anchors: list[str],
    ) -> dict[str, Any]:
        browser = self._ensure_browser()
        context = browser.new_context(
            viewport={"width": max(width_px + 64, 800), "height": 2400},
            device_scale_factor=dpr,
        )
        page = context.new_page()
        page.route(
            "**/*",
            lambda route: (
                route.continue_()
                if route.request.url.startswith(("file://", "data:"))
                else route.abort()
            ),
        )
        with tempfile.TemporaryDirectory(prefix="ctl_card_") as tmpdir:
            html_path = Path(tmpdir) / "card.html"
            html_path.write_text(html, encoding="utf-8")
            try:
                page.goto(html_path.as_uri(), wait_until="load")
                page.evaluate("() => document.fonts.ready")

                metrics = page.evaluate(
                    """() => {
                        const root = document.querySelector('#card-root');
                        if (!root) { return { error: 'Missing #card-root element' }; }
                        const rb = root.getBoundingClientRect();
                        const overflowX = Math.max(0, Math.ceil(root.scrollWidth - root.clientWidth));
                        const overflowY = Math.max(0, Math.ceil(root.scrollHeight - root.clientHeight));
                        let maxChildRightOverflow = 0;
                        const anchors = {};
                        const zeroSize = [];
                        for (const el of root.querySelectorAll('[data-anchor]')) {
                            const key = el.getAttribute('data-anchor');
                            const r = el.getBoundingClientRect();
                            if (r.width <= 0 || r.height <= 0) {
                                zeroSize.push(key);
                                continue;
                            }
                            if (r.right > rb.right + 2) {
                                maxChildRightOverflow = Math.max(
                                    maxChildRightOverflow,
                                    Math.ceil(r.right - rb.right)
                                );
                            }
                            anchors[key] = {
                                x: (r.left - rb.left) / rb.width,
                                y: (r.top - rb.top) / rb.height,
                                w: r.width / rb.width,
                                h: r.height / rb.height,
                            };
                        }
                        return {
                            rootWidth: rb.width,
                            rootHeight: rb.height,
                            overflowX: Math.max(overflowX, maxChildRightOverflow),
                            overflowY: overflowY,
                            zeroSize: zeroSize,
                            anchors: anchors,
                        };
                    }"""
                )

                if metrics.get("error"):
                    raise AssetRenderError(str(metrics["error"]))
                if metrics["overflowX"] > 1:
                    raise CardOverflowError(
                        f"HTML card overflows #card-root horizontally by {metrics['overflowX']}px "
                        f"(width_px={width_px})."
                    )
                if metrics["zeroSize"]:
                    raise CardOverflowError(
                        f"HTML card contains zero-size [data-anchor] elements: {metrics['zeroSize']}"
                    )

                tmp_png = out_png.with_name(f"{out_png.stem}.tmp.{os.getpid()}.png")
                try:
                    page.locator("#card-root").screenshot(
                        path=str(tmp_png),
                        type="png",
                        omit_background=True,
                        animations="disabled",
                    )
                    os.replace(tmp_png, out_png)
                except BaseException:
                    tmp_png.unlink(missing_ok=True)
                    raise
            finally:
                page.close()
                context.close()

        with Image.open(out_png) as im:
            phys_w, phys_h = im.size

        norm_anchors: dict[str, dict[str, float]] = {}
        for key, raw_box in metrics["anchors"].items():
            x = _clamp01(raw_box["x"])
            y = _clamp01(raw_box["y"])
            w = _clamp01(min(raw_box["w"], 1.0 - x))
            h = _clamp01(min(raw_box["h"], 1.0 - y))
            if w > 0.0 and h > 0.0:
                norm_anchors[key] = {
                    "x": round(x, 6),
                    "y": round(y, 6),
                    "w": round(w, 6),
                    "h": round(h, 6),
                }

        return {
            "canvas_px": {
                "width": round(float(metrics["rootWidth"])),
                "height": round(float(metrics["rootHeight"])),
                "dpr": dpr,
                "physical_width": phys_w,
                "physical_height": phys_h,
            },
            "anchors": norm_anchors,
            "routes": {},
            "qa_checks": {
                "overflow_x_px": int(metrics["overflowX"]),
                "overflow_y_px": int(metrics["overflowY"]),
            },
        }

    def close(self) -> None:
        if self._browser is not None:
            self._browser.close()
            self._browser = None
        if self._pw is not None:
            self._pw.stop()
            self._pw = None


class TakumiCardRenderer:
    """Optional ``takumi-cli`` card backend seam (requires external ``takumi`` binary)."""

    def __init__(self) -> None:
        self._bin = shutil.which("takumi") or shutil.which("takumi-cli")
        if not self._bin:
            raise AssetRenderError(
                "Requested --card-engine takumi, but `takumi`/`takumi-cli` is not installed on PATH."
            )

    def render_card(
        self,
        html: str,
        *,
        width_px: int,
        dpr: int,
        out_png: Path,
        expected_anchors: list[str],
    ) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="ctl_takumi_") as tmpdir:
            html_path = Path(tmpdir) / "card.html"
            html_path.write_text(html, encoding="utf-8")
            subprocess.run(
                [
                    self._bin,
                    "image",
                    str(html_path),
                    "--width",
                    str(width_px),
                    "--dpr",
                    str(dpr),
                    "-o",
                    str(out_png),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            paint = subprocess.run(
                [self._bin, "paint", str(html_path), "--format", "json"],
                check=True,
                capture_output=True,
                text=True,
            )
            data = json.loads(paint.stdout)
        with Image.open(out_png) as im:
            phys_w, phys_h = im.size
        return {
            "canvas_px": {
                "width": round(phys_w / dpr),
                "height": round(phys_h / dpr),
                "dpr": dpr,
                "physical_width": phys_w,
                "physical_height": phys_h,
            },
            "anchors": data.get("anchors", {}),
            "routes": {},
            "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
        }

    def close(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Producer 1: HTML/CSS Template Pre-Processors (Jinja2 + Pygments + difflib)
# ---------------------------------------------------------------------------


def _apply_highlight_spans(text: str, spans: list[dict[str, Any]]) -> str:
    """Safely highlight substrings inside trace text with ``<mark data-anchor=...>``."""
    if not spans:
        return html_lib.escape(text)
    intervals: list[tuple[int, int, str, str]] = []
    for sp in spans:
        sub = str(sp.get("substring", ""))
        if not sub:
            continue
        start = text.find(sub)
        if start == -1:
            continue
        end = start + len(sub)
        intervals.append((start, end, str(sp.get("anchor_id", "")), str(sp.get("tone", "yellow"))))
    intervals.sort(key=lambda item: item[0])

    parts: list[str] = []
    cursor = 0
    for start, end, anchor_id, tone in intervals:
        if start < cursor:
            continue
        parts.append(html_lib.escape(text[cursor:start]))
        safe_tone = re.sub(r"[^a-z0-9_-]", "", tone.lower()) or "yellow"
        anchor_attr = (
            f' data-anchor="{html_lib.escape(anchor_id, quote=True)}"' if anchor_id else ""
        )
        parts.append(
            f'<mark class="hl hl-{safe_tone}"{anchor_attr}>{html_lib.escape(text[start:end])}</mark>'
        )
        cursor = end
    parts.append(html_lib.escape(text[cursor:]))
    return "".join(parts)


def _compute_word_diff_html(before: str, after: str) -> tuple[str, str, str]:
    """Build escaped ``(before_html, after_html, unified_html)`` via ``difflib.SequenceMatcher``."""
    tok_re = re.compile(r"\S+|\s+")
    a_toks = tok_re.findall(before)
    b_toks = tok_re.findall(after)
    sm = difflib.SequenceMatcher(None, a_toks, b_toks)
    b_parts: list[str] = []
    a_parts: list[str] = []
    u_parts: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        a_seg = html_lib.escape("".join(a_toks[i1:i2]))
        b_seg = html_lib.escape("".join(b_toks[j1:j2]))
        if tag == "equal":
            b_parts.append(a_seg)
            a_parts.append(b_seg)
            u_parts.append(a_seg)
        elif tag == "delete":
            b_parts.append(f'<del class="diff-del">{a_seg}</del>')
            u_parts.append(f'<del class="diff-del">{a_seg}</del>')
        elif tag == "insert":
            a_parts.append(f'<ins class="diff-ins">{b_seg}</ins>')
            u_parts.append(f'<ins class="diff-ins">{b_seg}</ins>')
        elif tag == "replace":
            b_parts.append(f'<del class="diff-del">{a_seg}</del>')
            a_parts.append(f'<ins class="diff-ins">{b_seg}</ins>')
            u_parts.append(
                f'<del class="diff-del">{a_seg}</del><ins class="diff-ins">{b_seg}</ins>'
            )
    return "".join(b_parts), "".join(a_parts), "".join(u_parts)


def _highlight_code_lines(code: str, language: str) -> list[str]:
    """Syntax-highlight code with Pygments returning per-line HTML fragments."""
    try:
        lexer = get_lexer_by_name(language or "python", stripnl=False)
    except ClassNotFound:
        lexer = TextLexer()
    formatter = HtmlFormatter(noclasses=False, linespans="line", wrapcode=False)
    rendered = highlight(code, lexer, formatter)
    # Extract inner HTML of each <span id="line-N">...</span> emitted by Pygments
    raw_lines = code.splitlines() or [""]
    matches = re.findall(r'<span id="line-\d+">(.*?)</span>(?:\r?\n|</pre>)', rendered, re.DOTALL)
    if len(matches) == len(raw_lines):
        return [m if m else "&nbsp;" for m in matches]
    # Fallback line-by-line highlight
    per_line_fmt = HtmlFormatter(noclasses=False, nowrap=True)
    return [highlight(ln, lexer, per_line_fmt).rstrip("\r\n") or "&nbsp;" for ln in raw_lines]


def _prepare_html_spec(template_name: str, spec: dict[str, Any]) -> dict[str, Any]:
    data = dict(spec)
    if template_name == "trace_review_card":
        rendered_turns = []
        for turn in data.get("turns", []):
            t = dict(turn)
            t["rendered_html"] = _apply_highlight_spans(
                str(t.get("text", "")),
                list(t.get("highlight_spans", []) or []),
            )
            rendered_turns.append(t)
        data["rendered_turns"] = rendered_turns

    elif template_name == "rubric_diff_card":
        rendered_hunks = []
        for hunk in data.get("hunks", []):
            h = dict(hunk)
            before_txt = str(h.get("before", ""))
            after_txt = str(h.get("after", ""))
            if h.get("auto_word_diff", True):
                bh, ah, uh = _compute_word_diff_html(before_txt, after_txt)
            else:
                bh = html_lib.escape(before_txt)
                ah = html_lib.escape(after_txt)
                uh = f'<del class="diff-del">{bh}</del> <ins class="diff-ins">{ah}</ins>'
            h["before_html"] = bh
            h["after_html"] = ah
            h["unified_html"] = uh
            rendered_hunks.append(h)
        data["rendered_hunks"] = rendered_hunks

    elif template_name == "code_card":
        code = str(data.get("code", ""))
        line_start = int(data.get("line_start", 1))
        highlighted = _highlight_code_lines(code, str(data.get("language", "python")))
        diff_lines = data.get("diff_lines") or {}
        added = set(diff_lines.get("added") or [])
        removed = set(diff_lines.get("removed") or [])

        line_items: list[dict[str, Any]] = []
        for offset, html_frag in enumerate(highlighted):
            lineno = line_start + offset
            diff_cls = (
                "diff-added" if lineno in added else "diff-removed" if lineno in removed else ""
            )
            line_items.append({"number": lineno, "html": html_frag, "diff_class": diff_cls})

        groups = sorted(
            data.get("groups") or [],
            key=lambda g: int(g.get("start_line", line_start)),
        )
        blocks: list[dict[str, Any]] = []
        idx = 0
        total = len(line_items)
        for grp in groups:
            g_start = int(grp["start_line"])
            g_end = int(grp["end_line"])
            pre: list[dict[str, Any]] = []
            while idx < total and line_items[idx]["number"] < g_start:
                pre.append(line_items[idx])
                idx += 1
            if pre:
                blocks.append({"group_anchor": None, "group_label": None, "lines": pre})
            in_grp: list[dict[str, Any]] = []
            while idx < total and line_items[idx]["number"] <= g_end:
                in_grp.append(line_items[idx])
                idx += 1
            if in_grp:
                blocks.append(
                    {
                        "group_anchor": grp.get("anchor_id"),
                        "group_label": grp.get("label"),
                        "lines": in_grp,
                    }
                )
        if idx < total:
            blocks.append({"group_anchor": None, "group_label": None, "lines": line_items[idx:]})
        data["rendered_blocks"] = blocks

    return data


def _render_html_card_asset(
    *,
    template_name: str,
    spec: dict[str, Any],
    width_px: int,
    dpr: int,
    out_png: Path,
    expected_anchors: list[str],
    renderer: CardRenderer,
    templates_dir: Path,
    fonts_dir: Path,
) -> dict[str, Any]:
    env = Environment(
        loader=FileSystemLoader(str(templates_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    tpl_filename = template_name if template_name.endswith(".html") else f"{template_name}.html"
    template = env.get_template(tpl_filename)
    font_uris = {p.name: p.resolve().as_uri() for p in sorted(fonts_dir.glob("*.ttf"))}
    prepared = _prepare_html_spec(template_name.removesuffix(".html"), spec)
    rendered_html = template.render(
        spec=prepared,
        width_px=width_px,
        font_uris=font_uris,
    )
    return renderer.render_card(
        rendered_html,
        width_px=width_px,
        dpr=dpr,
        out_png=out_png,
        expected_anchors=expected_anchors,
    )


# ---------------------------------------------------------------------------
# Producer 2: D2 Diagram Compiler (`d2lang v0.12.1`)
# ---------------------------------------------------------------------------

_D2_VIEWBOX_RE = re.compile(r'viewBox="(-?[\d.]+)\s+(-?[\d.]+)\s+([\d.]+)\s+([\d.]+)"')


def _parse_d2_svg_viewbox(svg_text: str) -> tuple[float, float, float, float] | None:
    """Extract the inner D2 diagram ``viewBox="(vx, vy, vw, vh)"``."""
    matches = _D2_VIEWBOX_RE.findall(svg_text)
    if len(matches) >= 2:
        vx, vy, vw, vh = (float(x) for x in matches[1])
        if vw > 0 and vh > 0:
            return vx, vy, vw, vh
    if len(matches) == 1:
        vx, vy, vw, vh = (float(x) for x in matches[0])
        if vw > 0 and vh > 0:
            return vx, vy, vw, vh
    return None


def _find_d2_binary() -> str | None:
    """Locate ``d2`` on PATH or inside the active Python environment's bin/Scripts dir."""
    d2_bin = shutil.which("d2")
    if d2_bin:
        return d2_bin
    d2_name = "d2.exe" if sys.platform == "win32" else "d2"
    for py_dir in (Path(sys.executable).parent, Path(sys.executable).resolve().parent):
        venv_d2 = py_dir / d2_name
        if venv_d2.is_file():
            return str(venv_d2)
    return None


def _render_d2_diagram_asset(
    *,
    spec: dict[str, Any],
    dpr: int,
    out_png: Path,
    templates_dir: Path,
    fonts_dir: Path,
) -> dict[str, Any]:
    d2_bin = _find_d2_binary()
    if not d2_bin:
        raise AssetRenderError("`d2` binary not found (install `d2lang>=0.12.1`).")

    d2_source = str(spec.get("d2_source", "")).strip()
    if not d2_source:
        raise AssetRenderError("d2_diagram spec requires non-empty `d2_source`.")

    preamble = ""
    if not spec.get("raw_d2", False):
        preamble_path = templates_dir / "d2_3b1b_preamble.d2"
        if preamble_path.is_file():
            preamble = preamble_path.read_text(encoding="utf-8") + "\n\n"
    full_source = preamble + d2_source + "\n"

    pad = int(spec.get("pad", 40))
    theme = int(spec.get("theme", 201))
    layout = str(spec.get("layout", "tala"))

    font_flags = [
        f"--font-regular={fonts_dir / 'Inter-Regular.ttf'}",
        f"--font-bold={fonts_dir / 'Inter-Bold.ttf'}",
        f"--font-italic={fonts_dir / 'Inter-Italic.ttf'}",
        f"--font-semibold={fonts_dir / 'Inter-SemiBold.ttf'}",
        f"--font-mono={fonts_dir / 'JetBrainsMonoNL-Regular.ttf'}",
    ]
    cmd_base = [
        d2_bin,
        f"--layout={layout}",
        f"--theme={theme}",
        f"--pad={pad}",
        *font_flags,
    ]

    with tempfile.TemporaryDirectory(prefix="ctl_d2_") as tmpdir:
        d2_path = Path(tmpdir) / "diagram.d2"
        d2_path.write_text(full_source, encoding="utf-8")
        tmp_png = out_png.with_name(f"{out_png.stem}.tmp.{os.getpid()}.png")

        try:
            r_png = subprocess.run(
                [
                    *cmd_base,
                    "--background=transparent",
                    f"--scale={dpr}",
                    str(d2_path),
                    str(tmp_png),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if r_png.returncode != 0:
                raise AssetRenderError(f"d2 PNG compilation failed:\n{r_png.stderr}")

            r_json = subprocess.run(
                [*cmd_base, "--stdout-format=json", str(d2_path), "-"],
                capture_output=True,
                text=True,
                check=False,
            )
            if r_json.returncode != 0:
                raise AssetRenderError(f"d2 JSON layout export failed:\n{r_json.stderr}")

            r_svg = subprocess.run(
                [*cmd_base, "--background=transparent", "--stdout-format=svg", str(d2_path), "-"],
                capture_output=True,
                text=True,
                check=False,
            )
            os.replace(tmp_png, out_png)
        except BaseException:
            tmp_png.unlink(missing_ok=True)
            raise

    with Image.open(out_png) as im:
        phys_w, phys_h = im.size

    layout_json = json.loads(r_json.stdout)
    shapes = layout_json.get("shapes") or layout_json.get("Shapes") or []
    conns = layout_json.get("connections") or layout_json.get("Connections") or []

    vb = _parse_d2_svg_viewbox(r_svg.stdout) if r_svg.returncode == 0 else None
    if vb is not None:
        origin_x, origin_y, total_w, total_h = vb
    else:
        xs: list[float] = []
        ys: list[float] = []
        for s in shapes:
            pos = s.get("pos") or s.get("Pos") or {}
            sx, sy = float(pos.get("x", pos.get("X", 0))), float(pos.get("y", pos.get("Y", 0)))
            sw, sh = (
                float(s.get("width", s.get("Width", 0))),
                float(s.get("height", s.get("Height", 0))),
            )
            xs.extend([sx, sx + sw])
            ys.extend([sy, sy + sh])
        for c in conns:
            for pt in c.get("route") or c.get("Route") or []:
                xs.append(float(pt.get("x", pt.get("X", 0))))
                ys.append(float(pt.get("y", pt.get("Y", 0))))
        if not xs or not ys:
            raise AssetRenderError("D2 diagram produced zero shapes/routes.")
        origin_x = min(xs) - pad - 1.0
        origin_y = min(ys) - pad - 1.0
        total_w = (max(xs) - min(xs)) + 2.0 * pad + 2.0
        total_h = (max(ys) - min(ys)) + 2.0 * pad + 2.0

    # Aspect-ratio parity verification (fail loud if > 1% drift)
    diag_aspect = total_w / max(total_h, 1e-6)
    png_aspect = phys_w / max(phys_h, 1e-6)
    rel_err = abs(diag_aspect - png_aspect) / max(png_aspect, 1e-6)
    if rel_err > 0.01:
        raise AssetRenderError(
            f"D2 layout/PNG aspect ratio mismatch > 1%: diagram={diag_aspect:.4f} "
            f"({total_w}x{total_h}) vs PNG={png_aspect:.4f} ({phys_w}x{phys_h})."
        )

    anchor_aliases: dict[str, str] = dict(spec.get("anchor_aliases") or {})
    route_aliases: dict[str, str] = dict(spec.get("route_aliases") or {})

    anchors: dict[str, dict[str, float]] = {}
    for s in shapes:
        sid = str(s.get("id", s.get("ID", "")))
        if not sid:
            continue
        pos = s.get("pos") or s.get("Pos") or {}
        sx = float(pos.get("x", pos.get("X", 0.0)))
        sy = float(pos.get("y", pos.get("Y", 0.0)))
        sw = float(s.get("width", s.get("Width", 0.0)))
        sh = float(s.get("height", s.get("Height", 0.0)))
        if sw <= 0 or sh <= 0:
            continue
        box = {
            "x": round(_clamp01((sx - origin_x) / total_w), 6),
            "y": round(_clamp01((sy - origin_y) / total_h), 6),
            "w": round(_clamp01(sw / total_w), 6),
            "h": round(_clamp01(sh / total_h), 6),
        }
        anchors[sid] = box
        if sid in anchor_aliases:
            anchors[anchor_aliases[sid]] = box

    routes: dict[str, list[tuple[float, float]]] = {}
    for c in conns:
        cid = str(c.get("id", c.get("ID", "")))
        src = str(c.get("src", c.get("Src", "")))
        dst = str(c.get("dst", c.get("Dst", "")))
        label = str(c.get("label", c.get("Label", "")))
        raw_pts = c.get("route") or c.get("Route") or []
        if not raw_pts:
            continue
        norm_pts = [
            (
                round(_clamp01((float(pt.get("x", pt.get("X", 0.0))) - origin_x) / total_w), 6),
                round(_clamp01((float(pt.get("y", pt.get("Y", 0.0))) - origin_y) / total_h), 6),
            )
            for pt in raw_pts
        ]
        if cid:
            routes[cid] = norm_pts
        match_keys = [
            cid,
            f"{src} -> {dst}",
            f"{src}->{dst}",
            label,
        ]
        for mk in match_keys:
            if mk and mk in route_aliases:
                routes[route_aliases[mk]] = norm_pts

    return {
        "canvas_px": {
            "width": round(phys_w / dpr),
            "height": round(phys_h / dpr),
            "dpr": dpr,
            "physical_width": phys_w,
            "physical_height": phys_h,
        },
        "anchors": anchors,
        "routes": routes,
        "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
    }


# ---------------------------------------------------------------------------
# Producer 3: Matplotlib + Seaborn Compiler (`3b1b_dark.mplstyle`)
# ---------------------------------------------------------------------------


def _register_mpl_fonts(fonts_dir: Path) -> None:
    from matplotlib import font_manager

    for ttf in sorted(fonts_dir.glob("*.ttf")):
        try:
            font_manager.fontManager.addfont(str(ttf))
        except (OSError, ValueError, RuntimeError):
            continue


def _data_box_to_norm(
    ax: Any,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    w_phys: float,
    h_phys: float,
) -> dict[str, float]:
    pts = ax.transData.transform([(x0, y0), (x1, y1)])
    px_lo = min(float(pts[0][0]), float(pts[1][0]))
    px_hi = max(float(pts[0][0]), float(pts[1][0]))
    py_lo = min(float(pts[0][1]), float(pts[1][1]))
    py_hi = max(float(pts[0][1]), float(pts[1][1]))
    x = _clamp01(px_lo / w_phys)
    y = _clamp01(1.0 - py_hi / h_phys)
    w = _clamp01((px_hi - px_lo) / w_phys)
    h = _clamp01((py_hi - py_lo) / h_phys)
    return {
        "x": round(x, 6),
        "y": round(y, 6),
        "w": round(min(w, 1.0 - x), 6),
        "h": round(min(h, 1.0 - y), 6),
    }


def _axes_bbox_to_norm(ax: Any, w_phys: float, h_phys: float) -> dict[str, float]:
    bb = ax.get_window_extent()
    x = _clamp01(float(bb.x0) / w_phys)
    y = _clamp01(1.0 - float(bb.y1) / h_phys)
    w = _clamp01(float(bb.width) / w_phys)
    h = _clamp01(float(bb.height) / h_phys)
    return {
        "x": round(x, 6),
        "y": round(y, 6),
        "w": round(min(w, 1.0 - x), 6),
        "h": round(min(h, 1.0 - y), 6),
    }


def _render_mpl_chart_asset(
    *,
    spec: dict[str, Any],
    width_px: int,
    dpr: int,
    out_png: Path,
    templates_dir: Path,
    fonts_dir: Path,
) -> dict[str, Any]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import seaborn as sns

    _register_mpl_fonts(fonts_dir)
    style_path = templates_dir / "3b1b_dark.mplstyle"

    chart_type = str(spec.get("chart_type", "")).strip().lower()
    height_px = int(spec.get("height_px", round(width_px * 0.6)))
    dpi = int(spec.get("dpi", dpr * 100))

    anchors: dict[str, dict[str, float]] = {}
    routes: dict[str, list[tuple[float, float]]] = {}

    with plt.style.context(str(style_path) if style_path.is_file() else "dark_background"):
        fig: Any = None
        try:
            if chart_type == "multi_panel_bar_line":
                panels = list(spec.get("panels") or [])
                if not panels:
                    raise AssetRenderError("multi_panel_bar_line requires non-empty `panels` list.")
                nrows = int(spec.get("nrows", 1 if len(panels) <= 2 else 2))
                ncols = int(spec.get("ncols", (len(panels) + nrows - 1) // nrows))
                fig, axes_arr = plt.subplots(
                    nrows,
                    ncols,
                    figsize=(width_px / 100.0, height_px / 100.0),
                    dpi=dpi,
                    layout="constrained",
                    squeeze=False,
                )
                flat_axes = list(axes_arr.flat)
                if spec.get("title"):
                    fig.suptitle(
                        str(spec["title"]), color="#FFFFFF", fontsize=15, fontweight="bold"
                    )
                for idx, panel in enumerate(panels):
                    ax = flat_axes[idx]
                    kind = str(panel.get("kind", "line")).lower()
                    if panel.get("title"):
                        ax.set_title(str(panel["title"]))
                    if panel.get("xlabel"):
                        ax.set_xlabel(str(panel["xlabel"]))
                    if panel.get("ylabel"):
                        ax.set_ylabel(str(panel["ylabel"]))
                    if kind == "bar":
                        x_vals = panel.get("x", list(range(len(panel.get("y", [])))))
                        y_vals = panel.get("y", [])
                        ax.bar(
                            x_vals,
                            y_vals,
                            yerr=panel.get("yerr"),
                            color=panel.get("color", "#58C4DD"),
                            alpha=0.88,
                            capsize=4,
                        )
                    else:
                        series = panel.get("series") or [
                            {
                                "x": panel.get("x", []),
                                "y": panel.get("y", []),
                                "label": panel.get("label"),
                                "color": panel.get("color", "#58C4DD"),
                            }
                        ]
                        for s in series:
                            ax.plot(
                                s["x"],
                                s["y"],
                                label=s.get("label"),
                                color=s.get("color"),
                                linewidth=2.2,
                                marker=s.get("marker"),
                            )
                        if any(s.get("label") for s in series):
                            ax.legend(loc="best")
                for extra_ax in flat_axes[len(panels) :]:
                    extra_ax.set_visible(False)

                fig.canvas.draw()
                w_phys, h_phys = float(fig.bbox.width), float(fig.bbox.height)
                for idx, panel in enumerate(panels):
                    ax = flat_axes[idx]
                    pbox = _axes_bbox_to_norm(ax, w_phys, h_phys)
                    anchors[f"panel_{idx}"] = pbox
                    if panel.get("anchor_id"):
                        anchors[str(panel["anchor_id"])] = pbox
                    for region in panel.get("regions") or []:
                        anchors[str(region["anchor_id"])] = _data_box_to_norm(
                            ax,
                            float(region["x0"]),
                            float(region["y0"]),
                            float(region["x1"]),
                            float(region["y1"]),
                            w_phys,
                            h_phys,
                        )

            else:
                fig, ax = plt.subplots(
                    figsize=(width_px / 100.0, height_px / 100.0),
                    dpi=dpi,
                    layout="constrained",
                )
                if chart_type == "heatmap":
                    matrix = np.asarray(spec["values"], dtype=float)
                    n_rows, n_cols = matrix.shape
                    cmap = str(spec.get("cmap", "mako"))
                    fmt = str(spec.get("fmt", ".2f"))
                    mask = (
                        np.asarray(spec["mask"], dtype=bool)
                        if spec.get("mask") is not None
                        else None
                    )
                    sns.heatmap(
                        matrix,
                        ax=ax,
                        annot=bool(spec.get("annot", True)),
                        fmt=fmt,
                        cmap=cmap,
                        mask=mask,
                        xticklabels=spec.get("x_labels", True),
                        yticklabels=spec.get("y_labels", True),
                        linewidths=0.6,
                        linecolor="#161B22",
                        cbar=bool(spec.get("cbar", True)),
                        vmin=spec.get("vmin"),
                        vmax=spec.get("vmax"),
                    )
                    if spec.get("title"):
                        ax.set_title(str(spec["title"]), pad=12)
                    if spec.get("xlabel"):
                        ax.set_xlabel(str(spec["xlabel"]))
                    if spec.get("ylabel"):
                        ax.set_ylabel(str(spec["ylabel"]))

                    fig.canvas.draw()
                    w_phys, h_phys = float(fig.bbox.width), float(fig.bbox.height)
                    anchors["plot_area"] = _axes_bbox_to_norm(ax, w_phys, h_phys)
                    for r in range(n_rows):
                        anchors[f"row_{r}"] = _data_box_to_norm(
                            ax, 0.0, float(r), float(n_cols), float(r + 1), w_phys, h_phys
                        )
                        for c in range(n_cols):
                            anchors[f"cell_{r}_{c}"] = _data_box_to_norm(
                                ax, float(c), float(r), float(c + 1), float(r + 1), w_phys, h_phys
                            )
                    for c in range(n_cols):
                        anchors[f"col_{c}"] = _data_box_to_norm(
                            ax, float(c), 0.0, float(c + 1), float(n_rows), w_phys, h_phys
                        )

                elif chart_type == "histogram_ci":
                    samples = np.asarray(spec["samples"], dtype=float)
                    bins = int(spec.get("bins", 25))
                    sns.histplot(
                        samples,
                        bins=bins,
                        kde=bool(spec.get("kde", True)),
                        ax=ax,
                        color=str(spec.get("color", "#58C4DD")),
                        alpha=0.55,
                        edgecolor="#161B22",
                    )
                    ci_low = float(spec.get("ci_low", np.percentile(samples, 2.5)))
                    ci_high = float(spec.get("ci_high", np.percentile(samples, 97.5)))
                    point_est = float(spec.get("point_estimate", float(np.mean(samples))))
                    ax.axvspan(
                        ci_low,
                        ci_high,
                        color="#83C167",
                        alpha=0.20,
                        label=spec.get("ci_label", "95% CI"),
                    )
                    ax.axvline(
                        point_est,
                        color="#FFFF00",
                        linewidth=2.4,
                        linestyle="-",
                        label=f"Estimate ({point_est:.2f})",
                    )
                    null_val = spec.get("null_value")
                    if null_val is not None:
                        ax.axvline(
                            float(null_val),
                            color="#FC6255",
                            linewidth=2.0,
                            linestyle="--",
                            label=f"Null ({float(null_val):.2f})",
                        )
                    if spec.get("title"):
                        ax.set_title(str(spec["title"]), pad=10)
                    if spec.get("xlabel"):
                        ax.set_xlabel(str(spec["xlabel"]))
                    if spec.get("ylabel"):
                        ax.set_ylabel(str(spec["ylabel"]))
                    ax.legend(loc="best")

                    fig.canvas.draw()
                    w_phys, h_phys = float(fig.bbox.width), float(fig.bbox.height)
                    y_lo, y_hi = ax.get_ylim()
                    x_span = max(ax.get_xlim()[1] - ax.get_xlim()[0], 1e-6)
                    pad_x = x_span * 0.015
                    anchors["plot_area"] = _axes_bbox_to_norm(ax, w_phys, h_phys)
                    anchors["ci_band"] = _data_box_to_norm(
                        ax, ci_low, y_lo, ci_high, y_hi, w_phys, h_phys
                    )
                    anchors["point_estimate"] = _data_box_to_norm(
                        ax, point_est - pad_x, y_lo, point_est + pad_x, y_hi, w_phys, h_phys
                    )
                    if null_val is not None:
                        nv = float(null_val)
                        anchors["null_line"] = _data_box_to_norm(
                            ax, nv - pad_x, y_lo, nv + pad_x, y_hi, w_phys, h_phys
                        )

                elif chart_type == "scatter_clusters":
                    clusters = list(spec.get("clusters") or [])
                    palette = [
                        "#58C4DD",
                        "#FFFF00",
                        "#5CD0B3",
                        "#83C167",
                        "#FC6255",
                        "#FF862F",
                        "#9A72AC",
                    ]
                    for idx, cl in enumerate(clusters):
                        xs = np.asarray(cl["x"], dtype=float)
                        ys = np.asarray(cl["y"], dtype=float)
                        ax.scatter(
                            xs,
                            ys,
                            s=float(cl.get("size", 22)),
                            alpha=float(cl.get("alpha", 0.78)),
                            color=str(cl.get("color", palette[idx % len(palette)])),
                            label=cl.get("label", cl.get("anchor_id", f"cluster_{idx}")),
                            edgecolors="none",
                        )
                    pareto = spec.get("pareto_frontier")
                    if pareto:
                        px = [float(p[0]) for p in pareto]
                        py = [float(p[1]) for p in pareto]
                        ax.plot(
                            px,
                            py,
                            color="#FFFF00",
                            linewidth=2.4,
                            linestyle="--",
                            label="Pareto frontier",
                        )
                    if spec.get("title"):
                        ax.set_title(str(spec["title"]), pad=10)
                    if spec.get("xlabel"):
                        ax.set_xlabel(str(spec["xlabel"]))
                    if spec.get("ylabel"):
                        ax.set_ylabel(str(spec["ylabel"]))
                    if clusters:
                        ax.legend(loc="best")

                    fig.canvas.draw()
                    w_phys, h_phys = float(fig.bbox.width), float(fig.bbox.height)
                    anchors["plot_area"] = _axes_bbox_to_norm(ax, w_phys, h_phys)
                    for idx, cl in enumerate(clusters):
                        xs = np.asarray(cl["x"], dtype=float)
                        ys = np.asarray(cl["y"], dtype=float)
                        if len(xs) == 0:
                            continue
                        key = str(cl.get("anchor_id", f"cluster_{idx}"))
                        anchors[key] = _data_box_to_norm(
                            ax,
                            float(np.min(xs)),
                            float(np.min(ys)),
                            float(np.max(xs)),
                            float(np.max(ys)),
                            w_phys,
                            h_phys,
                        )
                    for callout in spec.get("callouts") or []:
                        anchors[str(callout["anchor_id"])] = _data_box_to_norm(
                            ax,
                            float(callout["x0"]),
                            float(callout["y0"]),
                            float(callout["x1"]),
                            float(callout["y1"]),
                            w_phys,
                            h_phys,
                        )
                    if pareto:
                        pts_disp = ax.transData.transform(
                            [(float(p[0]), float(p[1])) for p in pareto]
                        )
                        routes["pareto_frontier"] = [
                            (
                                round(_clamp01(float(p[0]) / w_phys), 6),
                                round(_clamp01(1.0 - float(p[1]) / h_phys), 6),
                            )
                            for p in pts_disp
                        ]
                else:
                    raise AssetRenderError(
                        f"Unsupported mpl_chart chart_type {chart_type!r} "
                        "(expected: heatmap, histogram_ci, scatter_clusters, multi_panel_bar_line)."
                    )

            tmp_png = out_png.with_name(f"{out_png.name}.tmp.{os.getpid()}.png")
            try:
                # NEVER pass bbox_inches="tight" (preserves exact 0.0px ax.transData parity)
                fig.savefig(tmp_png, dpi=dpi, transparent=True, format="png")
                os.replace(tmp_png, out_png)
            except BaseException:
                tmp_png.unlink(missing_ok=True)
                raise
        finally:
            if fig is not None:
                plt.close(fig)

    with Image.open(out_png) as im:
        saved_w, saved_h = im.size
    if abs(saved_w - round(w_phys)) > 2 or abs(saved_h - round(h_phys)) > 2:
        raise AssetRenderError(
            f"Matplotlib PNG dimensions {saved_w}x{saved_h} drifted from fig.bbox "
            f"{round(w_phys)}x{round(h_phys)}."
        )

    return {
        "canvas_px": {
            "width": width_px,
            "height": height_px,
            "dpr": dpr,
            "physical_width": saved_w,
            "physical_height": saved_h,
        },
        "anchors": anchors,
        "routes": routes,
        "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
    }


# ---------------------------------------------------------------------------
# Unified Asset Compilation & SHA-256 Cache Orchestrator
# ---------------------------------------------------------------------------


def _template_file_hash(producer: str, template: str | None, templates_dir: Path) -> str:
    if producer == "html_card":
        tpl_name = template or "comparison_card"
        tpl_file = templates_dir / (tpl_name if tpl_name.endswith(".html") else f"{tpl_name}.html")
        base_file = templates_dir / "_base_card.html"
        parts = {}
        if base_file.is_file():
            parts["_base_card.html"] = file_sha256(base_file)
        if tpl_file.is_file():
            parts[tpl_file.name] = file_sha256(tpl_file)
        return canonical_sha256(parts)
    if producer == "d2_diagram":
        p = templates_dir / "d2_3b1b_preamble.d2"
        return file_sha256(p) if p.is_file() else canonical_sha256({})
    if producer == "mpl_chart":
        p = templates_dir / "3b1b_dark.mplstyle"
        return file_sha256(p) if p.is_file() else canonical_sha256({})
    return canonical_sha256({})


def compile_asset(
    asset_spec: dict[str, Any],
    *,
    assets_dir: Path,
    workspace_dir: Path | None = None,
    symbol_palette: dict[str, Any] | None = None,
    card_renderer: CardRenderer | None = None,
    force: bool = False,
    templates_dir: Path | None = None,
    fonts_dir: Path | None = None,
) -> tuple[AssetCacheRecord, AssetAnchorsManifest, bool]:
    """Compile a single asset spec with content-addressed SHA-256 caching.

    Returns ``(AssetCacheRecord, AssetAnchorsManifest, was_cached)``.
    """
    t_dir = templates_dir or resolve_templates_dir()
    f_dir = fonts_dir or resolve_fonts_dir()
    assets_dir.mkdir(parents=True, exist_ok=True)

    asset_id = str(asset_spec["asset_id"])
    producer = str(asset_spec["producer"])
    template = asset_spec.get("template")
    width_px = int(asset_spec.get("width_px", 1200))
    dpr = int(asset_spec.get("dpr", 3))
    expected_anchors = list(asset_spec.get("expected_anchors") or [])
    expected_routes = list(asset_spec.get("expected_routes") or [])
    spec_payload = dict(asset_spec.get("spec") or {})

    spec_hash = compute_asset_spec_hash(
        {
            "producer": producer,
            "template": template,
            "spec": spec_payload,
            "width_px": width_px,
            "dpr": dpr,
        },
        template_sha256=_template_file_hash(producer, template, t_dir),
        symbol_palette=symbol_palette or {},
        fonts_sha256=_compute_font_dir_hash(f_dir),
    )
    sh = short_hash(spec_hash)

    versioned_png = assets_dir / f"{asset_id}_{sh}.png"
    versioned_anchors = assets_dir / f"{asset_id}_{sh}.anchors.json"
    stable_png = assets_dir / f"{asset_id}.png"
    stable_anchors = assets_dir / f"{asset_id}.anchors.json"

    def _rel(p: Path) -> str:
        if workspace_dir is not None:
            try:
                return p.resolve().relative_to(workspace_dir.resolve()).as_posix()
            except ValueError:
                pass
        return p.as_posix()

    # Fast cache hit check
    if not force and versioned_png.is_file() and versioned_anchors.is_file():
        with contextlib.suppress(OSError, ValueError, KeyError, RuntimeError):
            with Image.open(versioned_png) as im:
                im.verify()
            manifest = AssetAnchorsManifest.model_validate_json(
                versioned_anchors.read_text(encoding="utf-8")
            )
            missing_a = [a for a in expected_anchors if a not in manifest.anchors]
            missing_r = [r for r in expected_routes if r not in manifest.routes]
            if manifest.spec_hash == spec_hash and not missing_a and not missing_r:
                if not stable_png.exists() or stable_png.resolve() != versioned_png.resolve():
                    _atomic_link_or_copy(versioned_png, stable_png)
                if (
                    not stable_anchors.exists()
                    or stable_anchors.resolve() != versioned_anchors.resolve()
                ):
                    _atomic_link_or_copy(versioned_anchors, stable_anchors)
                record = AssetCacheRecord(
                    asset_id=asset_id,
                    producer=producer,  # type: ignore[arg-type]
                    spec_hash=spec_hash,
                    png_path=_rel(stable_png),
                    anchors_path=_rel(stable_anchors),
                    png_sha256=file_sha256(versioned_png),
                    anchors_sha256=file_sha256(versioned_anchors),
                    status="done",
                )
                return record, manifest, True

    if producer == "html_card":
        if card_renderer is None:
            raise AssetRenderError("Internal error: card_renderer required for html_card producer.")
        raw_out = _render_html_card_asset(
            template_name=str(template or "comparison_card"),
            spec=spec_payload,
            width_px=width_px,
            dpr=dpr,
            out_png=versioned_png,
            expected_anchors=expected_anchors,
            renderer=card_renderer,
            templates_dir=t_dir,
            fonts_dir=f_dir,
        )
    elif producer == "d2_diagram":
        raw_out = _render_d2_diagram_asset(
            spec=spec_payload,
            dpr=dpr,
            out_png=versioned_png,
            templates_dir=t_dir,
            fonts_dir=f_dir,
        )
    elif producer == "mpl_chart":
        raw_out = _render_mpl_chart_asset(
            spec=spec_payload,
            width_px=width_px,
            dpr=dpr,
            out_png=versioned_png,
            templates_dir=t_dir,
            fonts_dir=f_dir,
        )
    else:
        raise AssetRenderError(f"Unsupported asset producer: {producer!r}")

    missing_anchors = [a for a in expected_anchors if a not in raw_out["anchors"]]
    missing_routes = [r for r in expected_routes if r not in raw_out["routes"]]
    qa_raw = raw_out.get("qa_checks") or {}
    manifest = AssetAnchorsManifest(
        schema_version="1.0",
        asset_id=asset_id,
        producer=producer,  # type: ignore[arg-type]
        spec_hash=spec_hash,
        canvas_px=CanvasPx(**raw_out["canvas_px"]),
        anchors={k: NormalizedBox(**v) for k, v in raw_out["anchors"].items()},
        routes={
            k: [(float(p[0]), float(p[1])) for p in pts] for k, pts in raw_out["routes"].items()
        },
        qa_checks=AssetQaChecks(
            overflow_x_px=int(qa_raw.get("overflow_x_px", 0)),
            overflow_y_px=int(qa_raw.get("overflow_y_px", 0)),
            missing_expected_anchors=missing_anchors,
            missing_expected_routes=missing_routes,
        ),
    )

    if missing_anchors or missing_routes:
        raise MissingAnchorError(
            f"Asset {asset_id!r} missing required anchors/routes: "
            f"missing_anchors={missing_anchors} (available={sorted(manifest.anchors)}), "
            f"missing_routes={missing_routes} (available={sorted(manifest.routes)})."
        )

    save_json_atomic(versioned_anchors, manifest)
    _atomic_link_or_copy(versioned_png, stable_png)
    _atomic_link_or_copy(versioned_anchors, stable_anchors)

    record = AssetCacheRecord(
        asset_id=asset_id,
        producer=producer,  # type: ignore[arg-type]
        spec_hash=spec_hash,
        png_path=_rel(stable_png),
        anchors_path=_rel(stable_anchors),
        png_sha256=file_sha256(versioned_png),
        anchors_sha256=file_sha256(versioned_anchors),
        status="done",
    )
    return record, manifest, False


def render_workspace_assets(
    workspace: Path,
    *,
    scenes_arg: str = "all",
    spec_file: Path | None = None,
    card_engine: str = "playwright",
    force: bool = False,
    update_project: bool = True,
) -> dict[str, Any]:
    """Compile assets for selected scenes, write ``asset_index.json`` & optionally merge ``project.json``."""
    storyboard_path = spec_file or (workspace / "02_pedagogy" / "director_storyboard.json")
    if not storyboard_path.is_file():
        raise FileNotFoundError(f"Storyboard / asset spec file not found: {storyboard_path}")

    sb = json.loads(storyboard_path.read_text(encoding="utf-8"))
    symbol_palette = sb.get("symbol_palette") or {}
    all_scenes = sb.get("scenes") or []

    if scenes_arg.strip().lower() == "all":
        selected_scenes = all_scenes
    else:
        wanted = {s.strip() for s in scenes_arg.split(",") if s.strip()}
        selected_scenes = [s for s in all_scenes if s.get("scene_id") in wanted]
        found_ids = {s.get("scene_id") for s in selected_scenes}
        missing = sorted(wanted - found_ids)
        if missing:
            raise ValueError(f"Requested scene(s) not found in storyboard: {missing}")

    renderer: CardRenderer | None = None
    needs_html = any(
        a.get("producer") == "html_card" for sc in selected_scenes for a in (sc.get("assets") or [])
    )
    if needs_html:
        renderer = TakumiCardRenderer() if card_engine == "takumi" else PlaywrightCardRenderer()

    summary: dict[str, Any] = {"workspace": str(workspace), "scenes": {}}
    project_json = workspace / "project.json"
    manifest = (
        load_project_manifest(project_json) if (update_project and project_json.is_file()) else None
    )

    try:
        for sc in selected_scenes:
            scene_id = str(sc["scene_id"])
            assets_dir = workspace / "04_scenes" / scene_id / "assets"
            assets_dir.mkdir(parents=True, exist_ok=True)

            scene_records: dict[str, AssetCacheRecord] = {}
            scene_stats: list[dict[str, Any]] = []
            for asset_spec in sc.get("assets") or []:
                rec, _anc, cached = compile_asset(
                    asset_spec,
                    assets_dir=assets_dir,
                    workspace_dir=workspace,
                    symbol_palette=symbol_palette,
                    card_renderer=renderer,
                    force=force,
                )
                scene_records[rec.asset_id] = rec
                scene_stats.append(
                    {
                        "asset_id": rec.asset_id,
                        "producer": rec.producer,
                        "spec_hash": rec.spec_hash,
                        "cached": cached,
                        "png_path": rec.png_path,
                        "anchors_path": rec.anchors_path,
                    }
                )

            bundle_hash = compute_assets_bundle_hash(
                {aid: rec.spec_hash for aid, rec in scene_records.items()}
            )
            index_payload = {
                "schema_version": "1.0",
                "scene_id": scene_id,
                "assets_bundle_hash": bundle_hash,
                "assets": {aid: rec.model_dump(mode="json") for aid, rec in scene_records.items()},
            }
            save_json_atomic(assets_dir / "asset_index.json", index_payload)
            summary["scenes"][scene_id] = {
                "assets_bundle_hash": bundle_hash,
                "count": len(scene_records),
                "assets": scene_stats,
            }

            if update_project and manifest is not None and scene_id in manifest.scenes:
                entry = manifest.scenes[scene_id]
                entry.assets = scene_records
                entry.assets_bundle_hash = bundle_hash
                if entry.status in ("pending", "stale", "audio_ready"):
                    entry.status = "assets_ready"
    finally:
        if renderer is not None:
            renderer.close()

    if update_project and manifest is not None:
        manifest.updated_at = datetime.now(UTC)
        save_project_manifest(manifest, project_json)

    return summary


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="render_assets.py",
        description="Compile HTML/D2/Matplotlib lecture assets to 3x transparent RGBA PNG + anchors.json.",
    )
    parser.add_argument(
        "--workspace", type=Path, required=True, help="Chapter workspace directory."
    )
    parser.add_argument(
        "--scenes",
        default="all",
        help="Target scenes: 'all' or comma-separated scene IDs.",
    )
    parser.add_argument(
        "--spec-file",
        type=Path,
        default=None,
        help="Optional explicit storyboard / asset spec JSON path.",
    )
    parser.add_argument(
        "--card-engine",
        choices=("playwright", "takumi"),
        default="playwright",
        help="HTML card renderer backend (default: playwright).",
    )
    parser.add_argument("--force", action="store_true", help="Ignore SHA-256 cache and re-render.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print JSON summary.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        summary = render_workspace_assets(
            args.workspace.resolve(),
            scenes_arg=args.scenes,
            spec_file=args.spec_file.resolve() if args.spec_file else None,
            card_engine=args.card_engine,
            force=args.force,
        )
    except (AssetRenderError, FileNotFoundError, ValueError) as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps({"ok": True, **summary}, indent=2))
    else:
        for sid, info in summary["scenes"].items():
            cached_n = sum(1 for a in info["assets"] if a["cached"])
            print(f"OK {sid}: {info['count']} asset(s) ({cached_n} cached)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
