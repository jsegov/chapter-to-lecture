"""Build-time asset compiler for ``chapter-to-lecture`` (Stage 4).

Compiles ``director_storyboard.json`` ``scenes[].assets[]`` into content-addressed
3x transparent dark-mode RGBA PNGs, deterministic 30fps MP4 clips, and unified v1.0
``AssetAnchorsManifest`` JSONs under ``04_scenes/<scene_id>/assets/`` via six producers:
  1. ``html_card`` — Playwright reusing local Chrome (``channel="chrome"`` -> ``msedge``
     -> ``chromium-headless-shell``) + Jinja2 + Lucide ``icon()`` + Pygments + offline ``.ttf`` fonts.
  2. ``d2_diagram`` — ``d2lang v0.12.1`` (TALA layout, theme 201, native Go PNG,
     ``--stdout-format=json`` + SVG ``viewBox`` zero-drift coordinate projection).
  3. ``mpl_chart`` — Matplotlib + Seaborn (``3b1b_dark.mplstyle``, ``ctl_dark_viridis``,
     ``masked_hatch``, 300 DPI, ``transparent=True``, exact ``ax.transData`` anchors).
  4. ``html_motion`` — Deterministic Playwright CDP virtual-clock (``window.__ctlSetTime``)
     30fps H.264/bt709 MP4 clip + RGBA keyframe PNG + ``[data-anchor]`` manifest (``$0`` API).
  5. ``editorial_plate`` / 6. ``icon_emblem`` — Native ``gemini-nano-banana-3`` GenMedia
     producer with 5-stage unification baker, Gate B.5 QA, and clean ``deterministic_pro`` fallback.

CLI usage:
    python render_assets.py --workspace <dir> --scenes all|<ids>
        [--spec-file <specs.json>] [--card-engine playwright|takumi]
        [--visual-tier deterministic_pro|editorial_standard] [--no-genmedia]
        [--batch] [--skip-vlm-qa] [--visual-bible <path>] [--force] [--json]
"""

from __future__ import annotations

import argparse
import base64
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
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup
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
    AssetSpec,
    BookVisualBible,
    CanvasPx,
    NormalizedBox,
    canonical_sha256,
    compute_asset_spec_hash,
    compute_assets_bundle_hash,
    file_sha256,
    load_project_manifest,
    load_visual_bible,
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


def resolve_icons_path() -> Path:
    """Resolve bundled ``assets/icons/lucide_paths.json`` Lucide vector manifest."""
    return resolve_plugin_root() / "assets" / "icons" / "lucide_paths.json"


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

_LUCIDE_CACHE: dict[str, Any] | None = None
_LUCIDE_CACHE_PATH: Path | None = None


def _load_lucide_manifest(icons_path: Path | None = None) -> dict[str, Any]:
    """Load and cache ``assets/icons/lucide_paths.json`` once per resolved path."""
    global _LUCIDE_CACHE, _LUCIDE_CACHE_PATH
    path = (icons_path or resolve_icons_path()).resolve()
    if _LUCIDE_CACHE is not None and _LUCIDE_CACHE_PATH == path:
        return _LUCIDE_CACHE
    if not path.is_file():
        raise FileNotFoundError(f"Bundled Lucide icon manifest not found at {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    _LUCIDE_CACHE = data
    _LUCIDE_CACHE_PATH = path
    return data


def _fmt_svg_num(val: float) -> str:
    fval = float(val)
    if fval.is_integer():
        return str(int(fval))
    return f"{fval:g}"


def _format_svg_points(raw_points: Any) -> str:
    if isinstance(raw_points, str):
        return html_lib.escape(raw_points, quote=True)
    pairs: list[str] = []
    for pt in raw_points:
        pairs.append(f"{_fmt_svg_num(pt[0])},{_fmt_svg_num(pt[1])}")
    return " ".join(pairs)


def _render_lucide_primitive_svg(prim: Mapping[str, Any]) -> str:
    ptype = str(prim["type"]).lower()
    if ptype == "path":
        d_attr = html_lib.escape(str(prim["d"]), quote=True)
        return f'<path d="{d_attr}" />'
    if ptype == "circle":
        return (
            f'<circle cx="{_fmt_svg_num(prim["cx"])}" '
            f'cy="{_fmt_svg_num(prim["cy"])}" '
            f'r="{_fmt_svg_num(prim["r"])}" />'
        )
    if ptype == "ellipse":
        return (
            f'<ellipse cx="{_fmt_svg_num(prim["cx"])}" '
            f'cy="{_fmt_svg_num(prim["cy"])}" '
            f'rx="{_fmt_svg_num(prim["rx"])}" '
            f'ry="{_fmt_svg_num(prim["ry"])}" />'
        )
    if ptype == "rect":
        attrs = [
            f'x="{_fmt_svg_num(prim["x"])}"',
            f'y="{_fmt_svg_num(prim["y"])}"',
            f'width="{_fmt_svg_num(prim["width"])}"',
            f'height="{_fmt_svg_num(prim["height"])}"',
        ]
        if prim.get("rx") is not None:
            attrs.append(f'rx="{_fmt_svg_num(prim["rx"])}"')
        if prim.get("ry") is not None:
            attrs.append(f'ry="{_fmt_svg_num(prim["ry"])}"')
        return f"<rect {' '.join(attrs)} />"
    if ptype == "line":
        return (
            f'<line x1="{_fmt_svg_num(prim["x1"])}" '
            f'y1="{_fmt_svg_num(prim["y1"])}" '
            f'x2="{_fmt_svg_num(prim["x2"])}" '
            f'y2="{_fmt_svg_num(prim["y2"])}" />'
        )
    if ptype == "polyline":
        return f'<polyline points="{_format_svg_points(prim["points"])}" />'
    if ptype == "polygon":
        return f'<polygon points="{_format_svg_points(prim["points"])}" />'
    raise ValueError(f"Unsupported Lucide SVG primitive type: {ptype!r}")


def render_lucide_svg_icon(
    name: str,
    color: str = "#58C4DD",
    size: float = 24,
    stroke_width: float = 2.0,
    *,
    icons_path: Path | None = None,
) -> Markup:
    """Render a bundled Lucide icon as clean inline ``<svg>`` wrapped in ``markupsafe.Markup``.

    Registered as the ``icon(name, color="#58C4DD", size=24, stroke_width=2.0)`` Jinja2 global
    in HTML card and motion templates.
    """
    manifest = _load_lucide_manifest(icons_path)
    icons: dict[str, Any] = manifest.get("icons") or {}
    key = name.strip().lower().replace("_", "-")
    key = _LUCIDE_ALIASES.get(key, key)
    if key not in icons:
        all_keys = sorted(icons.keys())
        matches = difflib.get_close_matches(key, all_keys, n=5)
        sample = ", ".join(matches if matches else all_keys[:8])
        label = "Close matches" if matches else "Sample available icons"
        raise KeyError(f"Unknown Lucide icon {name!r}. {label}: {sample}")

    vb = manifest.get("viewBox") or [0, 0, 24, 24]
    vb_str = " ".join(_fmt_svg_num(v) for v in vb)
    escaped_color = html_lib.escape(str(color), quote=True)
    size_str = _fmt_svg_num(size)
    sw_str = _fmt_svg_num(stroke_width)
    inner = "".join(_render_lucide_primitive_svg(p) for p in icons[key].get("primitives", []))
    svg = (
        f'<svg class="ctl-icon" data-icon="{html_lib.escape(key, quote=True)}" '
        f'width="{size_str}" height="{size_str}" viewBox="{vb_str}" fill="none" '
        f'stroke="{escaped_color}" stroke-width="{sw_str}" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        f"{inner}</svg>"
    )
    return Markup(svg)


_render_lucide_svg_icon = render_lucide_svg_icon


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

    def render_motion(
        self,
        html: str,
        *,
        width_px: int,
        height_px: int,
        fps: int,
        duration_s: float,
        keyframe_t_s: float,
        out_mp4: Path,
        out_keyframe_png: Path,
        expected_anchors: list[str],
    ) -> dict[str, Any]:
        """Render a deterministic ``html_motion`` clip via CDP JPEG pipe into FFmpeg."""
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise AssetRenderError(
                "`ffmpeg` binary not found on PATH (required for html_motion rendering)."
            )

        width_even = max(2, int(width_px) - (int(width_px) % 2))
        height_even = max(2, int(height_px) - (int(height_px) % 2))
        fps_int = int(fps)
        total_frames = max(1, round(float(duration_s) * fps_int))
        clamped_keyframe_t = max(0.0, min(float(duration_s), float(keyframe_t_s)))

        browser = self._ensure_browser()
        context = browser.new_context(
            viewport={"width": width_even, "height": height_even},
            device_scale_factor=1,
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

        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_keyframe_png.parent.mkdir(parents=True, exist_ok=True)
        tmp_mp4 = out_mp4.with_name(f"{out_mp4.stem}.tmp.{os.getpid()}.mp4")
        tmp_png = out_keyframe_png.with_name(f"{out_keyframe_png.stem}.tmp.{os.getpid()}.png")
        cdp: Any = None

        with tempfile.TemporaryDirectory(prefix="ctl_motion_") as tmpdir:
            html_path = Path(tmpdir) / "motion.html"
            html_path.write_text(html, encoding="utf-8")
            try:
                page.goto(html_path.as_uri(), wait_until="load")
                page.evaluate("() => document.fonts.ready")

                has_clock = page.evaluate("() => typeof window.__ctlSetTime === 'function'")
                if not has_clock:
                    raise AssetRenderError(
                        "html_motion template must define window.__ctlSetTime(tSeconds)."
                    )

                cdp = context.new_cdp_session(page)
                ffmpeg_cmd = [
                    ffmpeg_bin,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "mjpeg",
                    "-framerate",
                    str(fps_int),
                    "-i",
                    "pipe:0",
                    "-frames:v",
                    str(total_frames),
                    "-vf",
                    (
                        "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
                        "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
                    ),
                    "-c:v",
                    "libx264",
                    "-profile:v",
                    "high",
                    "-level:v",
                    "4.1",
                    "-preset",
                    "medium",
                    "-crf",
                    "18",
                    "-pix_fmt",
                    "yuv420p",
                    "-g",
                    "60",
                    "-colorspace",
                    "bt709",
                    "-color_primaries",
                    "bt709",
                    "-color_trc",
                    "bt709",
                    "-color_range",
                    "tv",
                    "-video_track_timescale",
                    "30000",
                    "-an",
                    "-movflags",
                    "+faststart",
                    str(tmp_mp4),
                ]
                proc = subprocess.Popen(
                    ffmpeg_cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
                assert proc.stdin is not None
                try:
                    for idx in range(total_frames):
                        t_s = idx / float(fps_int)
                        page.evaluate("(t) => window.__ctlSetTime(t)", t_s)
                        shot = cdp.send(
                            "Page.captureScreenshot",
                            {"format": "jpeg", "quality": 95},
                        )
                        proc.stdin.write(base64.b64decode(shot["data"]))
                    proc.stdin.close()
                    stderr_bytes = proc.stderr.read() if proc.stderr is not None else b""
                    ret = proc.wait()
                except BaseException:
                    with contextlib.suppress(OSError):
                        proc.stdin.close()
                    with contextlib.suppress(OSError):
                        proc.kill()
                    proc.wait()
                    tmp_mp4.unlink(missing_ok=True)
                    raise

                if ret != 0:
                    tmp_mp4.unlink(missing_ok=True)
                    err_text = stderr_bytes.decode("utf-8", errors="replace").strip()
                    raise AssetRenderError(
                        f"FFmpeg html_motion encoding failed (exit {ret}): {err_text}"
                    )

                os.replace(tmp_mp4, out_mp4)

                # Seek to keyframe timestamp, extract [data-anchor] boxes, and capture RGBA PNG
                page.evaluate("(t) => window.__ctlSetTime(t)", clamped_keyframe_t)
                metrics = page.evaluate(
                    """() => {
                        const root = document.querySelector('#motion-root');
                        if (!root) { return { error: 'Missing #motion-root element' }; }
                        const rb = root.getBoundingClientRect();
                        if (rb.width <= 0 || rb.height <= 0) {
                            return { error: '#motion-root has zero dimensions' };
                        }
                        const anchors = {};
                        const zeroSize = [];
                        for (const el of root.querySelectorAll('[data-anchor]')) {
                            const key = el.getAttribute('data-anchor');
                            const r = el.getBoundingClientRect();
                            if (r.width <= 0 || r.height <= 0) {
                                zeroSize.push(key);
                                continue;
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
                            zeroSize: zeroSize,
                            anchors: anchors,
                        };
                    }"""
                )
                if metrics.get("error"):
                    raise AssetRenderError(str(metrics["error"]))
                if metrics["zeroSize"]:
                    raise CardOverflowError(
                        f"html_motion contains zero-size [data-anchor] elements: "
                        f"{metrics['zeroSize']}"
                    )

                try:
                    page.locator("#motion-root").screenshot(
                        path=str(tmp_png),
                        type="png",
                        animations="disabled",
                    )
                    # Guarantee crisp RGBA PNG for downstream Manim/PIL draft inspection
                    with Image.open(tmp_png) as raw_im:
                        if raw_im.mode != "RGBA":
                            raw_im.convert("RGBA").save(tmp_png, format="PNG")
                    os.replace(tmp_png, out_keyframe_png)
                except BaseException:
                    tmp_png.unlink(missing_ok=True)
                    raise
            finally:
                if cdp is not None:
                    with contextlib.suppress(Exception):
                        cdp.detach()
                page.close()
                context.close()

        with Image.open(out_keyframe_png) as im:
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

        actual_duration_s = round(total_frames / float(fps_int), 6)
        return {
            "canvas_px": {
                "width": width_even,
                "height": height_even,
                "dpr": 1,
                "physical_width": phys_w,
                "physical_height": phys_h,
            },
            "anchors": norm_anchors,
            "routes": {},
            "duration_s": actual_duration_s,
            "frame_count": total_frames,
            "qa_checks": {
                "overflow_x_px": 0,
                "overflow_y_px": 0,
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
    env.globals["icon"] = render_lucide_svg_icon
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
# Producer 4: Playwright `html_motion` Deterministic Clip Compiler ($0 API)
# ---------------------------------------------------------------------------

MOTION_MIN_DURATION_S = 0.5
MOTION_MAX_DURATION_S = 8.0


def _resolve_motion_template_path(
    template_name: str,
    templates_dir: Path,
    *,
    workspace_dir: Path | None = None,
) -> Path | None:
    """Resolve an ``html_motion`` template path (workspace override -> bundled motion/ -> root)."""
    tpl_filename = template_name if template_name.endswith(".html") else f"{template_name}.html"
    candidates: list[Path] = []
    if workspace_dir is not None:
        candidates.append(workspace_dir / "templates" / "motion" / tpl_filename)
        candidates.append(workspace_dir / "templates" / tpl_filename)
    candidates.append(templates_dir / "motion" / tpl_filename)
    candidates.append(templates_dir / tpl_filename)
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _prepare_motion_spec(template_name: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Pre-process ``html_motion`` template data (Pygments code / difflib rubric diffs)."""
    data = dict(spec)
    if template_name == "animated_code_diff":
        mode = str(data.get("mode", "rubric")).strip().lower()
        language = str(data.get("language", "python"))
        raw_hunks = data.get("hunks")
        if raw_hunks:
            rendered_hunks: list[dict[str, Any]] = []
            for hunk in raw_hunks:
                h = dict(hunk)
                before_txt = str(h.get("before", ""))
                after_txt = str(h.get("after", ""))
                if mode == "code":
                    h_lang = str(h.get("language", language))
                    h["before_html"] = "<br>".join(_highlight_code_lines(before_txt, h_lang))
                    h["after_html"] = "<br>".join(_highlight_code_lines(after_txt, h_lang))
                elif h.get("auto_word_diff", True):
                    bh, ah, _ = _compute_word_diff_html(before_txt, after_txt)
                    h["before_html"] = bh
                    h["after_html"] = ah
                else:
                    h["before_html"] = html_lib.escape(before_txt)
                    h["after_html"] = html_lib.escape(after_txt)
                rendered_hunks.append(h)
            data["rendered_hunks"] = rendered_hunks
        else:
            before_txt = str(data.get("before_text", ""))
            after_txt = str(data.get("after_text", ""))
            if mode == "code":
                data["rendered_before_lines"] = (
                    _highlight_code_lines(before_txt, language) if before_txt else []
                )
                data["rendered_after_lines"] = (
                    _highlight_code_lines(after_txt, language) if after_txt else []
                )
            else:
                b_raw = before_txt.splitlines()
                a_raw = after_txt.splitlines()
                if data.get("auto_word_diff", True) and b_raw and a_raw:
                    if len(b_raw) == len(a_raw):
                        b_htmls: list[str] = []
                        a_htmls: list[str] = []
                        for bl, al in zip(b_raw, a_raw, strict=True):
                            bh, ah, _ = _compute_word_diff_html(bl, al)
                            b_htmls.append(bh)
                            a_htmls.append(ah)
                        data["rendered_before_lines"] = b_htmls
                        data["rendered_after_lines"] = a_htmls
                    else:
                        bh, ah, _ = _compute_word_diff_html(before_txt, after_txt)
                        data["rendered_before_lines"] = [bh]
                        data["rendered_after_lines"] = [ah]
                else:
                    data["rendered_before_lines"] = [html_lib.escape(ln) for ln in b_raw]
                    data["rendered_after_lines"] = [html_lib.escape(ln) for ln in a_raw]
    return data


def _render_html_motion_asset(
    *,
    template_name: str,
    spec: dict[str, Any],
    asset_width_px: int | None,
    out_mp4: Path,
    out_keyframe_png: Path,
    expected_anchors: list[str],
    renderer: Any,
    templates_dir: Path,
    fonts_dir: Path,
    workspace_dir: Path | None = None,
) -> dict[str, Any]:
    clean_name = template_name.removesuffix(".html")
    default_duration = 4.0 if clean_name == "animated_code_diff" else 1.8
    duration_s = float(spec.get("duration_s", default_duration))
    if duration_s < MOTION_MIN_DURATION_S or duration_s > MOTION_MAX_DURATION_S:
        raise AssetRenderError(
            f"html_motion duration_s={duration_s} outside allowed range "
            f"[{MOTION_MIN_DURATION_S}, {MOTION_MAX_DURATION_S}]."
        )

    fps = int(spec.get("fps", 30))
    if fps < 1 or fps > 120:
        raise AssetRenderError(f"html_motion fps={fps} outside allowed range [1, 120].")

    default_w = 1200 if clean_name == "animated_code_diff" else 1920
    default_h = 720 if clean_name == "animated_code_diff" else 1080
    if "width_px" in spec and spec["width_px"] is not None:
        width_px = int(spec["width_px"])
    elif asset_width_px is not None:
        width_px = int(asset_width_px)
    else:
        width_px = default_w
    height_px = int(spec.get("height_px", default_h))
    # Force even dimensions for yuv420p H.264 compatibility
    width_px = max(2, width_px - (width_px % 2))
    height_px = max(2, height_px - (height_px % 2))

    default_keyframe_ratio = 0.80 if clean_name == "animated_code_diff" else 0.55
    raw_kf = spec.get("keyframe_t_s", spec.get("keyframe_time_s"))
    keyframe_t_s = float(raw_kf) if raw_kf is not None else duration_s * default_keyframe_ratio

    tpl_path = _resolve_motion_template_path(
        template_name, templates_dir, workspace_dir=workspace_dir
    )
    if tpl_path is None:
        raise AssetRenderError(
            f"html_motion template {template_name!r} not found under {templates_dir / 'motion'}."
        )

    search_dirs: list[str] = [str(tpl_path.parent)]
    for extra_dir in (templates_dir / "motion", templates_dir):
        s_dir = str(extra_dir)
        if extra_dir.is_dir() and s_dir not in search_dirs:
            search_dirs.append(s_dir)

    env = Environment(
        loader=FileSystemLoader(search_dirs),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.globals["icon"] = render_lucide_svg_icon
    template = env.get_template(tpl_path.name)
    font_uris = {p.name: p.resolve().as_uri() for p in sorted(fonts_dir.glob("*.ttf"))}
    prepared = _prepare_motion_spec(clean_name, spec)
    rendered_html = template.render(
        spec=prepared,
        width_px=width_px,
        height_px=height_px,
        font_uris=font_uris,
    )

    if not hasattr(renderer, "render_motion"):
        raise AssetRenderError(
            f"Configured card_renderer ({type(renderer).__name__}) does not support html_motion; "
            "use PlaywrightCardRenderer."
        )

    return renderer.render_motion(
        rendered_html,
        width_px=width_px,
        height_px=height_px,
        fps=fps,
        duration_s=duration_s,
        keyframe_t_s=keyframe_t_s,
        out_mp4=out_mp4,
        out_keyframe_png=out_keyframe_png,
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


CTL_DARK_VIRIDIS_STOPS: tuple[str, ...] = (
    "#141923",  # low / obsidian floor
    "#236B8E",  # deep 3b1b blue
    "#58C4DD",  # canonical BLUE_C
    "#83C167",  # canonical GREEN_C
    "#FFFF00",  # peak YELLOW_C
)


def _register_ctl_colormaps() -> None:
    """Idempotently register the dark-slate perceptually uniform ``ctl_dark_viridis`` colormap."""
    import matplotlib
    from matplotlib.colors import LinearSegmentedColormap

    if "ctl_dark_viridis" not in matplotlib.colormaps:
        cmap = LinearSegmentedColormap.from_list(
            "ctl_dark_viridis", list(CTL_DARK_VIRIDIS_STOPS), N=256
        ).with_extremes(bad="#0F141D")
        matplotlib.colormaps.register(cmap, name="ctl_dark_viridis")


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
    _register_ctl_colormaps()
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
                    cmap = str(spec.get("cmap", "ctl_dark_viridis"))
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
                    if bool(spec.get("masked_hatch", False)):
                        hatch_mask = (
                            mask | np.isnan(matrix) if mask is not None else np.isnan(matrix)
                        )
                        if bool(hatch_mask.any()):
                            from matplotlib.patches import Rectangle as MplRect

                            hatch_pattern = str(spec.get("masked_hatch_pattern", "///"))
                            for r in range(n_rows):
                                for c in range(n_cols):
                                    if bool(hatch_mask[r, c]):
                                        ax.add_patch(
                                            MplRect(
                                                (float(c), float(r)),
                                                1.0,
                                                1.0,
                                                facecolor="#0F141D",
                                                edgecolor="#3A4350",
                                                hatch=hatch_pattern,
                                                linewidth=0.6,
                                                zorder=3,
                                            )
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


GENMEDIA_PRODUCERS: frozenset[str] = frozenset({"editorial_plate", "icon_emblem"})


def _template_file_hash(
    producer: str,
    template: str | None,
    templates_dir: Path,
    *,
    icons_path: Path | None = None,
    workspace_dir: Path | None = None,
) -> str:
    if producer == "html_card":
        tpl_name = template or "comparison_card"
        tpl_file = templates_dir / (tpl_name if tpl_name.endswith(".html") else f"{tpl_name}.html")
        base_file = templates_dir / "_base_card.html"
        parts: dict[str, str] = {}
        if base_file.is_file():
            parts["_base_card.html"] = file_sha256(base_file)
        if tpl_file.is_file():
            parts[tpl_file.name] = file_sha256(tpl_file)
        resolved_icons = icons_path or resolve_icons_path()
        if resolved_icons.is_file():
            parts["lucide_paths.json"] = file_sha256(resolved_icons)
        return canonical_sha256(parts)
    if producer == "html_motion":
        tpl_name = template or "act_stinger"
        tpl_file = _resolve_motion_template_path(
            tpl_name, templates_dir, workspace_dir=workspace_dir
        )
        parts = {}
        if tpl_file is not None and tpl_file.is_file():
            parts[tpl_file.name] = file_sha256(tpl_file)
        resolved_icons = icons_path or resolve_icons_path()
        if resolved_icons.is_file():
            parts["lucide_paths.json"] = file_sha256(resolved_icons)
        return canonical_sha256(parts)
    if producer == "d2_diagram":
        p = templates_dir / "d2_3b1b_preamble.d2"
        return file_sha256(p) if p.is_file() else canonical_sha256({})
    if producer == "mpl_chart":
        p = templates_dir / "3b1b_dark.mplstyle"
        return file_sha256(p) if p.is_file() else canonical_sha256({})
    return canonical_sha256({})


def _resolve_genmedia_bible_and_dir(
    *,
    visual_bible: BookVisualBible | None = None,
    visual_bible_path: Path | None = None,
    book_dir: Path | None = None,
    workspace: Path | None = None,
) -> tuple[BookVisualBible | None, Path | None]:
    """Resolve ``(BookVisualBible, book_dir)`` from explicit args or workspace discovery."""
    if visual_bible is not None:
        resolved_dir = book_dir
        if resolved_dir is None and visual_bible_path is not None:
            resolved_dir = (
                visual_bible_path.resolve().parent
                if visual_bible_path.is_file()
                else visual_bible_path.resolve()
            )
        if resolved_dir is None and workspace is not None:
            resolved_dir = workspace.resolve().parent
        return visual_bible, resolved_dir

    if visual_bible_path is not None:
        vp = Path(visual_bible_path).resolve()
        bible_file = vp / "visual_bible.json" if vp.is_dir() else vp
        if bible_file.is_file():
            return load_visual_bible(bible_file), bible_file.parent
        return None, None

    if workspace is not None:
        import visual_bible as visual_bible_mod

        return visual_bible_mod.resolve_book_visual_bible(workspace)

    return None, None


def _resolve_project_saturation_boost(workspace: Path | None) -> float:
    if workspace is not None:
        proj_json = workspace / "project.json"
        if proj_json.is_file():
            with contextlib.suppress(OSError, ValueError, RuntimeError):
                return float(load_project_manifest(proj_json).config.saturation_boost)
    return 1.30


def _resolve_project_visual_tier(workspace: Path | None) -> str:
    if workspace is not None:
        proj_json = workspace / "project.json"
        if proj_json.is_file():
            with contextlib.suppress(OSError, ValueError, RuntimeError):
                return str(load_project_manifest(proj_json).config.visual_tier)
    return "editorial_standard"


def expected_asset_spec_hash(
    asset_spec: AssetSpec | Mapping[str, Any],
    *,
    workspace: Path | None = None,
    symbol_palette: Mapping[str, Any] | None = None,
    templates_dir: Path | None = None,
    fonts_dir: Path | None = None,
    fonts_hash: str | None = None,
    icons_path: Path | None = None,
    visual_bible: BookVisualBible | None = None,
    visual_bible_path: Path | None = None,
    visual_bible_sha256: str | None = None,
    saturation_boost: float | None = None,
) -> str:
    """Compute the canonical Node N3c ``spec_hash`` shared by ``render_assets.py`` & ``render_scene.py``.

    For ``editorial_plate`` and ``icon_emblem``, automatically incorporates
    ``visual_bible.visual_bible_sha256`` and ``project.config.saturation_boost`` so
    ``render_assets.compile_asset()`` and ``render_scene._scene_assets_need_rebuild()``
    remain strictly in sync without drift.

    For ``html_card``, ``d2_diagram``, ``mpl_chart``, and ``html_motion``, omits
    ``visual_bible_sha256`` and ``saturation_boost`` so visual-bible edits invalidate
    ONLY GenMedia plates.
    """
    data = (
        asset_spec.model_dump(mode="json")
        if isinstance(asset_spec, AssetSpec)
        else dict(asset_spec)
    )
    producer = str(data["producer"])
    template = data.get("template")
    width_px = int(data.get("width_px", 1200))
    dpr = int(data.get("dpr", 3))
    spec_payload = dict(data.get("spec") or {})

    t_dir = templates_dir or resolve_templates_dir()
    f_hash = (
        fonts_hash
        if fonts_hash is not None
        else _compute_font_dir_hash(fonts_dir or resolve_fonts_dir())
    )
    tpl_sha = _template_file_hash(
        producer,
        template,
        t_dir,
        icons_path=icons_path,
        workspace_dir=workspace,
    )

    resolved_vb_sha = ""
    resolved_sat_boost: float | None = None
    if producer in GENMEDIA_PRODUCERS:
        if visual_bible_sha256 is not None:
            resolved_vb_sha = visual_bible_sha256
        else:
            bible, _ = _resolve_genmedia_bible_and_dir(
                visual_bible=visual_bible,
                visual_bible_path=visual_bible_path,
                workspace=workspace,
            )
            resolved_vb_sha = bible.visual_bible_sha256 if bible is not None else ""

        resolved_sat_boost = (
            float(saturation_boost)
            if saturation_boost is not None
            else _resolve_project_saturation_boost(workspace)
        )

    return compute_asset_spec_hash(
        {
            "producer": producer,
            "template": template,
            "spec": spec_payload,
            "width_px": width_px,
            "dpr": dpr,
        },
        template_sha256=tpl_sha,
        symbol_palette=symbol_palette or {},
        fonts_sha256=f_hash,
        visual_bible_sha256=resolved_vb_sha,
        saturation_boost=resolved_sat_boost,
    )


def _should_bypass_fallback_cache(
    *,
    qa_paths: tuple[Path, Path],
    has_live_genmedia: bool,
) -> bool:
    """Return True if a cached fallback came from an offline/disabled run and live GenMedia is ready."""
    if not has_live_genmedia:
        return False
    for qa_path in qa_paths:
        if qa_path.is_file():
            with contextlib.suppress(OSError, json.JSONDecodeError, ValueError, TypeError):
                qa_data = json.loads(qa_path.read_text(encoding="utf-8"))
                reason = str(qa_data.get("reason", "")).lower()
                return any(
                    tok in reason
                    for tok in (
                        "--no-genmedia",
                        "deterministic_pro",
                        "gemini_api_key is unset",
                        "bookvisualbible not found",
                    )
                )
    return False


def compile_asset(
    asset_spec: AssetSpec | Mapping[str, Any],
    *,
    assets_dir: Path,
    workspace_dir: Path | None = None,
    symbol_palette: Mapping[str, Any] | None = None,
    card_renderer: CardRenderer | None = None,
    force: bool = False,
    templates_dir: Path | None = None,
    fonts_dir: Path | None = None,
    visual_bible: BookVisualBible | None = None,
    visual_bible_path: Path | None = None,
    book_dir: Path | None = None,
    saturation_boost: float | None = None,
    visual_tier: str | None = None,
    no_genmedia: bool = False,
    batch: bool = False,
    skip_vlm_qa: bool = False,
    genmedia_client: Any | None = None,
    billing_out: dict[str, Any] | None = None,
) -> tuple[AssetCacheRecord, AssetAnchorsManifest, bool]:
    """Compile a single asset spec with content-addressed SHA-256 caching.

    Returns ``(AssetCacheRecord, AssetAnchorsManifest, was_cached)``.
    """
    t_dir = templates_dir or resolve_templates_dir()
    f_dir = fonts_dir or resolve_fonts_dir()
    assets_dir.mkdir(parents=True, exist_ok=True)

    is_pydantic_spec = isinstance(asset_spec, AssetSpec)
    asset_dict = asset_spec.model_dump(mode="json") if is_pydantic_spec else dict(asset_spec)

    asset_id = str(asset_dict["asset_id"])
    producer = str(asset_dict["producer"])
    template = asset_dict.get("template")
    width_px = int(asset_dict.get("width_px", 1200))
    dpr = int(asset_dict.get("dpr", 3))
    expected_anchors = list(asset_dict.get("expected_anchors") or [])
    expected_routes = list(asset_dict.get("expected_routes") or [])
    spec_payload = dict(asset_dict.get("spec") or {})

    is_motion = producer == "html_motion"
    is_genmedia = producer in GENMEDIA_PRODUCERS

    resolved_bible: BookVisualBible | None = None
    resolved_book_dir: Path | None = None
    resolved_vb_sha = ""
    resolved_sat_boost = 1.30
    resolved_visual_tier = (
        visual_tier if visual_tier is not None else _resolve_project_visual_tier(workspace_dir)
    )

    if is_genmedia:
        resolved_bible, resolved_book_dir = _resolve_genmedia_bible_and_dir(
            visual_bible=visual_bible,
            visual_bible_path=visual_bible_path,
            book_dir=book_dir,
            workspace=workspace_dir,
        )
        resolved_vb_sha = resolved_bible.visual_bible_sha256 if resolved_bible is not None else ""
        resolved_sat_boost = (
            float(saturation_boost)
            if saturation_boost is not None
            else _resolve_project_saturation_boost(workspace_dir)
        )

    spec_hash = expected_asset_spec_hash(
        asset_dict,
        workspace=workspace_dir,
        symbol_palette=symbol_palette,
        templates_dir=t_dir,
        fonts_dir=f_dir,
        visual_bible_sha256=resolved_vb_sha if is_genmedia else None,
        saturation_boost=resolved_sat_boost if is_genmedia else None,
    )
    sh = short_hash(spec_hash)

    versioned_png = (
        assets_dir / f"{asset_id}_{sh}_keyframe.png"
        if is_motion
        else assets_dir / f"{asset_id}_{sh}.png"
    )
    versioned_mp4 = assets_dir / f"{asset_id}_{sh}.mp4"
    versioned_anchors = assets_dir / f"{asset_id}_{sh}.anchors.json"
    versioned_qa = assets_dir / f"{asset_id}_{sh}.qa.json"

    stable_png = assets_dir / f"{asset_id}.png"
    stable_keyframe_png = assets_dir / f"{asset_id}_keyframe.png"
    stable_mp4 = assets_dir / f"{asset_id}.mp4"
    stable_anchors = assets_dir / f"{asset_id}.anchors.json"
    stable_qa = assets_dir / f"{asset_id}.qa.json"

    def _rel(p: Path) -> str:
        if workspace_dir is not None:
            try:
                logical = p.parent.resolve() / p.name
                return logical.relative_to(workspace_dir.resolve()).as_posix()
            except ValueError:
                pass
        return p.as_posix()

    # Fast cache hit check
    cache_files_present = (
        versioned_png.is_file()
        and versioned_anchors.is_file()
        and (not is_motion or (versioned_mp4.is_file() and versioned_mp4.stat().st_size > 0))
    )
    if not force and cache_files_present:
        with contextlib.suppress(OSError, ValueError, KeyError, RuntimeError):
            with Image.open(versioned_png) as im:
                im.verify()
            manifest = AssetAnchorsManifest.model_validate_json(
                versioned_anchors.read_text(encoding="utf-8")
            )
            missing_a = [a for a in expected_anchors if a not in manifest.anchors]
            missing_r = [r for r in expected_routes if r not in manifest.routes]
            cache_eligible = manifest.spec_hash == spec_hash and not missing_a and not missing_r

            if cache_eligible and is_genmedia:
                want_fallback = no_genmedia or (resolved_visual_tier == "deterministic_pro")
                if want_fallback and not manifest.fallback_used:
                    cache_eligible = False
                elif not want_fallback and manifest.fallback_used:
                    has_live_genmedia = resolved_bible is not None and (
                        genmedia_client is not None
                        or bool(os.environ.get("GEMINI_API_KEY", "").strip())
                    )
                    if _should_bypass_fallback_cache(
                        qa_paths=(versioned_qa, stable_qa),
                        has_live_genmedia=has_live_genmedia,
                    ):
                        cache_eligible = False

            # Verify multi-layer files exist on disk for cached multi-layer GenMedia plates
            if cache_eligible and is_genmedia and manifest.layers:
                for lkey, lraw in manifest.layers.items():
                    v_layer = assets_dir / f"{asset_id}_{sh}_{lkey}.png"
                    s_layer = assets_dir / f"{asset_id}_{lkey}.png"
                    if v_layer.is_file():
                        if not s_layer.exists() or s_layer.resolve() != v_layer.resolve():
                            _atomic_link_or_copy(v_layer, s_layer)
                    else:
                        cand = (
                            (workspace_dir / lraw)
                            if (workspace_dir is not None and not Path(lraw).is_absolute())
                            else Path(lraw)
                        )
                        if not cand.is_file() and not s_layer.is_file():
                            cache_eligible = False
                            break

            if cache_eligible:
                if not stable_png.exists() or stable_png.resolve() != versioned_png.resolve():
                    _atomic_link_or_copy(versioned_png, stable_png)
                if is_motion:
                    if (
                        not stable_keyframe_png.exists()
                        or stable_keyframe_png.resolve() != versioned_png.resolve()
                    ):
                        _atomic_link_or_copy(versioned_png, stable_keyframe_png)
                    if not stable_mp4.exists() or stable_mp4.resolve() != versioned_mp4.resolve():
                        _atomic_link_or_copy(versioned_mp4, stable_mp4)
                if (
                    not stable_anchors.exists()
                    or stable_anchors.resolve() != versioned_anchors.resolve()
                ):
                    _atomic_link_or_copy(versioned_anchors, stable_anchors)
                qa_rel_cached: str | None = None
                if is_genmedia:
                    if versioned_qa.is_file():
                        if not stable_qa.exists() or stable_qa.resolve() != versioned_qa.resolve():
                            _atomic_link_or_copy(versioned_qa, stable_qa)
                        qa_rel_cached = _rel(stable_qa)
                    elif stable_qa.is_file():
                        qa_rel_cached = _rel(stable_qa)

                record = AssetCacheRecord(
                    asset_id=asset_id,
                    producer=producer,  # type: ignore[arg-type]
                    spec_hash=spec_hash,
                    png_path=_rel(stable_keyframe_png) if is_motion else _rel(stable_png),
                    anchors_path=_rel(stable_anchors),
                    png_sha256=file_sha256(versioned_png),
                    anchors_sha256=file_sha256(versioned_anchors),
                    status="done",
                    visual_bible_sha256=(
                        resolved_vb_sha if (is_genmedia and resolved_vb_sha) else None
                    ),
                    mp4_path=_rel(stable_mp4) if is_motion else None,
                    mp4_sha256=file_sha256(versioned_mp4) if is_motion else None,
                    layers=dict(manifest.layers),
                    layer_paths=list(manifest.layers.values()),
                    qa_json_path=qa_rel_cached,
                    fallback_used=manifest.fallback_used,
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
    elif producer == "html_motion":
        explicit_asset_w: int | None
        if is_pydantic_spec:
            explicit_asset_w = width_px if "width_px" in asset_spec.model_fields_set else None
        else:
            explicit_asset_w = (
                int(asset_dict["width_px"])
                if ("width_px" in asset_dict and asset_dict["width_px"] is not None)
                else None
            )
        temp_renderer: PlaywrightCardRenderer | None = None
        active_renderer: Any = card_renderer
        if active_renderer is None:
            temp_renderer = PlaywrightCardRenderer()
            active_renderer = temp_renderer
        try:
            raw_out = _render_html_motion_asset(
                template_name=str(template or "act_stinger"),
                spec=spec_payload,
                asset_width_px=explicit_asset_w,
                out_mp4=versioned_mp4,
                out_keyframe_png=versioned_png,
                expected_anchors=expected_anchors,
                renderer=active_renderer,
                templates_dir=t_dir,
                fonts_dir=f_dir,
                workspace_dir=workspace_dir,
            )
        finally:
            if temp_renderer is not None:
                temp_renderer.close()
        raw_out["mp4_path"] = _rel(stable_mp4)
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
    elif is_genmedia:
        import genmedia_assets

        raw_out = genmedia_assets.render_genmedia_asset(
            asset_id=asset_id,
            producer=producer,
            spec=spec_payload,
            out_dir=assets_dir,
            visual_bible=resolved_bible,
            saturation_boost=resolved_sat_boost,
            batch=batch,
            no_genmedia=no_genmedia,
            skip_vlm_qa=skip_vlm_qa,
            client=genmedia_client,
            book_dir=resolved_book_dir,
            workspace_dir=workspace_dir,
            spec_hash_short=sh,
            out_png=versioned_png,
            expected_anchors=expected_anchors,
            dpr=dpr,
            visual_tier=resolved_visual_tier,
        )
        if billing_out is not None and isinstance(raw_out.get("billing"), Mapping):
            b = raw_out["billing"]
            billing_out["genmedia_images_generated"] = int(
                billing_out.get("genmedia_images_generated", 0)
            ) + int(b.get("genmedia_images_generated", 0))
            billing_out["genmedia_layers_billed"] = int(
                billing_out.get("genmedia_layers_billed", 0)
            ) + int(b.get("genmedia_layers_billed", 0))
            billing_out["genmedia_vlm_qa_calls"] = int(
                billing_out.get("genmedia_vlm_qa_calls", 0)
            ) + int(b.get("genmedia_vlm_qa_calls", 0))
            billing_out["estimated_api_cost_usd"] = round(
                float(billing_out.get("estimated_api_cost_usd", 0.0))
                + float(b.get("estimated_api_cost_usd", 0.0)),
                6,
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
        layers=dict(raw_out.get("layers") or {}),
        mp4_path=raw_out.get("mp4_path"),
        duration_s=raw_out.get("duration_s"),
        frame_count=raw_out.get("frame_count"),
        fallback_used=bool(raw_out.get("fallback_used", False)),
        cohesion_score=raw_out.get("cohesion_score"),
        gate_b5_metrics=dict(raw_out.get("gate_b5_metrics") or {}),
    )

    if missing_anchors or missing_routes:
        raise MissingAnchorError(
            f"Asset {asset_id!r} missing required anchors/routes: "
            f"missing_anchors={missing_anchors} (available={sorted(manifest.anchors)}), "
            f"missing_routes={missing_routes} (available={sorted(manifest.routes)})."
        )

    save_json_atomic(versioned_anchors, manifest)
    if is_motion:
        _atomic_link_or_copy(versioned_mp4, stable_mp4)
        _atomic_link_or_copy(versioned_png, stable_keyframe_png)
        _atomic_link_or_copy(versioned_png, stable_png)
    else:
        _atomic_link_or_copy(versioned_png, stable_png)
    _atomic_link_or_copy(versioned_anchors, stable_anchors)

    record = AssetCacheRecord(
        asset_id=asset_id,
        producer=producer,  # type: ignore[arg-type]
        spec_hash=spec_hash,
        png_path=_rel(stable_keyframe_png) if is_motion else _rel(stable_png),
        anchors_path=_rel(stable_anchors),
        png_sha256=file_sha256(versioned_png),
        anchors_sha256=file_sha256(versioned_anchors),
        status="done",
        visual_bible_sha256=(resolved_vb_sha if (is_genmedia and resolved_vb_sha) else None),
        mp4_path=_rel(stable_mp4) if is_motion else None,
        mp4_sha256=file_sha256(versioned_mp4) if is_motion else None,
        layers=dict(raw_out.get("layers") or {}),
        layer_paths=list(raw_out.get("layer_paths") or []),
        qa_json_path=raw_out.get("qa_json_path"),
        fallback_used=bool(raw_out.get("fallback_used", False)),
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
    visual_tier: str | None = None,
    no_genmedia: bool = False,
    batch: bool = False,
    skip_vlm_qa: bool = False,
    visual_bible_path: Path | None = None,
    genmedia_client: Any | None = None,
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
        a.get("producer") in ("html_card", "html_motion")
        for sc in selected_scenes
        for a in (sc.get("assets") or [])
    )
    needs_motion = any(
        a.get("producer") == "html_motion"
        for sc in selected_scenes
        for a in (sc.get("assets") or [])
    )
    needs_genmedia = any(
        a.get("producer") in GENMEDIA_PRODUCERS
        for sc in selected_scenes
        for a in (sc.get("assets") or [])
    )
    if needs_html:
        if card_engine == "takumi" and not needs_motion:
            renderer = TakumiCardRenderer()
        else:
            renderer = PlaywrightCardRenderer()

    project_json = workspace / "project.json"
    manifest = load_project_manifest(project_json) if project_json.is_file() else None
    effective_visual_tier = (
        visual_tier
        if visual_tier is not None
        else (manifest.config.visual_tier if manifest is not None else "editorial_standard")
    )
    effective_sat_boost = float(manifest.config.saturation_boost) if manifest is not None else 1.30

    resolved_bible: BookVisualBible | None = None
    resolved_book_dir: Path | None = None
    if needs_genmedia:
        resolved_bible, resolved_book_dir = _resolve_genmedia_bible_and_dir(
            visual_bible_path=visual_bible_path,
            workspace=workspace,
        )

    billing_totals: dict[str, Any] = {
        "genmedia_images_generated": 0,
        "genmedia_layers_billed": 0,
        "genmedia_vlm_qa_calls": 0,
        "estimated_api_cost_usd": 0.0,
    }
    summary: dict[str, Any] = {
        "workspace": str(workspace),
        "visual_tier": "deterministic_pro" if no_genmedia else effective_visual_tier,
        "scenes": {},
    }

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
                    visual_bible=resolved_bible,
                    book_dir=resolved_book_dir,
                    saturation_boost=effective_sat_boost,
                    visual_tier=effective_visual_tier,
                    no_genmedia=no_genmedia,
                    batch=batch,
                    skip_vlm_qa=skip_vlm_qa,
                    genmedia_client=genmedia_client,
                    billing_out=billing_totals,
                )
                scene_records[rec.asset_id] = rec
                stat: dict[str, Any] = {
                    "asset_id": rec.asset_id,
                    "producer": rec.producer,
                    "spec_hash": rec.spec_hash,
                    "cached": cached,
                    "png_path": rec.png_path,
                    "anchors_path": rec.anchors_path,
                }
                if rec.mp4_path:
                    stat["mp4_path"] = rec.mp4_path
                if rec.fallback_used:
                    stat["fallback_used"] = True
                if rec.layers:
                    stat["layers"] = dict(rec.layers)
                scene_stats.append(stat)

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

    if needs_genmedia:
        summary["genmedia_telemetry"] = billing_totals

    if update_project and manifest is not None:
        if (
            billing_totals["genmedia_images_generated"] > 0
            or billing_totals["genmedia_layers_billed"] > 0
            or billing_totals["genmedia_vlm_qa_calls"] > 0
            or billing_totals["estimated_api_cost_usd"] > 0.0
        ):
            manifest.telemetry.genmedia_images_generated += int(
                billing_totals["genmedia_images_generated"]
            )
            manifest.telemetry.genmedia_layers_billed += int(
                billing_totals["genmedia_layers_billed"]
            )
            manifest.telemetry.genmedia_vlm_qa_calls += int(billing_totals["genmedia_vlm_qa_calls"])
            added_cost = float(billing_totals["estimated_api_cost_usd"])
            manifest.telemetry.genmedia_estimated_usd = round(
                manifest.telemetry.genmedia_estimated_usd + added_cost, 6
            )
            manifest.telemetry.estimated_api_cost_usd = round(
                manifest.telemetry.estimated_api_cost_usd + added_cost, 6
            )
        manifest.updated_at = datetime.now(UTC)
        save_project_manifest(manifest, project_json)

    return summary


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="render_assets.py",
        description=(
            "Compile HTML/D2/Matplotlib/Motion/GenMedia lecture assets to PNG/MP4 + anchors.json."
        ),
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
    parser.add_argument(
        "--visual-tier",
        choices=("deterministic_pro", "editorial_standard"),
        default=None,
        help="Override project.json visual_tier for GenMedia compilation.",
    )
    parser.add_argument(
        "--no-genmedia",
        action="store_true",
        help=(
            "Force deterministic_pro fallback for editorial_plate/icon_emblem "
            "(html_motion still renders locally at $0)."
        ),
    )
    parser.add_argument(
        "--batch",
        action="store_true",
        help="Use Gemini Batch/Flex tier (service_tier='flex', 50%% off) for GenMedia calls.",
    )
    parser.add_argument(
        "--skip-vlm-qa",
        action="store_true",
        help="Skip Gate B.5 VLM QA calls (deterministic NumPy telemetry still runs).",
    )
    parser.add_argument(
        "--visual-bible",
        type=Path,
        default=None,
        help="Optional explicit path to visual_bible.json (auto-discovered if omitted).",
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
            visual_tier=args.visual_tier,
            no_genmedia=args.no_genmedia,
            batch=args.batch,
            skip_vlm_qa=args.skip_vlm_qa,
            visual_bible_path=args.visual_bible.resolve() if args.visual_bible else None,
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
