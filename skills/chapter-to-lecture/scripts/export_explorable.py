"""Milestone 3C: Dual-Mode Zero-Dependency HTML Explorable Compiler (`export_explorable.py`).

Compiles a single self-contained, zero-CDN `05_output/explorable.html` (<= 2.5 MB
default, or multi-file `--static-dir` fallback) directly from:
  1. `02_pedagogy/director_storyboard.json` (`DirectorStoryboard`)
  2. Frozen `02_pedagogy/experiments/<exp_id>.json` (`ExperimentArtifact` verified
     via `run_experiments.load_and_verify_experiment()` SHA-256 integrity gate)
  3. `05_output/assembly_report.json` `chapters[]` (`youtu.be/<ID>?t=<sec>` deep-links)
  4. Optional before/after NB3 plates downscaled to `<= 960px` (`BICUBIC`)

Activates `window.__ctlMode = "interactive"` across dual-mode widgets
(`kappa_chance_explorer` with `85%/80% Email Case` and `98/2 Skew Trap` presets,
plus `eval_harness_replay` and `sim_playground_canvas` when experiment JSON exists),
inlines `ctl_tokens.json` CSS tokens and ONLY the minimal required MIT/ISC vendor
assets from `assets/vendor/`, and enforces a Dual-Viewport Playwright QA Gate
(Desktop `1280×900` + Mobile `390×844`) verifying 0 external requests, 0 console/page
errors, 0 horizontal overflow, 0 `[data-no-overlap]` overlaps, and exact
`EXPLORABLE_PRESET_MATH` DOM arithmetic!
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import logging
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import jinja2
from PIL import Image

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import ctl_tokens
import render_assets
import run_experiments
import schemas

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants & Contracts
# ---------------------------------------------------------------------------

DEFAULT_YOUTUBE_ID = "YOUR_VIDEO_ID"
MAX_SINGLE_FILE_BYTES = int(2.5 * 1024 * 1024)  # 2.5 MB budget (Hook 7.3)
MAX_SCRUBBER_IMAGE_WIDTH_PX = 960

YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
YOUTUBE_URL_RE = re.compile(r"https://youtu\.be/([A-Za-z0-9_-]+)\?t=(\d+)")

EXPLORABLE_MARKER = "<!-- CTL_SPEC3_EXPLORABLE_LINK -->"
EXPLORABLE_BLOCK_START = "<!-- CTL_SPEC3_EXPLORABLE_LINK_START -->"
EXPLORABLE_BLOCK_END = "<!-- CTL_SPEC3_EXPLORABLE_LINK_END -->"

DESKTOP_VIEWPORT = (1280, 900)
MOBILE_VIEWPORT = (390, 844)

# Exact ground truth for EXPLORABLE_PRESET_MATH functional self-test
EXPECTED_PRESET_MATH: dict[str, dict[str, float]] = {
    "email_85_80": {"pe": 0.710, "kappa": 0.482759, "tol": 0.005},
    "skew_98_2": {"pe": 0.873248, "kappa": 0.250505, "tol": 0.005},
}


class ExplorableExportError(RuntimeError):
    """Base error for Milestone 3C explorable compilation and Playwright QA."""


class ExplorableQAGateError(ExplorableExportError):
    """Raised when the dual-viewport Playwright QA gate detects violations."""


# ---------------------------------------------------------------------------
# Path & Template Resolution
# ---------------------------------------------------------------------------


def resolve_explorable_templates_dir(plugin_root: Path | None = None) -> Path:
    root = (
        plugin_root.expanduser().resolve()
        if plugin_root is not None
        else Path(__file__).resolve().parents[3]
    )
    return root / "skills" / "chapter-to-lecture" / "templates" / "explorable"


def _format_mmss(seconds: int) -> str:
    sec = max(0, int(seconds))
    mins, rem = divmod(sec, 60)
    return f"{mins:02d}:{rem:02d}"


def _escape_json_for_script(obj: Any) -> str:
    """Serialize JSON safely for inline ``<script>`` tags (preventing ``</script>`` breaks)."""
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


# ---------------------------------------------------------------------------
# Selective Minimal Vendor Asset Inlining (Zero Unused Bloat, Zero External URLs)
# ---------------------------------------------------------------------------


def select_required_vendor_libs(mounted_widgets: Sequence[str]) -> list[str]:
    """Select ONLY the MIT/ISC vendor libs required by actually mounted widgets.

    Never dumps unused ``three.module.js`` or ``@xterm/xterm`` into pure-SVG/eval explorables!
    """
    widget_set = {str(w).strip() for w in mounted_widgets if str(w).strip()}
    libs: list[str] = ["ctl", "katex"]
    if widget_set & {"data_morph_katex"}:
        libs.extend(["d3", "flubber", "roughjs"])
    if "world_3d_orbit" in widget_set:
        libs.append("three")
    if "terminal_notebook_replay" in widget_set:
        libs.append("xterm")
    # Preserve order while deduplicating
    seen: set[str] = set()
    ordered: list[str] = []
    for lib in libs:
        if lib not in seen:
            seen.add(lib)
            ordered.append(lib)
    return ordered


def _inline_katex_css_offline(katex_dir: Path, *, embed_all_woff2: bool = False) -> str:
    """Rewrite ``katex.min.css`` so it has ZERO external or broken relative ``url(...)`` requests.

    Replaces ``fonts/*.woff2`` references for core math faces with base64 data URIs
    and strips legacy ``.woff`` / ``.ttf`` fallback URLs cleanly.
    """
    css_path = katex_dir / "katex.min.css"
    if not css_path.is_file():
        return ""
    css = css_path.read_text(encoding="utf-8")

    core_woff2 = {
        "KaTeX_Main-Regular.woff2",
        "KaTeX_Main-Bold.woff2",
        "KaTeX_Main-Italic.woff2",
        "KaTeX_Math-Italic.woff2",
        "KaTeX_Size1-Regular.woff2",
        "KaTeX_Size2-Regular.woff2",
    }

    def _rewrite_font_face(match: re.Match[str]) -> str:
        block = match.group(0)
        woff2_match = re.search(r"url\((fonts/([^)]+\.woff2))\)", block)
        if not woff2_match:
            return ""
        fname = woff2_match.group(2)
        if not embed_all_woff2 and fname not in core_woff2:
            # Strip non-essential decorative font faces to keep single-file payload ultra-lean
            return ""
        font_file = katex_dir / "fonts" / fname
        if not font_file.is_file():
            return ""
        b64 = base64.b64encode(font_file.read_bytes()).decode("ascii")
        data_src = f'src:url("data:font/woff2;base64,{b64}") format("woff2")'
        return re.sub(r"src:[^;}]+", data_src, block, count=1)

    cleaned = re.sub(r"@font-face\{[^}]*\}", _rewrite_font_face, css)
    # Remove any stray relative fonts/ url() references
    cleaned = re.sub(r"url\(fonts/[^)]+\)", "none", cleaned)
    return cleaned


_CSS_VAR_DECL_RE = re.compile(r"(--ctl-[a-z0-9-]+)\s*:\s*([^;]+);")


def _extract_root_css_vars(tokens_css: str) -> dict[str, str]:
    """Extract canonical ``--ctl-*`` custom properties from ``ctl_tokens.render_css_variables``."""
    root_match = re.search(r":root\s*\{([^}]*)\}", tokens_css, re.DOTALL)
    body = root_match.group(1) if root_match else tokens_css
    return {m.group(1).strip(): m.group(2).strip() for m in _CSS_VAR_DECL_RE.finditer(body)}


def _build_theme_switcher_presets(
    plugin_root: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Build zero-CDN client-side 3-theme switcher presets from bundled V6 theme JSONs."""
    presets: dict[str, dict[str, Any]] = {}
    for tid in ctl_tokens.VALID_THEME_IDS:
        t_dict = ctl_tokens.load_theme_dict(tid, plugin_root=plugin_root)
        tok = ctl_tokens.compile_tokens_dict(t_dict)
        css = ctl_tokens.render_css_variables(tok)
        presets[tid] = {
            "theme_id": str(t_dict["theme_id"]),
            "polarity": str(t_dict["polarity"]),
            "card_chrome": str(t_dict["sub_engines"]["card_chrome"]),
            "vars": _extract_root_css_vars(css),
        }
    return presets


def _build_embedded_fonts_css(
    fonts_dir: Path,
    *,
    theme: Mapping[str, Any] | None = None,
) -> str:
    """Embed compact static OFL font faces for the active V6 theme when ``--embed-fonts`` is set."""
    tid = str((theme or {}).get("theme_id", ctl_tokens.DEFAULT_THEME_ID))
    if tid == "engineering_vellum":
        specs = [
            ("IBM Plex Sans", 400, "IBMPlexSans-Regular.ttf"),
            ("IBM Plex Sans", 600, "IBMPlexSans-SemiBold.ttf"),
            ("IBM Plex Sans", 700, "IBMPlexSans-Bold.ttf"),
            ("IBMPlexMono", 400, "IBMPlexMono-Regular.ttf"),
            ("IBMPlexMono", 700, "IBMPlexMono-Bold.ttf"),
        ]
    elif tid == "editorial_broadsheet":
        specs = [
            ("Source Serif 4", 400, "SourceSerif4-Regular.ttf"),
            ("Source Serif 4", 600, "SourceSerif4-SemiBold.ttf"),
            ("Source Serif 4", 700, "SourceSerif4-Bold.ttf"),
            ("IBM Plex Sans", 400, "IBMPlexSans-Regular.ttf"),
            ("IBM Plex Sans", 600, "IBMPlexSans-SemiBold.ttf"),
            ("IBMPlexMono", 400, "IBMPlexMono-Regular.ttf"),
            ("IBMPlexMono", 700, "IBMPlexMono-Bold.ttf"),
        ]
    else:
        specs = [
            ("Source Serif 4", 600, "SourceSerif4-SemiBold.ttf"),
            ("Source Serif 4", 700, "SourceSerif4-Bold.ttf"),
            ("Inter", 400, "Inter-Regular.ttf"),
            ("Inter", 700, "Inter-Bold.ttf"),
            ("JetBrainsMonoNL", 400, "JetBrainsMonoNL-Regular.ttf"),
            ("JetBrainsMonoNL", 700, "JetBrainsMonoNL-Bold.ttf"),
        ]
    rules: list[str] = []
    for fam, weight, fname in specs:
        fpath = fonts_dir / fname
        if not fpath.is_file():
            continue
        b64 = base64.b64encode(fpath.read_bytes()).decode("ascii")
        rules.append(
            f"@font-face{{font-family:'{fam}';font-weight:{weight};font-style:normal;"
            f'src:url("data:font/ttf;base64,{b64}") format("truetype");}}'
        )
    return "\n".join(rules)


def _collect_vendor_payload(
    required_libs: Sequence[str],
    *,
    vendor_dir: Path,
    embed_fonts: bool = False,
) -> tuple[list[str], list[str], list[str]]:
    """Return ``(inline_css_list, inline_js_list, included_rel_paths)``."""
    inline_css: list[str] = []
    inline_js: list[str] = []
    rel_paths: list[str] = []

    for lib in required_libs:
        if lib == "ctl":
            p = vendor_dir / "ctl" / "web_lecture_kit.js"
            if p.is_file():
                inline_js.append(p.read_text(encoding="utf-8"))
                rel_paths.append("ctl/web_lecture_kit.js")
        elif lib == "katex":
            kdir = vendor_dir / "katex"
            kcss = _inline_katex_css_offline(kdir, embed_all_woff2=embed_fonts)
            if kcss:
                inline_css.append(kcss)
                rel_paths.append("katex/katex.min.css")
            kjs = kdir / "katex.min.js"
            if kjs.is_file():
                inline_js.append(kjs.read_text(encoding="utf-8"))
                rel_paths.append("katex/katex.min.js")
        elif lib == "d3":
            p = vendor_dir / "d3" / "d3.min.js"
            if p.is_file():
                inline_js.append(p.read_text(encoding="utf-8"))
                rel_paths.append("d3/d3.min.js")
        elif lib == "flubber":
            p = vendor_dir / "flubber" / "flubber.min.js"
            if p.is_file():
                inline_js.append(p.read_text(encoding="utf-8"))
                rel_paths.append("flubber/flubber.min.js")
        elif lib == "roughjs":
            p = vendor_dir / "roughjs" / "rough.js"
            if p.is_file():
                inline_js.append(p.read_text(encoding="utf-8"))
                rel_paths.append("roughjs/rough.js")
        elif lib == "xterm":
            xcss = vendor_dir / "xterm" / "xterm.css"
            xjs = vendor_dir / "xterm" / "xterm.js"
            if xcss.is_file():
                inline_css.append(xcss.read_text(encoding="utf-8"))
                rel_paths.append("xterm/xterm.css")
            if xjs.is_file():
                inline_js.append(xjs.read_text(encoding="utf-8"))
                rel_paths.append("xterm/xterm.js")
        elif lib == "three":
            p = vendor_dir / "three" / "three.module.js"
            if p.is_file():
                inline_js.append(p.read_text(encoding="utf-8"))
                rel_paths.append("three/three.module.js")

    return inline_css, inline_js, rel_paths


# ---------------------------------------------------------------------------
# Workspace Data Hydration (Storyboard + Verified Experiments + Chapters + Plates)
# ---------------------------------------------------------------------------


def _load_and_verify_workspace_experiments(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
) -> list[schemas.ExperimentArtifact]:
    """Load and SHA-256-verify all referenced & discovered ``ExperimentArtifact`` JSONs."""
    seen_paths: set[Path] = set()
    ordered_paths: list[Path] = []

    for sc in storyboard.scenes:
        refs = [sc.experiment_ref] + [b.visual_track.experiment_ref for b in sc.beats]
        for ref in refs:
            if not ref:
                continue
            cand = run_experiments.resolve_experiment_artifact_path(workspace, ref).resolve()
            if cand.is_file() and cand not in seen_paths:
                seen_paths.add(cand)
                ordered_paths.append(cand)

    exp_dir = workspace / "02_pedagogy" / "experiments"
    if exp_dir.is_dir():
        for p in sorted(exp_dir.glob("*.json")):
            rp = p.resolve()
            if rp not in seen_paths:
                seen_paths.add(rp)
                ordered_paths.append(rp)

    artifacts: list[schemas.ExperimentArtifact] = []
    for path in ordered_paths:
        # Strictly verify artifact_sha256 (raises ExperimentIntegrityError on tampering!)
        art = run_experiments.load_and_verify_experiment(path)
        artifacts.append(art)
    return artifacts


def _load_chapters(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
) -> list[dict[str, Any]]:
    """Hydrate chapter timestamps from ``05_output/assembly_report.json`` (or storyboard fallback)."""
    report_path = workspace / "05_output" / "assembly_report.json"
    chapters: list[dict[str, Any]] = []
    if report_path.is_file():
        try:
            rep = json.loads(report_path.read_text(encoding="utf-8"))
            raw_chapters = rep.get("chapters") or []
            for ch in raw_chapters:
                start_ms = int(ch.get("start_ms") or 0)
                start_s = max(0, round(start_ms / 1000.0))
                chapters.append(
                    {
                        "title": str(ch.get("title") or "Section").strip(),
                        "start_ms": start_ms,
                        "start_s": start_s,
                        "timestamp_str": _format_mmss(start_s),
                    }
                )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            logger.warning("Could not parse assembly_report.json chapters: %s", exc)

    if not chapters:
        cursor_s = 0.0
        for sc in storyboard.scenes:
            label = (sc.chapter_marker_label or sc.title).strip()
            s_int = max(0, round(cursor_s))
            if not chapters or chapters[-1]["title"] != label:
                chapters.append(
                    {
                        "title": label,
                        "start_ms": s_int * 1000,
                        "start_s": s_int,
                        "timestamp_str": _format_mmss(s_int),
                    }
                )
            cursor_s += float(sc.estimated_duration_sec)
    return chapters


def _extract_pause_and_ponder_items(
    storyboard: schemas.DirectorStoryboard,
    chapters: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor_s = 0.0
    for idx, sc in enumerate(storyboard.scenes):
        ch_start = int(chapters[idx]["start_s"]) if idx < len(chapters) else round(cursor_s)
        beat_offset = 0.0
        for bt in sc.beats:
            if bt.audio_track.pause_and_ponder:
                ts = max(0, round(ch_start + beat_offset))
                items.append(
                    {
                        "scene_id": sc.scene_id,
                        "scene_title": sc.title,
                        "beat_id": bt.beat_id,
                        "prompt": bt.audio_track.caption_text or bt.audio_track.spoken_text,
                        "start_s": ts,
                        "timestamp_str": _format_mmss(ts),
                    }
                )
            beat_offset += float(bt.audio_track.estimated_speech_sec) + float(
                bt.audio_track.visual_hold_s
            )
        cursor_s += float(sc.estimated_duration_sec)
    return items[:4]


def _encode_plate_data_uri(
    image_path: Path,
    *,
    max_width_px: int = MAX_SCRUBBER_IMAGE_WIDTH_PX,
) -> str:
    """Downscale optional NB3 plate to ``<= 960px`` via PIL ``BICUBIC`` and return data URI."""
    with Image.open(image_path) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        if w > max_width_px:
            new_h = max(1, round(h * (max_width_px / float(w))))
            rgb = rgb.resize((max_width_px, new_h), Image.Resampling.BICUBIC)
        buf = io.BytesIO()
        try:
            rgb.save(buf, format="WEBP", quality=82, method=4)
            mime = "image/webp"
        except Exception:  # noqa: BLE001
            buf = io.BytesIO()
            rgb.save(buf, format="PNG", optimize=True)
            mime = "image/png"
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:{mime};base64,{b64}"


def _find_before_after_plate_pair(workspace: Path) -> dict[str, Any] | None:
    """Discover optional State A -> State B NB3 plates from ``book_memory.json`` or scene layers."""
    for bm_path in (workspace.parent / "book_memory.json", workspace / "book_memory.json"):
        if not bm_path.is_file():
            continue
        try:
            bm = schemas.load_book_memory(bm_path)
            if bm.world_bible and bm.world_bible.recurring_case_props:
                for prop in bm.world_bible.recurring_case_props.values():
                    states = list(prop.state_plates.items())
                    if len(states) >= 2:
                        lbl_a, rel_a = states[0]
                        lbl_b, rel_b = states[1]
                        pa = (bm_path.parent / rel_a).resolve()
                        pb = (bm_path.parent / rel_b).resolve()
                        if pa.is_file() and pb.is_file():
                            return {
                                "title": f"{prop.domain_role} — Visual State Evolution",
                                "label_a": lbl_a.replace("_", " ").title(),
                                "label_b": lbl_b.replace("_", " ").title(),
                                "image_a_data_uri": _encode_plate_data_uri(pa),
                                "image_b_data_uri": _encode_plate_data_uri(pb),
                            }
        except Exception as exc:  # noqa: BLE001
            logger.debug("Skipping unreadable book_memory %s for plate scrubber: %s", bm_path, exc)
            continue

    # Fallback: look for layer_0 / layer_1 pair inside 04_scenes/*/assets/
    scenes_root = workspace / "04_scenes"
    if scenes_root.is_dir():
        for sc_dir in sorted(scenes_root.iterdir()):
            assets_dir = sc_dir / "assets"
            if not assets_dir.is_dir():
                continue
            l0 = next(iter(sorted(assets_dir.glob("*layer_0*.png"))), None)
            l1 = next(iter(sorted(assets_dir.glob("*layer_1*.png"))), None)
            if l0 is not None and l1 is not None:
                return {
                    "title": "Before & After Visual Layer Comparison",
                    "label_a": "Before",
                    "label_b": "After",
                    "image_a_data_uri": _encode_plate_data_uri(l0),
                    "image_b_data_uri": _encode_plate_data_uri(l1),
                }
    return None


# ---------------------------------------------------------------------------
# Dual-Viewport Playwright QA Gate (Desktop 1280x900 + Mobile 390x844)
# ---------------------------------------------------------------------------


def _parse_numeric_readout(raw_text: str, raw_attr: str | None) -> float:
    if raw_attr is not None:
        try:
            return float(raw_attr)
        except ValueError:
            pass
    cleaned = raw_text.strip()
    is_pct = "%" in cleaned
    m = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    if not m:
        raise ValueError(f"Could not parse numeric readout from {raw_text!r}")
    val = float(m.group(0))
    return val / 100.0 if is_pct else val


def run_explorable_qa(
    explorable_html_path: Path,
    *,
    preview_png_path: Path | None = None,
    renderer: render_assets.PlaywrightCardRenderer | None = None,
) -> dict[str, Any]:
    """Audit ``explorable.html`` across Desktop (1280×900) and Mobile (390×844) viewports.

    Enforces:
      - Zero external network requests (`page.route` allows ONLY `file://` & `data:`)
      - Zero console errors & zero uncaught page errors
      - Zero horizontal overflow (`scrollWidth <= clientWidth`)
      - Zero pairwise overlaps among visible `[data-no-overlap]` elements
      - `EXPLORABLE_PRESET_MATH`: clicks `85%/80% Email Case` (`P_e=71.0%, κ=0.48`)
        and `98/2 Skew Trap` (`P_e=87.3%, κ=0.25`) and verifies exact math within `0.005`!
    """
    target = explorable_html_path.expanduser().resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Explorable HTML not found for QA: {target}")

    temp_renderer: render_assets.PlaywrightCardRenderer | None = None
    active_renderer = renderer
    if active_renderer is None:
        temp_renderer = render_assets.PlaywrightCardRenderer()
        active_renderer = temp_renderer

    viewport_reports: dict[str, dict[str, Any]] = {}
    all_passed = True

    try:
        browser = active_renderer._ensure_browser()
        for label, (vw, vh) in (("desktop", DESKTOP_VIEWPORT), ("mobile", MOBILE_VIEWPORT)):
            ctx = browser.new_context(viewport={"width": vw, "height": vh}, device_scale_factor=1)
            page = ctx.new_page()
            external_requests: list[str] = []
            console_errors: list[str] = []
            page_errors: list[str] = []

            def _route_guard(route: Any, _ext: list[str] = external_requests) -> None:
                url = route.request.url
                if url.startswith(("file://", "data:")):
                    route.continue_()
                else:
                    _ext.append(url)
                    route.abort()

            page.route("**/*", _route_guard)
            page.on(
                "console",
                lambda msg, _ce=console_errors: (
                    _ce.append(msg.text) if msg.type == "error" else None
                ),
            )
            page.on("pageerror", lambda err, _pe=page_errors: _pe.append(str(err)))

            try:
                page.goto(target.as_uri(), wait_until="load")
                page.evaluate("() => document.fonts.ready")
                page.evaluate(
                    "async () => { if (window.__ctlReady) await Promise.resolve(window.__ctlReady); }"
                )

                # Capture Desktop preview PNG
                if label == "desktop" and preview_png_path is not None:
                    preview_png_path.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(preview_png_path), type="png", full_page=False)

                # Check horizontal overflow & [data-no-overlap] pairwise intersections
                dom_audit = page.evaluate(
                    """() => {
                        const docEl = document.documentElement;
                        const overflowX = Math.max(0, Math.ceil(docEl.scrollWidth - docEl.clientWidth));
                        const nodes = Array.from(document.querySelectorAll('[data-no-overlap]'));
                        const rects = [];
                        for (const el of nodes) {
                            const cs = window.getComputedStyle(el);
                            if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) {
                                continue;
                            }
                            const r = el.getBoundingClientRect();
                            if (r.width <= 0 || r.height <= 0) continue;
                            rects.push({
                                el: el,
                                tag: el.id || el.getAttribute('data-preset-id') || el.tagName.toLowerCase(),
                                left: r.left,
                                right: r.right,
                                top: r.top,
                                bottom: r.bottom,
                            });
                        }
                        const overlaps = [];
                        for (let i = 0; i < rects.length; i++) {
                            for (let j = i + 1; j < rects.length; j++) {
                                const a = rects[i];
                                const b = rects[j];
                                if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
                                const ix = Math.min(a.right, b.right) - Math.max(a.left, b.left);
                                const iy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
                                if (ix > 1.0 && iy > 1.0) {
                                    overlaps.push({
                                        a: a.tag,
                                        b: b.tag,
                                        overlap_w: Number(ix.toFixed(1)),
                                        overlap_h: Number(iy.toFixed(1)),
                                    });
                                }
                            }
                        }
                        return {
                            mode: window.__ctlMode || null,
                            widgetId: window.__ctlWidget ? window.__ctlWidget.id : null,
                            scrollWidth: docEl.scrollWidth,
                            clientWidth: docEl.clientWidth,
                            overflowX: overflowX,
                            noOverlapChecked: rects.length,
                            overlaps: overlaps,
                        };
                    }"""
                )

                # EXPLORABLE_PRESET_MATH: programmatically click presets and assert exact DOM values
                preset_checks: dict[str, dict[str, Any]] = {}
                preset_passed = True
                for preset_id, expected in EXPECTED_PRESET_MATH.items():
                    btn_loc = page.locator(f'[data-preset-id="{preset_id}"]')
                    btn_loc.click()
                    readout = page.evaluate(
                        """() => {
                            const peEl = document.getElementById('kappa-readout-pe');
                            const kapEl = document.getElementById('kappa-readout-kappa');
                            return {
                                peText: peEl ? peEl.textContent : '',
                                peRaw: peEl ? peEl.getAttribute('data-raw-value') : null,
                                kappaText: kapEl ? kapEl.textContent : '',
                                kappaRaw: kapEl ? kapEl.getAttribute('data-raw-value') : null,
                            };
                        }"""
                    )
                    pe_val = _parse_numeric_readout(readout["peText"], readout["peRaw"])
                    kap_val = _parse_numeric_readout(readout["kappaText"], readout["kappaRaw"])
                    tol = expected["tol"]
                    ok_pe = abs(pe_val - expected["pe"]) <= tol
                    ok_kap = abs(kap_val - expected["kappa"]) <= tol
                    if not (ok_pe and ok_kap):
                        preset_passed = False
                    preset_checks[preset_id] = {
                        "passed": bool(ok_pe and ok_kap),
                        "pe_text": readout["peText"],
                        "pe_val": round(pe_val, 6),
                        "expected_pe": expected["pe"],
                        "kappa_text": readout["kappaText"],
                        "kappa_val": round(kap_val, 6),
                        "expected_kappa": expected["kappa"],
                    }

                vp_ok = (
                    len(external_requests) == 0
                    and len(console_errors) == 0
                    and len(page_errors) == 0
                    and int(dom_audit["overflowX"]) <= 0
                    and len(dom_audit["overlaps"]) == 0
                    and preset_passed
                    and dom_audit["mode"] == "interactive"
                )
                if not vp_ok:
                    all_passed = False

                viewport_reports[label] = {
                    "viewport": {"width": vw, "height": vh},
                    "passed": vp_ok,
                    "ctl_mode": dom_audit["mode"],
                    "widget_id": dom_audit["widgetId"],
                    "external_requests": external_requests,
                    "console_errors": console_errors,
                    "page_errors": page_errors,
                    "overflow_x_px": int(dom_audit["overflowX"]),
                    "no_overlap_checked": int(dom_audit["noOverlapChecked"]),
                    "overlaps": dom_audit["overlaps"],
                    "preset_math": {
                        "gate": "EXPLORABLE_PRESET_MATH",
                        "passed": preset_passed,
                        "presets": preset_checks,
                    },
                }
            finally:
                page.close()
                ctx.close()
    finally:
        if temp_renderer is not None:
            temp_renderer.close()

    return {
        "passed": all_passed,
        "html_path": str(target),
        "preview_png": str(preview_png_path) if preview_png_path else None,
        "viewports": viewport_reports,
    }


# ---------------------------------------------------------------------------
# Post-Upload Deep-Link Patcher (`--patch-youtube-id <11_CHAR_ID>`)
# ---------------------------------------------------------------------------


def update_publish_pack_explorable_marker(
    workspace: Path,
    *,
    youtube_id: str,
    explorable_rel_path: str = "05_output/explorable.html",
    explorable_url: str | None = None,
) -> bool:
    """Populate ``<!-- CTL_SPEC3_EXPLORABLE_LINK -->`` inside ``05_output/youtube_publish_pack.md``."""
    pack_path = workspace / "05_output" / "youtube_publish_pack.md"
    if not pack_path.is_file():
        return False

    raw = pack_path.read_text(encoding="utf-8")
    link_target = (
        explorable_url.strip()
        if explorable_url
        else f"`{explorable_rel_path}` (host on GitHub Pages / Cloudflare Pages / Netlify Drop)"
    )
    snippet = "\n".join(
        [
            EXPLORABLE_BLOCK_START,
            f"Interactive Visual Explorable (Zero-Dep Lab): {link_target}",
            f"Lecture Deep-Link Base: https://youtu.be/{youtube_id}?t=0",
            "YouTube Podcasts Tip ($0): Mark this book's YouTube playlist as a Podcast in Studio for YouTube Music audio/video switching.",
            EXPLORABLE_BLOCK_END,
        ]
    )

    if EXPLORABLE_BLOCK_START in raw and EXPLORABLE_BLOCK_END in raw:
        pattern = re.compile(
            re.escape(EXPLORABLE_BLOCK_START) + r".*?" + re.escape(EXPLORABLE_BLOCK_END),
            re.DOTALL,
        )
        updated = pattern.sub(snippet, raw, count=1)
    elif EXPLORABLE_MARKER in raw:
        updated = raw.replace(EXPLORABLE_MARKER, snippet, 1)
    else:
        return False

    pack_path.write_text(updated, encoding="utf-8", newline="\n")
    return True


def patch_youtube_id(
    workspace: str | Path,
    youtube_id: str,
    *,
    explorable_path: str | Path | None = None,
    explorable_url: str | None = None,
) -> dict[str, Any]:
    """Rewrite ``YOUR_VIDEO_ID`` deep-links in ``explorable.html`` & ``youtube_publish_pack.md``."""
    vid = youtube_id.strip()
    if not YOUTUBE_ID_RE.fullmatch(vid):
        raise ExplorableExportError(
            f"Invalid YouTube video ID {vid!r}; expected exactly 11 URL-safe characters [A-Za-z0-9_-]."
        )

    ws = Path(workspace).expanduser().resolve()
    target = (
        Path(explorable_path).expanduser().resolve()
        if explorable_path is not None
        else ws / "05_output" / "explorable.html"
    )
    if not target.is_file():
        raise ExplorableExportError(f"Cannot patch missing explorable.html at {target}")

    html = target.read_text(encoding="utf-8")
    link_count = 0

    def _replace_url(match: re.Match[str]) -> str:
        nonlocal link_count
        link_count += 1
        return f"https://youtu.be/{vid}?t={match.group(2)}"

    patched = YOUTUBE_URL_RE.sub(_replace_url, html)
    patched = patched.replace(DEFAULT_YOUTUBE_ID, vid)
    patched = re.sub(
        r'("youtube_id"\s*:\s*")[^"]+(")',
        rf"\g<1>{vid}\g<2>",
        patched,
    )
    target.write_text(patched, encoding="utf-8", newline="\n")

    rel_exp = target.relative_to(ws).as_posix() if target.is_relative_to(ws) else str(target)
    pack_updated = update_publish_pack_explorable_marker(
        ws,
        youtube_id=vid,
        explorable_rel_path=rel_exp,
        explorable_url=explorable_url,
    )
    return {
        "patched": True,
        "youtube_id": vid,
        "explorable_path": str(target),
        "links_updated": link_count,
        "publish_pack_updated": pack_updated,
    }


# ---------------------------------------------------------------------------
# Main Compiler (`export_explorable`)
# ---------------------------------------------------------------------------


def _coerce_explorable_theme(
    workspace: Path,
    theme: Any | None = None,
) -> dict[str, Any]:
    """Resolve active V6 ``ThemeManifest`` dict for explorable export."""
    if theme is not None:
        if isinstance(theme, str):
            return ctl_tokens.load_theme_dict(theme)
        if hasattr(theme, "model_dump"):
            return dict(theme.model_dump(mode="json"))
        if isinstance(theme, Mapping) and "surfaces" in theme and "sub_engines" in theme:
            return dict(theme)
    return ctl_tokens.resolve_theme_dict(workspace)


def export_explorable(
    workspace: str | Path,
    *,
    youtube_id: str = DEFAULT_YOUTUBE_ID,
    embed_fonts: bool = False,
    static_dir: str | Path | None = None,
    out_path: str | Path | None = None,
    skip_qa: bool = False,
    explorable_url: str | None = None,
    renderer: render_assets.PlaywrightCardRenderer | None = None,
    theme: Any | None = None,
) -> dict[str, Any]:
    """Compile a zero-dependency dual-mode interactive ``explorable.html`` and run Playwright QA."""
    ws = Path(workspace).expanduser().resolve()
    sb_path = ws / "02_pedagogy" / "director_storyboard.json"
    if not sb_path.is_file():
        raise ExplorableExportError(f"director_storyboard.json not found at {sb_path}")
    storyboard = schemas.DirectorStoryboard.model_validate_json(sb_path.read_text(encoding="utf-8"))

    resolved_theme = _coerce_explorable_theme(ws, theme=theme)
    resolved_theme_id = str(resolved_theme["theme_id"])
    resolved_polarity = str(resolved_theme["polarity"])
    plate_blend_mode = "multiply" if resolved_polarity == "light_paper" else "normal"

    # Load and SHA-256 verify all frozen ExperimentArtifact JSONs
    experiments = _load_and_verify_workspace_experiments(ws, storyboard)
    chapters = _load_chapters(ws, storyboard)
    ponder_items = _extract_pause_and_ponder_items(storyboard, chapters)
    plate_scrubber = _find_before_after_plate_pair(ws)

    # Determine mounted widgets & minimal vendor subset
    mounted_widgets: list[str] = ["kappa_chance_explorer"]
    if any(bool(exp.traces) for exp in experiments):
        mounted_widgets.append("eval_harness_replay")
    if any(bool(exp.series) for exp in experiments):
        mounted_widgets.append("sim_playground_canvas")
    for sc in storyboard.scenes:
        if sc.explorable_widget and sc.explorable_widget not in mounted_widgets:
            mounted_widgets.append(sc.explorable_widget)

    required_libs = select_required_vendor_libs(mounted_widgets)
    vendor_dir = ctl_tokens.resolve_vendor_dir()
    tokens_dict = ctl_tokens.compile_tokens_dict(resolved_theme)
    tokens_css = ctl_tokens.render_css_variables(tokens_dict)
    theme_presets = _build_theme_switcher_presets()

    disclosure_notes: list[str] = []
    for exp in experiments:
        if exp.epistemic_disclosure_required or exp.disclosure_note:
            note = exp.disclosure_note or run_experiments.DEFAULT_SIMULATED_RATER_DISCLOSURE
            if note not in disclosure_notes:
                disclosure_notes.append(note)

    # Choose best chapter timestamp for the Cohen's kappa widget deep-link
    kappa_chapter_s = 0
    kappa_chapter_ts = "00:00"
    for ch in chapters:
        if any(
            tok in ch["title"].lower() for tok in ("kappa", "chance", "skew", "agreement", "metric")
        ):
            kappa_chapter_s = int(ch["start_s"])
            kappa_chapter_ts = str(ch["timestamp_str"])
            break
    if kappa_chapter_s == 0 and chapters:
        kappa_chapter_s = int(chapters[0]["start_s"])
        kappa_chapter_ts = str(chapters[0]["timestamp_str"])

    explorable_payload = {
        "schema_version": "1.0",
        "book_id": storyboard.book_id,
        "chapter_id": storyboard.chapter_id,
        "title": storyboard.title,
        "running_example": storyboard.running_example,
        "youtube_id": youtube_id,
        "theme_id": resolved_theme_id,
        "polarity": resolved_polarity,
        "available_themes": list(ctl_tokens.VALID_THEME_IDS),
        "mounted_widgets": mounted_widgets,
        "chapters": chapters,
        "symbol_palette": {
            k: v.model_dump(mode="json") for k, v in storyboard.symbol_palette.items()
        },
        "experiments": [exp.model_dump(mode="json") for exp in experiments],
        "disclosure_notes": disclosure_notes,
    }

    tpl_dir = resolve_explorable_templates_dir()
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(tpl_dir)),
        autoescape=jinja2.select_autoescape(["html", "xml"]),
    )
    tpl = env.get_template("_base_explorable.html")

    inline_css, inline_js, included_vendor_files = _collect_vendor_payload(
        required_libs,
        vendor_dir=vendor_dir,
        embed_fonts=embed_fonts,
    )
    embedded_fonts_css = (
        _build_embedded_fonts_css(render_assets.resolve_fonts_dir(), theme=resolved_theme)
        if embed_fonts
        else ""
    )

    static_mode = static_dir is not None
    static_css_files: list[str] = []
    static_js_files: list[str] = []

    if static_mode:
        sdir = Path(static_dir).expanduser().resolve()
        assets_out = sdir / "assets"
        assets_out.mkdir(parents=True, exist_ok=True)
        (assets_out / "tokens.css").write_text(tokens_css, encoding="utf-8", newline="\n")
        for idx, css_txt in enumerate(inline_css):
            rel_name = f"vendor_{idx}.css"
            (assets_out / rel_name).write_text(css_txt, encoding="utf-8", newline="\n")
            static_css_files.append(rel_name)
        for idx, js_txt in enumerate(inline_js):
            rel_name = f"vendor_{idx}.js"
            (assets_out / rel_name).write_text(js_txt, encoding="utf-8", newline="\n")
            static_js_files.append(rel_name)
        target_html = sdir / "index.html"
    else:
        target_html = (
            Path(out_path).expanduser().resolve()
            if out_path is not None
            else ws / "05_output" / "explorable.html"
        )
        target_html.parent.mkdir(parents=True, exist_ok=True)

    rendered_html = tpl.render(
        title=storyboard.title,
        running_example=storyboard.running_example,
        youtube_id=youtube_id,
        theme=resolved_theme,
        theme_id=resolved_theme_id,
        polarity=resolved_polarity,
        plate_blend_mode=plate_blend_mode,
        chapters=chapters,
        kappa_chapter_s=kappa_chapter_s,
        kappa_chapter_ts=kappa_chapter_ts,
        disclosure_notes=disclosure_notes,
        pause_and_ponder_items=ponder_items,
        plate_scrubber=plate_scrubber,
        explorable_data_json=_escape_json_for_script(explorable_payload),
        tokens_json=_escape_json_for_script(tokens_dict),
        all_themes_json=_escape_json_for_script(theme_presets),
        tokens_css=tokens_css,
        inline_vendor_css=inline_css,
        inline_vendor_js=inline_js,
        embedded_fonts_css=embedded_fonts_css,
        static_mode=static_mode,
        static_css_files=static_css_files,
        static_js_files=static_js_files,
    )
    target_html.write_text(rendered_html, encoding="utf-8", newline="\n")
    size_bytes = target_html.stat().st_size

    if not static_mode and not embed_fonts and size_bytes > MAX_SINGLE_FILE_BYTES:
        raise ExplorableExportError(
            f"Single-file explorable.html size {size_bytes} B exceeds default 2.5 MB cap "
            f"({MAX_SINGLE_FILE_BYTES} B); pass --static-dir for multi-file bundle mode."
        )

    qa_report: dict[str, Any] | None = None
    preview_png = ws / "05_output" / "explorable_preview.png"
    if not skip_qa:
        qa_report = run_explorable_qa(
            target_html,
            preview_png_path=preview_png,
            renderer=renderer,
        )
        if not qa_report["passed"]:
            raise ExplorableQAGateError(
                f"Dual-viewport Playwright QA gate failed for {target_html}: "
                f"{json.dumps(qa_report, indent=2)}"
            )

    rel_out = (
        target_html.relative_to(ws).as_posix()
        if target_html.is_relative_to(ws)
        else str(target_html)
    )
    pack_updated = False
    if youtube_id != DEFAULT_YOUTUBE_ID or explorable_url:
        pack_updated = update_publish_pack_explorable_marker(
            ws,
            youtube_id=youtube_id,
            explorable_rel_path=rel_out,
            explorable_url=explorable_url,
        )

    return {
        "workspace": str(ws),
        "out_path": str(target_html),
        "theme_id": resolved_theme_id,
        "polarity": resolved_polarity,
        "available_themes": list(ctl_tokens.VALID_THEME_IDS),
        "static_mode": static_mode,
        "size_bytes": size_bytes,
        "within_2_5mb_cap": size_bytes <= MAX_SINGLE_FILE_BYTES,
        "youtube_id": youtube_id,
        "mounted_widgets": mounted_widgets,
        "vendor_libs_included": required_libs,
        "vendor_files_included": included_vendor_files,
        "experiments_verified": [exp.exp_id for exp in experiments],
        "chapters_count": len(chapters),
        "preview_png": str(preview_png) if (not skip_qa and preview_png.is_file()) else None,
        "publish_pack_updated": pack_updated,
        "qa_report": qa_report,
    }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Compile zero-dependency single-file HTML Explorable with dual-viewport QA."
    )
    p.add_argument("--workspace", required=True, help="Path to chapter workspace directory")
    p.add_argument(
        "--youtube-id",
        default=DEFAULT_YOUTUBE_ID,
        help=f"11-character YouTube video ID for chapter deep-links (default: {DEFAULT_YOUTUBE_ID})",
    )
    p.add_argument(
        "--patch-youtube-id",
        default=None,
        help="Fast post-upload mode: patch existing explorable.html & youtube_publish_pack.md with an 11-char ID",
    )
    p.add_argument(
        "--explorable-url",
        default=None,
        help="Optional public URL of hosted explorable.html to insert into youtube_publish_pack.md",
    )
    p.add_argument(
        "--theme",
        choices=ctl_tokens.VALID_THEME_IDS,
        default=None,
        help="Override default initial V6 theme (client-side switcher still toggles all 3 themes).",
    )
    p.add_argument(
        "--embed-fonts",
        action="store_true",
        help="Embed active theme static TTF font faces inline (default uses lean system fallbacks)",
    )
    p.add_argument(
        "--static-dir",
        default=None,
        help="Optional multi-file static directory fallback (<DIR>/index.html + assets/)",
    )
    p.add_argument(
        "--out",
        default=None,
        help="Output HTML path (default: <CHAPTER_DIR>/05_output/explorable.html)",
    )
    p.add_argument("--skip-qa", action="store_true", help="Skip dual-viewport Playwright QA gate")
    p.add_argument("--json", action="store_true", dest="json_output", help="Emit JSON summary")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    try:
        if args.patch_youtube_id:
            result = patch_youtube_id(
                args.workspace,
                args.patch_youtube_id,
                explorable_path=args.out,
                explorable_url=args.explorable_url,
            )
        else:
            result = export_explorable(
                args.workspace,
                youtube_id=args.youtube_id,
                embed_fonts=bool(args.embed_fonts),
                static_dir=args.static_dir,
                out_path=args.out,
                skip_qa=bool(args.skip_qa),
                explorable_url=args.explorable_url,
                theme=args.theme,
            )
    except Exception as exc:  # noqa: BLE001
        if args.json_output:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        print(json.dumps({"ok": True, **result}, indent=2))
    else:
        if result.get("patched"):
            print(
                f"Patched YouTube ID {result['youtube_id']} across {result['links_updated']} link(s) "
                f"in {result['explorable_path']} (publish_pack_updated={result['publish_pack_updated']})"
            )
        else:
            kb = result["size_bytes"] / 1024.0
            print(
                f"Exported zero-dep explorable -> {result['out_path']} ({kb:.1f} KB, "
                f"widgets={result['mounted_widgets']}, qa_passed={bool((result.get('qa_report') or {}).get('passed', True))})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
