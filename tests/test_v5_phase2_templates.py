"""Offline tests for Phase 2 Wave 1-B: 4 New Tier-A WebScene Templates (Milestones 2A, 2B, 2C)."""

from __future__ import annotations

import io
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ctl_tokens
import lint_web_scene
import render_assets as ra

PHASE2_TEMPLATES: tuple[str, ...] = (
    "eval_harness_replay",
    "sim_playground_canvas",
    "world_map_flyin",
    "normal_relight_stage",
)


def _open_web_scene_page(
    browser: Any,
    *,
    html: str,
    width_px: int = 1920,
    height_px: int = 1080,
    data: dict[str, Any] | None = None,
    anchors: dict[str, Any] | None = None,
    mode: str = "render",
    workspace_dir: Path | None = None,
) -> tuple[Any, Any, list[str]]:
    tokens_dict = ctl_tokens.load_ctl_tokens()
    ctx = browser.new_context(
        viewport={"width": width_px, "height": height_px},
        device_scale_factor=1,
    )
    page = ctx.new_page()
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    resolved_anchors = anchors or {
        "scene_id": "scene_p2_test",
        "fps": 30,
        "total_scene_duration_s": float((data or {}).get("duration_s", 4.0)),
        "cues": {"c_start": 0.2, "c_mid": 1.6, "c_end": 3.2},
        "beats": [],
    }
    page.add_init_script(
        ra._build_seam_b_init_script(
            mode=mode,
            tokens=tokens_dict,
            data=data or {},
            anchors=resolved_anchors,
        )
    )
    ra.PlaywrightCardRenderer._install_ctl_virtual_route(
        page,
        html=html,
        tokens_dict=tokens_dict,
        workspace_dir=workspace_dir,
    )
    page.goto("https://ctl.local/index.html", wait_until="load")
    page.evaluate("() => document.fonts.ready")
    page.evaluate(
        "async () => { if (window.__ctlReady) await Promise.resolve(window.__ctlReady); }"
    )
    return ctx, page, page_errors


def _make_synthetic_map_png(out_path: Path, width: int = 960, height: int = 540) -> None:
    """Write a deterministic warm_chalkboard world-map PNG for workspace route tests."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    arr[..., 0] = 25
    arr[..., 1] = 35
    arr[..., 2] = 31
    arr[::45, :, :] = (45, 62, 55)
    arr[:, ::45, :] = (45, 62, 55)
    arr[180:300, 380:540, :] = (37, 52, 46)
    arr[180:186, 380:540, :] = (147, 210, 236)
    Image.fromarray(arr, mode="RGB").save(out_path, format="PNG")


def _make_synthetic_plate_and_normals(
    base_path: Path, normal_path: Path, width: int = 320, height: int = 180
) -> None:
    """Write deterministic warm_chalkboard base plate + encoded camera-space normal map PNGs."""
    base_path.parent.mkdir(parents=True, exist_ok=True)
    normal_path.parent.mkdir(parents=True, exist_ok=True)

    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    cx, cy = width * 0.5, height * 0.5
    rad = height * 0.34
    sx = (xx - cx) / rad
    sy = -(yy - cy) / rad
    r2 = sx * sx + sy * sy
    inside = r2 <= 1.0

    base = np.zeros((height, width, 3), dtype=np.uint8)
    base[..., 0] = 25
    base[..., 1] = 35
    base[..., 2] = 31
    base[inside, 0] = 74
    base[inside, 1] = 104
    base[inside, 2] = 92

    nx = np.zeros((height, width), dtype=np.float32)
    ny = np.zeros((height, width), dtype=np.float32)
    nz = np.ones((height, width), dtype=np.float32)
    nx[inside] = sx[inside]
    ny[inside] = sy[inside]
    nz[inside] = np.sqrt(np.maximum(0.0, 1.0 - r2[inside]))

    # Canonical camera-space encoding: R=(1-nx)/2, G=(1+ny)/2, B=(1+nz)/2
    norm = np.zeros((height, width, 3), dtype=np.uint8)
    norm[..., 0] = np.clip(np.round((1.0 - nx) * 0.5 * 255.0), 0, 255).astype(np.uint8)
    norm[..., 1] = np.clip(np.round((1.0 + ny) * 0.5 * 255.0), 0, 255).astype(np.uint8)
    norm[..., 2] = np.clip(np.round((1.0 + nz) * 0.5 * 255.0), 0, 255).astype(np.uint8)

    Image.fromarray(base, mode="RGB").save(base_path, format="PNG")
    Image.fromarray(norm, mode="RGB").save(normal_path, format="PNG")


# ---------------------------------------------------------------------------
# 1. Static Hygiene & WCTL001-WCTL008 Lint (0 Errors, 0 Warnings)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("template_name", PHASE2_TEMPLATES)
def test_phase2_templates_pass_wctl001_to_wctl008_zero_errors_zero_warnings(
    template_name: str,
) -> None:
    web_dir = ra.resolve_web_scenes_dir()
    tpl_path = web_dir / f"{template_name}.html"
    assert tpl_path.is_file(), f"Missing Phase 2 template: {tpl_path}"
    raw_src = tpl_path.read_text(encoding="utf-8")

    # Raw template hygiene matching Phase 1 Tier-A contract
    assert "_base_web_scene.html" in raw_src
    assert "__ctlSetTime" in raw_src
    for banned_nd in (
        "Math.random(",
        "Date.now(",
        "new Date(",
        "performance.now(",
        "getRandomValues(",
        "randomUUID(",
    ):
        assert banned_nd not in raw_src, f"{template_name} contains banned {banned_nd}"

    for banned_anim in (
        "requestAnimationFrame",
        "setInterval",
        "setTimeout",
        "@keyframes",
        "animation:",
        "transition:",
        "d3.transition(",
    ):
        assert banned_anim not in raw_src, f"{template_name} contains banned {banned_anim}"

    assert "UnrealBloomPass" not in raw_src
    assert not re.search(r"alpha\s*:\s*true", raw_src)

    # Every URL in raw source must be https://ctl.local/ or W3C SVG namespace
    ext_url_re = re.compile(r"""https?://[^\s'"`<>)]+""", re.IGNORECASE)
    for url in ext_url_re.findall(raw_src):
        assert url.startswith("https://ctl.local/") or url == "http://www.w3.org/2000/svg", (
            f"{template_name} has disallowed URL {url}"
        )

    # Every #RRGGBB hex literal must be on canonical ctl_tokens.json palette
    allowed_hexes = ctl_tokens.all_token_hex_colors()
    for hx in re.findall(r"#[0-9A-Fa-f]{6}\b", raw_src):
        assert hx.upper() in allowed_hexes, f"{template_name} uses off-palette hex {hx}"

    # Compiled 1080p HTML passes lint_web_scene.lint_web_source() with 0 errors and 0 warnings
    compiled_html = ra.compile_web_scene_template(
        template_name,
        {"title": f"Phase 2 {template_name}", "duration_s": 4.0},
        width_px=1920,
        height_px=1080,
    )
    report = lint_web_scene.lint_web_source(compiled_html, path=f"{template_name}.html")
    assert report.passed is True, report.to_dict()
    assert report.error_count == 0, report.to_dict()
    assert report.warning_count == 0, report.to_dict()


# ---------------------------------------------------------------------------
# 2. Milestone 2A: `eval_harness_replay.html` Live 1080p Gate C + Seam B Widget
# ---------------------------------------------------------------------------


def test_eval_harness_replay_gate_c_payload_disclosure_and_widget(tmp_path: Path) -> None:
    artifact_payload = {
        "title": "Rater Alignment Replay",
        "kicker": "COMPUTED-TRUTH EVAL HARNESS",
        "duration_s": 4.0,
        "source_type": "llm_simulated_raters",
        "epistemic_disclosure_required": True,
        "disclosure_label": "Simulated Multi-Model Eval (3 LLMs)",
        "metric_name": "COHEN'S KAPPA GAUGE",
        "metric_decimals": 3,
        "bands": [
            {"label": "Draft", "short_label": "DRAFT", "min": 0.0, "max": 0.50, "color": "#FAA99B"},
            {
                "label": "Judge Floor",
                "short_label": "FLOOR",
                "min": 0.50,
                "max": 0.65,
                "color": "#F2CF6D",
            },
            {
                "label": "Calibrated",
                "short_label": "CAL",
                "min": 0.65,
                "max": 0.80,
                "color": "#93D2EC",
            },
            {
                "label": "High Stakes",
                "short_label": "HIGH",
                "min": 0.80,
                "max": 1.00,
                "color": "#8DD4A0",
            },
        ],
        "metrics": {"cohens_kappa": 0.795, "precision": 0.875, "fpr": 0.125},
        "traces": [
            {
                "id": "T01",
                "at_s": 0.2,
                "status": "PASS",
                "excerpt": "Filtered duplex listings cleanly against cash-flow threshold.",
                "clash": "",
                "raters": ["M1: PASS", "M2: PASS", "M3: PASS"],
                "kappa": 0.520,
                "precision": 0.850,
                "fpr": 0.150,
            },
            {
                "id": "T02",
                "at_s": 1.1,
                "status": "SPLIT",
                "excerpt": "Praised backyard garden perk on a pure investor filter query.",
                "clash": "backyard garden perk",
                "raters": ["M1: PASS", "M2: FAIL", "M3: PASS"],
                "kappa": 0.432,
                "precision": 0.583,
                "fpr": 0.385,
            },
            {
                "id": "T03",
                "at_s": 2.0,
                "status": "FAIL",
                "excerpt": "Invented HOA waiver absent from property listing metadata.",
                "clash": "Invented HOA waiver",
                "raters": ["M1: FAIL", "M2: FAIL", "M3: FAIL"],
                "kappa": 0.640,
                "precision": 0.750,
                "fpr": 0.210,
            },
            {
                "id": "T04",
                "at_s": 2.9,
                "status": "PASS",
                "excerpt": "Enforced strict binary rubric exclusion across all unit fields.",
                "clash": "",
                "raters": ["M1: PASS", "M2: PASS", "M3: PASS"],
                "kappa": 0.795,
                "precision": 0.875,
                "fpr": 0.125,
            },
        ],
    }

    html = ra.compile_web_scene_template(
        "eval_harness_replay", artifact_payload, width_px=1920, height_px=1080
    )
    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()
        ctx, page, page_errors = _open_web_scene_page(
            browser, html=html, width_px=1920, height_px=1080, data=artifact_payload
        )
        try:
            gate_rep = lint_web_scene.run_dom_gate_c(
                page,
                cues={"c1": 0.2, "c2": 1.1, "c3": 2.9},
                duration_s=4.0,
                width_px=1920,
                height_px=1080,
                scene_id="scene_eval_harness",
            )
            assert page_errors == [], f"Page errors: {page_errors}"
            assert gate_rep["passed"] is True, gate_rep
            assert gate_rep["checks"]["determinism"]["p99_9_diff"] <= 2

            # Verify final frozen metric formatting, quote-clash highlight, disclosure badge, widget
            page.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 3.6)
            probe = page.evaluate(
                """() => {
                    const w = window.__ctlWidget;
                    const bar = document.getElementById('ehr-interactive-bar');
                    w.mountInteractive(bar, {});
                    return {
                        disclosure: document.getElementById('ehr-disclosure-text').textContent,
                        kappa: document.getElementById('ehr-kpi-kappa').textContent,
                        precision: document.getElementById('ehr-kpi-precision').textContent,
                        fpr: document.getElementById('ehr-kpi-fpr').textContent,
                        bandPill: document.getElementById('ehr-band-pill').textContent,
                        clashMarks: document.querySelectorAll('.ehr-clash-mark').length,
                        katexCount: document.querySelectorAll('#ehr-katex-box .katex').length,
                        widgetId: w ? w.id : null,
                        hasRenderState: Boolean(w && typeof w.renderState === 'function'),
                        hasSetTime: Boolean(w && typeof w.setTime === 'function'),
                        hasMountInteractive: Boolean(w && typeof w.mountInteractive === 'function'),
                        ctrlBtns: bar.querySelectorAll('button').length,
                        ctrlSliders: bar.querySelectorAll('input[type="range"]').length,
                    };
                }"""
            )
            assert probe["disclosure"] == "Simulated Multi-Model Eval (3 LLMs)"
            assert probe["kappa"] == "0.795"
            assert probe["precision"] == "87.5%"
            assert probe["fpr"] == "12.5%"
            assert probe["bandPill"] == "CALIBRATED"
            assert probe["clashMarks"] >= 1
            assert probe["katexCount"] >= 1
            assert probe["widgetId"] == "eval_harness_replay"
            assert probe["hasRenderState"] is True
            assert probe["hasSetTime"] is True
            assert probe["hasMountInteractive"] is True
            assert probe["ctrlBtns"] == 4
            assert probe["ctrlSliders"] == 1
        finally:
            page.close()
            ctx.close()

        # Smoke render 480p15 MP4 via render_web_scene_to_raw_mp4
        html_480 = ra.compile_web_scene_template(
            "eval_harness_replay",
            {**artifact_payload, "duration_s": 1.0},
            width_px=854,
            height_px=480,
        )
        out_mp4 = tmp_path / "eval_harness.mp4"
        out_kf = tmp_path / "eval_harness_kf.png"
        res = ra.render_web_scene_to_raw_mp4(
            html_480,
            out_mp4=out_mp4,
            duration_s=1.0,
            width_px=854,
            height_px=480,
            fps=15,
            data={**artifact_payload, "duration_s": 1.0},
            template_name="eval_harness_replay",
            out_keyframe_png=out_kf,
            keyframe_t_s=0.8,
            renderer=renderer,
            max_workers=1,
        )
        assert out_mp4.is_file() and out_mp4.stat().st_size > 1000
        assert res["frame_count"] == 15
        with Image.open(out_kf) as im:
            assert float(np.asarray(im)[..., :3].astype(np.float32).std()) > 4.0

        # Verify default disclosure badge falls back to "Simulated Multi-Model Eval" when omitted
        html_default = ra.compile_web_scene_template(
            "eval_harness_replay",
            {"title": "Default Disclosure Check", "duration_s": 2.0},
            width_px=1920,
            height_px=1080,
        )
        ctx_d, page_d, errs_d = _open_web_scene_page(
            browser,
            html=html_default,
            width_px=1920,
            height_px=1080,
            data={"title": "Default Disclosure Check", "duration_s": 2.0},
        )
        try:
            assert errs_d == [], errs_d
            default_badge = page_d.locator("#ehr-disclosure-text").inner_text()
            assert default_badge == "Simulated Multi-Model Eval"
        finally:
            page_d.close()
            ctx_d.close()
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 3. Milestone 2A: `sim_playground_canvas.html` Live 1080p Gate C + Frames/Series
# ---------------------------------------------------------------------------


def test_sim_playground_canvas_gate_c_series_frames_and_widget(tmp_path: Path) -> None:
    frames_payload = {
        "title": "Bootstrap Confidence Sweep",
        "kicker": "STATISTICS SIMULATION WORKBENCH",
        "domain_label": "MONTE CARLO",
        "param_name": "Sample Size n",
        "param_decimals": 0,
        "duration_s": 3.0,
        "formula_tex": r"\mathrm{SE}(\hat{\theta}) = \frac{\sigma}{\sqrt{n}}",
        "frames": [
            {
                "param_value": 25,
                "bars": [0.18, 0.42, 0.74, 0.52, 0.24],
                "metrics": {"std_err": 0.160, "ci_width": 0.627},
                "annotation": "Small sample yields wide interval variance.",
            },
            {
                "param_value": 100,
                "bars": [0.08, 0.30, 0.92, 0.34, 0.10],
                "metrics": {"std_err": 0.080, "ci_width": 0.314},
                "annotation": "Quadrupling sample size halves standard error.",
            },
            {
                "param_value": 400,
                "bars": [0.02, 0.14, 1.00, 0.16, 0.03],
                "metrics": {"std_err": 0.040, "ci_width": 0.157},
                "annotation": "Distribution concentrates sharply around true mean.",
            },
        ],
    }

    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()

        # Pass A: Default Skew Paradox continuous series[] mode at 1080p
        html_series = ra.compile_web_scene_template(
            "sim_playground_canvas",
            {"title": "Prevalence Skew Paradox", "duration_s": 3.0},
            width_px=1920,
            height_px=1080,
        )
        ctx1, page1, errs1 = _open_web_scene_page(
            browser,
            html=html_series,
            width_px=1920,
            height_px=1080,
            data={"title": "Prevalence Skew Paradox", "duration_s": 3.0},
        )
        try:
            gate_series = lint_web_scene.run_dom_gate_c(
                page1,
                cues={"c_mid": 1.5},
                duration_s=3.0,
                width_px=1920,
                height_px=1080,
                scene_id="scene_sim_series",
            )
            assert errs1 == [], errs1
            assert gate_series["passed"] is True, gate_series
            assert gate_series["checks"]["determinism"]["p99_9_diff"] <= 2

            # Verify canvas visually advances between t=0.1 and t=2.7
            page1.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 0.1)
            img_a = np.asarray(Image.open(io.BytesIO(page1.screenshot(type="png"))).convert("RGB"))
            page1.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 2.7)
            img_b = np.asarray(Image.open(io.BytesIO(page1.screenshot(type="png"))).convert("RGB"))
            assert float(np.abs(img_a.astype(np.int16) - img_b.astype(np.int16)).mean()) > 0.25

            widget_probe = page1.evaluate(
                """() => {
                    const w = window.__ctlWidget;
                    const bar = document.getElementById('sim-interactive-bar');
                    w.mountInteractive(bar, { label: 'Prevalence p' });
                    return {
                        id: w ? w.id : null,
                        hasRenderState: Boolean(w && typeof w.renderState === 'function'),
                        hasSetTime: Boolean(w && typeof w.setTime === 'function'),
                        hasMountInteractive: Boolean(w && typeof w.mountInteractive === 'function'),
                        katexCount: document.querySelectorAll('#sim-katex-host .katex').length,
                        sliders: bar.querySelectorAll('input[type="range"]').length,
                    };
                }"""
            )
            assert widget_probe["id"] == "sim_playground_canvas"
            assert widget_probe["hasRenderState"] is True
            assert widget_probe["hasSetTime"] is True
            assert widget_probe["hasMountInteractive"] is True
            assert widget_probe["katexCount"] >= 1
            assert widget_probe["sliders"] == 1
        finally:
            page1.close()
            ctx1.close()

        # Pass B: Explicit frames[] distribution mode at 1080p
        html_frames = ra.compile_web_scene_template(
            "sim_playground_canvas", frames_payload, width_px=1920, height_px=1080
        )
        ctx2, page2, errs2 = _open_web_scene_page(
            browser, html=html_frames, width_px=1920, height_px=1080, data=frames_payload
        )
        try:
            gate_frames = lint_web_scene.run_dom_gate_c(
                page2,
                duration_s=3.0,
                width_px=1920,
                height_px=1080,
                scene_id="scene_sim_frames",
            )
            assert errs2 == [], errs2
            assert gate_frames["passed"] is True, gate_frames
            page2.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 2.8)
            param_txt = page2.locator("#sim-param-val").inner_text()
            readouts_txt = page2.locator("#sim-readout-grid").inner_text()
            assert param_txt == "400"
            assert "0.040" in readouts_txt
        finally:
            page2.close()
            ctx2.close()

        # Smoke render 480p15 MP4
        out_mp4 = tmp_path / "sim_playground.mp4"
        res = ra.render_web_scene_to_raw_mp4(
            ra.compile_web_scene_template(
                "sim_playground_canvas",
                {**frames_payload, "duration_s": 1.0},
                width_px=854,
                height_px=480,
            ),
            out_mp4=out_mp4,
            duration_s=1.0,
            width_px=854,
            height_px=480,
            fps=15,
            data={**frames_payload, "duration_s": 1.0},
            template_name="sim_playground_canvas",
            renderer=renderer,
            max_workers=1,
        )
        assert out_mp4.is_file() and out_mp4.stat().st_size > 1000
        assert res["frame_count"] == 15
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 4. Milestone 2B: `world_map_flyin.html` 2.42x Zoom, Cubic Skyways Under Pins, Gate C
# ---------------------------------------------------------------------------


def test_world_map_flyin_lossless_zoom_bezier_under_pins_and_gate_c(tmp_path: Path) -> None:
    map_png = tmp_path / "visual_bible" / "ref_world_map_4k.png"
    _make_synthetic_map_png(map_png)

    districts = {
        "governance_gate": {
            "district_id": "governance_gate",
            "label": "Governance Gate",
            "stage_tag": "STAGE 1 · SCOPING",
            "center_norm": [0.22, 0.64],
            "zoom_scale": 2.35,
            "accent_hex": "#7AD8C5",
            "status": "completed",
        },
        "alignment_plaza": {
            "district_id": "alignment_plaza",
            "label": "Alignment Plaza",
            "stage_tag": "STAGE 2 · CALIBRATION",
            "center_norm": [0.46, 0.44],
            "zoom_scale": 2.42,
            "accent_hex": "#93D2EC",
            "status": "active",
        },
        "measure_foundry": {
            "district_id": "measure_foundry",
            "label": "Measure Foundry",
            "stage_tag": "STAGE 3 · AUTOMATION",
            "center_norm": [0.74, 0.56],
            "zoom_scale": 2.42,
            "accent_hex": "#8DD4A0",
            "status": "upcoming",
        },
        "synthesis_spire": {
            "district_id": "synthesis_spire",
            "label": "Synthesis Spire",
            "stage_tag": "STAGE 4 · PRODUCTION",
            "center_norm": [0.60, 0.28],
            "zoom_scale": 2.38,
            "accent_hex": "#F2CF6D",
            "status": "upcoming",
        },
    }

    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()

        # Pass A: Built-in deterministic warm_chalkboard fallback canvas + skyway_bezier mode at 1080p
        skyway_data = {
            "title": "Discipline Lifecycle Territory",
            "duration_s": 4.0,
            "direction": "zoom_in",
            "route_mode": "skyway_bezier",
            "districts": districts,
        }
        html_sky = ra.compile_web_scene_template(
            "world_map_flyin", skyway_data, width_px=1920, height_px=1080
        )
        ctx1, page1, errs1 = _open_web_scene_page(
            browser, html=html_sky, width_px=1920, height_px=1080, data=skyway_data
        )
        try:
            gate_sky = lint_web_scene.run_dom_gate_c(
                page1,
                cues={"c_overview": 0.1, "c_mid": 2.0, "c_focus": 3.5},
                duration_s=4.0,
                width_px=1920,
                height_px=1080,
                scene_id="scene_world_skyway",
            )
            assert errs1 == [], errs1
            assert gate_sky["passed"] is True, gate_sky
            assert gate_sky["checks"]["overlap"]["passed"] is True
            assert gate_sky["checks"]["caption_safe_zone"]["passed"] is True
            assert gate_sky["checks"]["determinism"]["p99_9_diff"] <= 2

            # Verify zero polylines, smooth cubic bezier paths strictly UNDER .pin z-index, and 2.42x zoom
            page1.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 0.2)
            overview_info = page1.evaluate(
                """() => {
                    const svgCs = getComputedStyle(document.getElementById('wmf-skyway-svg'));
                    const pinsCs = getComputedStyle(document.getElementById('wmf-pins-layer'));
                    const paths = Array.from(document.querySelectorAll('#wmf-skyway-paths path'))
                        .map((p) => p.getAttribute('d') || '');
                    const w = window.__ctlWidget;
                    const bar = document.getElementById('wmf-interactive-bar');
                    w.mountInteractive(bar, {});
                    return {
                        state: window.__ctlMapState,
                        svgZ: parseInt(svgCs.zIndex, 10),
                        pinsZ: parseInt(pinsCs.zIndex, 10),
                        allCubicPaths: paths.length > 0 && paths.every((d) => d.includes(' C ')),
                        widgetId: w ? w.id : null,
                        hasRenderState: Boolean(w && typeof w.renderState === 'function'),
                        hasSetTime: Boolean(w && typeof w.setTime === 'function'),
                        hasMountInteractive: Boolean(w && typeof w.mountInteractive === 'function'),
                        ctrlCount: bar.querySelectorAll('button, input').length,
                    };
                }"""
            )
            assert overview_info["state"]["polylineCount"] == 0
            assert overview_info["state"]["skywayPathCount"] >= 3
            assert overview_info["state"]["pinCurveCollisions"] == 0
            assert overview_info["allCubicPaths"] is True
            assert overview_info["svgZ"] < overview_info["pinsZ"]
            assert overview_info["widgetId"] == "world_map_flyin"
            assert overview_info["hasRenderState"] is True
            assert overview_info["hasSetTime"] is True
            assert overview_info["hasMountInteractive"] is True
            assert overview_info["ctrlCount"] >= 5

            page1.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 3.8)
            zoom_info = page1.evaluate("() => window.__ctlMapState")
            assert zoom_info["scale"] == pytest.approx(2.42, abs=0.02)
            assert zoom_info["activeDistrictId"] == "alignment_plaza"
        finally:
            page1.close()
            ctx1.close()

        # Pass B: Loaded map_url via https://ctl.local/workspace/ + zoom_out visual outro mode
        loaded_data = {
            "title": "Visual Outro Skyway Tease",
            "duration_s": 3.0,
            "direction": "zoom_out",
            "route_mode": "district_beacons",
            "map_url": "https://ctl.local/workspace/visual_bible/ref_world_map_4k.png",
            "districts": districts,
        }
        html_outro = ra.compile_web_scene_template(
            "world_map_flyin", loaded_data, width_px=1920, height_px=1080
        )
        ctx2, page2, errs2 = _open_web_scene_page(
            browser,
            html=html_outro,
            width_px=1920,
            height_px=1080,
            data=loaded_data,
            workspace_dir=tmp_path,
        )
        try:
            gate_outro = lint_web_scene.run_dom_gate_c(
                page2,
                duration_s=3.0,
                width_px=1920,
                height_px=1080,
                scene_id="scene_world_outro",
            )
            assert errs2 == [], errs2
            assert gate_outro["passed"] is True, gate_outro
            state_end = page2.evaluate(
                "async () => { await window.__ctlSetTime(2.9); return window.__ctlMapState; }"
            )
            assert state_end["mapLoaded"] is True
            assert state_end["scale"] == pytest.approx(1.0, abs=0.02)
            assert state_end["polylineCount"] == 0
        finally:
            page2.close()
            ctx2.close()

        # Smoke render 480p15 MP4
        out_mp4 = tmp_path / "world_map_flyin.mp4"
        res = ra.render_web_scene_to_raw_mp4(
            ra.compile_web_scene_template(
                "world_map_flyin",
                {**skyway_data, "duration_s": 1.0},
                width_px=854,
                height_px=480,
            ),
            out_mp4=out_mp4,
            duration_s=1.0,
            width_px=854,
            height_px=480,
            fps=15,
            data={**skyway_data, "duration_s": 1.0},
            template_name="world_map_flyin",
            renderer=renderer,
            max_workers=1,
        )
        assert out_mp4.is_file() and out_mp4.stat().st_size > 1000
        assert res["frame_count"] == 15
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 5. Milestone 2C: `normal_relight_stage.html` Pixel-Shader, Matte Ambient >= 0.84, max_diff <= 1
# ---------------------------------------------------------------------------


def test_normal_relight_stage_pixel_shader_ambient_floor_and_zero_flicker(tmp_path: Path) -> None:
    base_png = tmp_path / "plates" / "duplex_base.png"
    norm_png = tmp_path / "plates" / "duplex_normals.png"
    _make_synthetic_plate_and_normals(base_png, norm_png)

    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()

        # Pass A: Procedural normal-sphere fallback + matte ambient clamp verification (0.10 -> >= 0.84)
        proc_data = {
            "title": "Camera-Space Normal Relighting",
            "duration_s": 3.0,
            "ambient_floor": 0.10,  # Intentionally below 0.84 to verify hard clamp!
            "light_keyframes": [
                {
                    "at_s": 0.0,
                    "lx": -0.82,
                    "ly": 0.35,
                    "lz": 0.55,
                    "color": "#93D2EC",
                    "intensity": 1.1,
                    "ambient": 0.10,
                    "callout": "Left sky-chalk studio key light illuminating chalkboard geometry.",
                },
                {
                    "at_s": 3.0,
                    "lx": 0.82,
                    "ly": 0.35,
                    "lz": 0.55,
                    "color": "#F2CF6D",
                    "intensity": 1.1,
                    "ambient": 0.25,
                    "callout": "Right ochre studio light sweeping across surface normals.",
                },
            ],
        }
        html_proc = ra.compile_web_scene_template(
            "normal_relight_stage", proc_data, width_px=1920, height_px=1080
        )
        ctx1, page1, errs1 = _open_web_scene_page(
            browser, html=html_proc, width_px=1920, height_px=1080, data=proc_data
        )
        try:
            gate_proc = lint_web_scene.run_dom_gate_c(
                page1,
                cues={"c_left": 0.0, "c_mid": 1.5, "c_right": 2.9},
                duration_s=3.0,
                width_px=1920,
                height_px=1080,
                scene_id="scene_relight_proc",
            )
            assert errs1 == [], errs1
            assert gate_proc["passed"] is True, gate_proc
            # Gate C cross-platform compositor tolerance (<= 2 LSB for macOS Metal/Skia dithering)
            assert gate_proc["checks"]["determinism"]["p99_9_diff"] <= 2
            assert gate_proc["checks"]["determinism"]["max_diff"] <= 2
            # Strict 0-LSB pixel-shader determinism directly on the 2D canvas buffer
            proc_canvas_diff = page1.evaluate(
                """async () => {
                    const c = document.getElementById('nrs-canvas');
                    const ctx = c.getContext('2d');
                    await Promise.resolve(window.__ctlSetTime(0.0));
                    await Promise.resolve(window.__ctlSetTime(2.7));
                    await Promise.resolve(window.__ctlSetTime(1.5));
                    const a = new Uint8Array(ctx.getImageData(0, 0, c.width, c.height).data);
                    await Promise.resolve(window.__ctlSetTime(0.0));
                    await Promise.resolve(window.__ctlSetTime(2.7));
                    await Promise.resolve(window.__ctlSetTime(1.5));
                    const b = ctx.getImageData(0, 0, c.width, c.height).data;
                    let mx = 0;
                    for (let i = 0; i < a.length; i++) {
                        const d = Math.abs(a[i] - b[i]);
                        if (d > mx) mx = d;
                    }
                    return mx;
                }"""
            )
            assert proc_canvas_diff == 0

            # Verify directional lighting visibly shifts pixels left -> right & ambient clamped >= 0.84
            page1.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 0.0)
            state_left = page1.evaluate("() => window.__ctlRelightState")
            shot_left = np.asarray(
                Image.open(io.BytesIO(page1.screenshot(type="png"))).convert("RGB"), dtype=np.int16
            )

            page1.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 3.0)
            state_right = page1.evaluate("() => window.__ctlRelightState")
            shot_right = np.asarray(
                Image.open(io.BytesIO(page1.screenshot(type="png"))).convert("RGB"), dtype=np.int16
            )

            assert state_left["ambient"] >= 0.84
            assert state_right["ambient"] >= 0.84
            assert state_left["lx"] < -0.5
            assert state_right["lx"] > 0.5
            assert float(np.abs(shot_left - shot_right).mean()) > 0.5
            assert state_left["sourceMode"] == "procedural_sphere"

            # Verify Seam B widget registration
            w_info = page1.evaluate(
                """() => {
                    const w = window.__ctlWidget;
                    const bar = document.getElementById('nrs-interactive-bar');
                    w.mountInteractive(bar, {});
                    return {
                        id: w ? w.id : null,
                        sliders: bar.querySelectorAll('input[type="range"]').length,
                    };
                }"""
            )
            assert w_info["id"] == "normal_relight_stage"
            assert w_info["sliders"] == 2
        finally:
            page1.close()
            ctx1.close()

        # Pass B: External base_url + normal_url loaded cleanly over https://ctl.local/workspace/
        plate_data = {
            "title": "Plate & 3D Normal Map Stage",
            "duration_s": 2.0,
            "base_url": "https://ctl.local/workspace/plates/duplex_base.png",
            "normal_url": "https://ctl.local/workspace/plates/duplex_normals.png",
            "light_keyframes": [
                {
                    "at_s": 0.0,
                    "lx": -0.7,
                    "ly": 0.4,
                    "lz": 0.6,
                    "color": "#93D2EC",
                    "ambient": 0.86,
                },
                {"at_s": 2.0, "lx": 0.7, "ly": 0.4, "lz": 0.6, "color": "#8DD4A0", "ambient": 0.86},
            ],
        }
        html_plate = ra.compile_web_scene_template(
            "normal_relight_stage", plate_data, width_px=1920, height_px=1080
        )
        ctx2, page2, errs2 = _open_web_scene_page(
            browser,
            html=html_plate,
            width_px=1920,
            height_px=1080,
            data=plate_data,
            workspace_dir=tmp_path,
        )
        try:
            gate_plate = lint_web_scene.run_dom_gate_c(
                page2,
                duration_s=2.0,
                width_px=1920,
                height_px=1080,
                scene_id="scene_relight_plate",
            )
            assert errs2 == [], errs2
            assert gate_plate["passed"] is True, gate_plate
            assert gate_plate["checks"]["determinism"]["p99_9_diff"] <= 2
            assert gate_plate["checks"]["determinism"]["max_diff"] <= 2
            plate_canvas_diff = page2.evaluate(
                """async () => {
                    const c = document.getElementById('nrs-canvas');
                    const ctx = c.getContext('2d');
                    await Promise.resolve(window.__ctlSetTime(0.0));
                    await Promise.resolve(window.__ctlSetTime(1.8));
                    await Promise.resolve(window.__ctlSetTime(1.0));
                    const a = new Uint8Array(ctx.getImageData(0, 0, c.width, c.height).data);
                    await Promise.resolve(window.__ctlSetTime(0.0));
                    await Promise.resolve(window.__ctlSetTime(1.8));
                    await Promise.resolve(window.__ctlSetTime(1.0));
                    const b = ctx.getImageData(0, 0, c.width, c.height).data;
                    let mx = 0;
                    for (let i = 0; i < a.length; i++) {
                        const d = Math.abs(a[i] - b[i]);
                        if (d > mx) mx = d;
                    }
                    return mx;
                }"""
            )
            assert plate_canvas_diff == 0
            relight_state = page2.evaluate("() => window.__ctlRelightState")
            assert relight_state["sourceMode"] == "plate_and_normal_map"
            assert relight_state["ambient"] >= 0.84
            # Verify base warm_chalkboard slate pixels (25, 35, 31) never crush below 0.84 * base floor
            corner_rgb = page2.evaluate(
                """() => {
                    const c = document.getElementById('nrs-canvas');
                    const d = c.getContext('2d').getImageData(4, 4, 1, 1).data;
                    return [d[0], d[1], d[2]];
                }"""
            )
            assert corner_rgb[0] >= int(25 * 0.84)
            assert corner_rgb[1] >= int(35 * 0.84)
            assert corner_rgb[2] >= int(31 * 0.84)
        finally:
            page2.close()
            ctx2.close()

        # Smoke render 480p15 MP4
        out_mp4 = tmp_path / "normal_relight.mp4"
        res = ra.render_web_scene_to_raw_mp4(
            ra.compile_web_scene_template(
                "normal_relight_stage",
                {**proc_data, "duration_s": 1.0},
                width_px=854,
                height_px=480,
            ),
            out_mp4=out_mp4,
            duration_s=1.0,
            width_px=854,
            height_px=480,
            fps=15,
            data={**proc_data, "duration_s": 1.0},
            template_name="normal_relight_stage",
            renderer=renderer,
            max_workers=1,
        )
        assert out_mp4.is_file() and out_mp4.stat().st_size > 1000
        assert res["frame_count"] == 15
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 6. Spec 3 Readiness: Portrait (9:16) Reflow Without Overflow
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "template_name",
    ("eval_harness_replay", "sim_playground_canvas", "world_map_flyin"),
)
def test_phase2_widget_templates_reflow_cleanly_at_portrait_9x16(template_name: str) -> None:
    html = ra.compile_web_scene_template(
        template_name,
        {"title": f"Portrait {template_name}", "duration_s": 2.0},
        width_px=1080,
        height_px=1920,
    )
    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()
        ctx, page, errs = _open_web_scene_page(
            browser,
            html=html,
            width_px=1080,
            height_px=1920,
            data={"title": f"Portrait {template_name}", "duration_s": 2.0},
        )
        try:
            page.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 1.0)
            probe = page.evaluate(
                """() => {
                    const root = document.getElementById('scene-root');
                    return {
                        aspect: root.getAttribute('data-aspect'),
                        overflowX: root.scrollWidth - root.clientWidth,
                        overflowY: root.scrollHeight - root.clientHeight,
                        widgetId: window.__ctlWidget ? window.__ctlWidget.id : null,
                    };
                }"""
            )
            assert errs == [], errs
            assert probe["aspect"] == "portrait"
            assert probe["overflowX"] <= 1
            assert probe["overflowY"] <= 1
            assert probe["widgetId"] == template_name
        finally:
            page.close()
            ctx.close()
    finally:
        renderer.close()
