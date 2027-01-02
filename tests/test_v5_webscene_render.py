"""Offline tests for Phase 1 Wave 2-B: WebScene engine, 6 Tier-A archetypes & stateless Batch routing."""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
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
import gemini_qa
import genmedia_assets as ga
import render_assets as ra
import schemas
from schemas import (
    ActualBeatOffsets,
    BookVisualBible,
    ProjectConfig,
    ProjectManifest,
    ReferencePlateRecord,
    SceneManifestEntry,
    SfxEventManifest,
    compute_visual_bible_sha256,
    file_sha256,
    load_project_manifest,
    save_project_manifest,
    save_visual_bible,
)


def _ffprobe_json(mp4_path: Path) -> dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    assert ffprobe, "ffprobe must be installed on PATH"
    res = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(mp4_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(res.stdout)


def _make_chalk_png_bytes(
    width: int = 256, height: int = 192, *, transparent: bool = False
) -> bytes:
    """Create a synthetic warm_chalkboard PNG that cleanly passes NumPy Baker Telemetry."""
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    if transparent:
        # Clean centered matte slate chalk prism with sky-blue chalk rim on transparent alpha
        arr[..., 3] = 0
        arr[32 : height - 32, 48 : width - 48, 0] = 37
        arr[32 : height - 32, 48 : width - 48, 1] = 52
        arr[32 : height - 32, 48 : width - 48, 2] = 46
        arr[32 : height - 32, 48 : width - 48, 3] = 255
        arr[32:38, 48 : width - 48, :3] = (147, 210, 236)
    else:
        arr[..., 0] = 25
        arr[..., 1] = 35
        arr[..., 2] = 31
        arr[..., 3] = 255
        arr[40:140, 60:196, :3] = (37, 52, 46)
        arr[40:46, 60:196, :3] = (147, 210, 236)
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGBA").save(buf, format="PNG")
    return buf.getvalue()


def _make_fake_book_visual_bible(book_dir: Path) -> tuple[BookVisualBible, Path]:
    vb_dir = book_dir / "visual_bible"
    vb_dir.mkdir(parents=True, exist_ok=True)
    plate_specs = [
        ("ref_world_campus", "Warm chalkboard university campus", False, (128, 72)),
        ("ref_metaphor_object", "Isolated chalk seminar balance scale", True, (96, 96)),
        ("ref_human_cast", "Diverse editorial chalk human cast", True, (96, 72)),
        ("ref_backdrop_texture", "Matte green-slate blackboard backdrop", False, (128, 72)),
    ]
    plates: dict[schemas.VisualBiblePlateId, ReferencePlateRecord] = {}
    for pid, role, is_rgba, (pw, ph) in plate_specs:
        p = vb_dir / f"{pid}.png"
        Image.new(
            "RGBA" if is_rgba else "RGB", (pw, ph), (25, 35, 31, 255) if is_rgba else (25, 35, 31)
        ).save(p, format="PNG")
        plates[pid] = ReferencePlateRecord(  # type: ignore[index]
            plate_id=pid,  # type: ignore[arg-type]
            path=f"visual_bible/{pid}.png",
            sha256=file_sha256(p),
            role=role,
            transparent_rgba=is_rgba,
            width_px=pw,
            height_px=ph,
        )
    sheet = vb_dir / "style_contact_sheet.png"
    Image.new("RGB", (256, 144), (25, 35, 31)).save(sheet, format="PNG")
    palette = schemas.default_visual_bible_palette("warm_chalkboard")
    style_lock = schemas.VisualBibleStyleLock()
    vb_sha = compute_visual_bible_sha256(
        aesthetic_preset="warm_chalkboard",
        palette_hex=palette,
        style_lock=style_lock,
        reference_plates=plates,
    )
    now = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)
    bible = BookVisualBible(
        book_id="test_book",
        aesthetic_preset="warm_chalkboard",
        palette_hex=palette,
        style_lock=style_lock,
        reference_plates=plates,
        created_at=now,
        visual_bible_sha256=vb_sha,
    )
    bible_path = save_visual_bible(bible, book_dir / "visual_bible.json")
    return bible, bible_path


def _run_dom_geometry_probe(page: Any, *, width_px: int, height_px: int) -> dict[str, Any]:
    """Runtime DOM geometry check matching Spec 1 §4.4 DOM Gate C invariants."""
    return page.evaluate(
        """({ widthPx, heightPx }) => {
            const root = document.querySelector('#scene-root, #motion-root');
            if (!root) return { ok: false, errors: ['Missing #scene-root'] };
            const errors = [];
            const captionLimitY = (925 / 1080) * heightPx;

            if (root.scrollWidth > root.clientWidth + 1) {
                errors.push(`Horizontal overflow: scrollWidth=${root.scrollWidth} > clientWidth=${root.clientWidth}`);
            }
            if (root.scrollHeight > root.clientHeight + 1) {
                errors.push(`Vertical overflow: scrollHeight=${root.scrollHeight} > clientHeight=${root.clientHeight}`);
            }

            const isVisible = (el) => {
                const st = getComputedStyle(el);
                if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) < 0.01) {
                    return false;
                }
                const r = el.getBoundingClientRect();
                return r.width > 1 && r.height > 1;
            };

            const safeEls = Array.from(
                root.querySelectorAll('[data-no-overlap], [data-hud], [data-callout], h1, h2, .katex-display')
            ).filter(isVisible);
            for (const el of safeEls) {
                const r = el.getBoundingClientRect();
                if (r.bottom > captionLimitY + 1.5) {
                    errors.push(
                        `Caption safe-zone intrusion (${el.tagName}#${el.id || ''}.${el.className}): ` +
                        `bottom=${r.bottom.toFixed(1)} > ${captionLimitY.toFixed(1)}`
                    );
                }
            }

            const noOverlap = Array.from(root.querySelectorAll('[data-no-overlap]')).filter(isVisible);
            for (let i = 0; i < noOverlap.length; i++) {
                for (let j = i + 1; j < noOverlap.length; j++) {
                    const a = noOverlap[i];
                    const b = noOverlap[j];
                    if (a.contains(b) || b.contains(a)) continue;
                    const ra = a.getBoundingClientRect();
                    const rb = b.getBoundingClientRect();
                    const ix = Math.max(0, Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left));
                    const iy = Math.max(0, Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top));
                    const inter = ix * iy;
                    if (inter <= 0) continue;
                    const areaA = ra.width * ra.height;
                    const areaB = rb.width * rb.height;
                    const iou = inter / Math.max(1e-6, areaA + areaB - inter);
                    const iomin = inter / Math.max(1e-6, Math.min(areaA, areaB));
                    if (iou > 0.02 || iomin > 0.05) {
                        errors.push(
                            `Pairwise overlap (${a.getAttribute('data-anchor') || a.id} vs ` +
                            `${b.getAttribute('data-anchor') || b.id}): IoU=${iou.toFixed(3)}, IoMin=${iomin.toFixed(3)}`
                        );
                    }
                }
            }

            if (heightPx >= 1000) {
                const bodyEls = Array.from(root.querySelectorAll('.ctl-body, p, .callout-label')).filter(isVisible);
                for (const el of bodyEls) {
                    const fs = parseFloat(getComputedStyle(el).fontSize);
                    if (fs < 23.5) {
                        errors.push(`Body font floor violated (${el.className}): ${fs}px < 24px`);
                    }
                }
                const monoEls = Array.from(root.querySelectorAll('.xterm, code, pre')).filter(isVisible);
                for (const el of monoEls) {
                    const fs = parseFloat(getComputedStyle(el).fontSize);
                    if (fs < 16.5) {
                        errors.push(`Mono font floor violated (${el.tagName}.${el.className}): ${fs}px < 17px`);
                    }
                }
            }

            return {
                ok: errors.length === 0,
                errors: errors,
                checkedNoOverlap: noOverlap.length,
                captionLimitY: captionLimitY,
            };
        }""",
        {"widthPx": width_px, "heightPx": height_px},
    )


# ---------------------------------------------------------------------------
# 1. Path Resolvers & Cache Hash Sync (Zero V4 Hash Drift)
# ---------------------------------------------------------------------------


def test_v5_path_resolvers_and_cache_hash_sync_zero_v4_drift() -> None:
    assert ra.resolve_skill_assets_dir().is_dir()
    assert ra.resolve_tokens_path().is_file()
    assert ra.resolve_vendor_dir().is_dir()
    assert ra.resolve_web_scenes_dir().is_dir()

    # V5 web_scenes template hash tracks tokens_sha256 & vendor_sha256
    v5_spec = {
        "asset_id": "v5_stinger",
        "producer": "html_motion",
        "template": "act_stinger_v2",
        "spec": {"title": "Act Opener", "duration_s": 2.0},
    }
    h_default = ra.expected_asset_spec_hash(v5_spec)
    h_alt_tok = ra.expected_asset_spec_hash(v5_spec, tokens_sha256="sha256:" + "a" * 64)
    h_alt_ven = ra.expected_asset_spec_hash(v5_spec, vendor_sha256="sha256:" + "b" * 64)
    assert h_default != h_alt_tok
    assert h_default != h_alt_ven

    # Legacy V4 specs MUST remain bit-for-bit invariant to tokens_sha256 / vendor_sha256
    legacy_specs = [
        {
            "asset_id": "legacy_card",
            "producer": "html_card",
            "template": "comparison_card",
            "spec": {"title": "Compare"},
        },
        {
            "asset_id": "legacy_d2",
            "producer": "d2_diagram",
            "spec": {"d2_source": "a -> b"},
        },
        {
            "asset_id": "legacy_mpl",
            "producer": "mpl_chart",
            "spec": {"chart_type": "heatmap", "values": [[0.1, 0.9]]},
        },
        {
            "asset_id": "legacy_motion",
            "producer": "html_motion",
            "template": "act_stinger",
            "spec": {"title": "Legacy Stinger", "duration_s": 1.8},
        },
        {
            "asset_id": "legacy_plate",
            "producer": "editorial_plate",
            "spec": {"prompt": "Warm chalkboard prism", "layers": 1},
        },
    ]
    for sp in legacy_specs:
        h1 = ra.expected_asset_spec_hash(sp, visual_bible_sha256="", saturation_boost=1.04)
        h2 = ra.expected_asset_spec_hash(
            sp,
            visual_bible_sha256="",
            saturation_boost=1.04,
            tokens_sha256="sha256:" + "c" * 64,
            vendor_sha256="sha256:" + "d" * 64,
        )
        assert h1 == h2, f"Legacy V4 hash drifted for {sp['asset_id']}"


# ---------------------------------------------------------------------------
# 2. Virtual `https://ctl.local/**` Route, ESM Three.js, External Abort & Traversal Guard
# ---------------------------------------------------------------------------


def test_virtual_route_serves_local_esm_aborts_external_and_blocks_traversal(
    tmp_path: Path,
) -> None:
    scene_dir = tmp_path / "scene_01"
    scene_dir.mkdir(parents=True)
    (scene_dir / "local_data.json").write_text('{"ok": true, "v": 7}', encoding="utf-8")

    ws_dir = tmp_path / "ws"
    (ws_dir / "experiments").mkdir(parents=True)
    (ws_dir / "experiments" / "exp_a.json").write_text('{"metric": 0.84}', encoding="utf-8")

    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("TOP_SECRET", encoding="utf-8")

    test_html = """<!DOCTYPE html>
<html>
<head>
  <link rel="stylesheet" href="https://ctl.local/tokens.css" />
</head>
<body>
  <div id="scene-root">route test</div>
  <script type="module">
    import * as THREE from 'https://ctl.local/vendor/three/three.module.js';
    window.__threeVersion = THREE.REVISION;
    window.__hasScene = typeof THREE.Scene === 'function';
    window.__ctlReady = Promise.resolve(true);
  </script>
</body>
</html>"""

    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()
        context = browser.new_context(viewport={"width": 640, "height": 360})
        page = context.new_page()
        ra.PlaywrightCardRenderer._install_ctl_virtual_route(
            page,
            html=test_html,
            scene_dir=scene_dir,
            workspace_dir=ws_dir,
        )
        page.goto("https://ctl.local/index.html", wait_until="load")
        page.evaluate("async () => { if (window.__ctlReady) await window.__ctlReady; }")

        # 1. Three.js 0.188.0 ESM imported cleanly over virtual https://ctl.local/vendor/
        assert page.evaluate("() => window.__hasScene") is True
        assert int(page.evaluate("() => Number(window.__threeVersion)")) >= 180

        # 2. Local routes return 200 with expected content
        probe = page.evaluate(
            """async () => {
                const check = async (url) => {
                    try {
                        const r = await fetch(url);
                        const txt = await r.text();
                        return { ok: r.ok, status: r.status, ct: r.headers.get('content-type') || '', len: txt.length, body: txt.slice(0, 400) };
                    } catch (err) {
                        return { aborted: true, err: String(err) };
                    }
                };
                return {
                    tokensJson: await check('https://ctl.local/tokens.json'),
                    tokensCss: await check('https://ctl.local/tokens.css'),
                    fontTtf: await check('https://ctl.local/fonts/Inter-Regular.ttf'),
                    kitJs: await check('https://ctl.local/vendor/ctl/web_lecture_kit.js'),
                    iconsJson: await check('https://ctl.local/icons/lucide_paths.json'),
                    bgPng: await check('https://ctl.local/backgrounds/warm_chalkboard_curiosity.png'),
                    sceneLocal: await check('https://ctl.local/scene/local_data.json'),
                    wsExp: await check('https://ctl.local/workspace/experiments/exp_a.json'),
                    extHttps: await check('https://example.com/blocked.js'),
                    extHttp: await check('http://cdn.jsdelivr.net/npm/d3'),
                    travEncoded: await check('https://ctl.local/scene/%2e%2e/secret.txt'),
                    travVendor: await check('https://ctl.local/vendor/%2e%2e/%2e%2e/scripts/render_assets.py'),
                };
            }"""
        )

        assert probe["tokensJson"]["status"] == 200
        assert "application/json" in probe["tokensJson"]["ct"]
        assert probe["tokensCss"]["status"] == 200
        assert "--ctl-bg-canvas" in probe["tokensCss"]["body"]
        assert probe["fontTtf"]["status"] == 200 and probe["fontTtf"]["len"] > 1000
        assert probe["kitJs"]["status"] == 200 and "javascript" in probe["kitJs"]["ct"]
        assert probe["iconsJson"]["status"] == 200
        assert probe["bgPng"]["status"] == 200 and "image/png" in probe["bgPng"]["ct"]
        assert probe["sceneLocal"]["status"] == 200 and '"v": 7' in probe["sceneLocal"]["body"]
        assert probe["wsExp"]["status"] == 200 and "0.84" in probe["wsExp"]["body"]

        # 3. Every external origin MUST be aborted
        assert probe["extHttps"].get("aborted") is True
        assert probe["extHttp"].get("aborted") is True

        # 4. Path traversal MUST be rejected (403 or 404) and never leak secret content
        assert probe["travEncoded"].get("status") in (403, 404)
        assert "TOP_SECRET" not in probe["travEncoded"].get("body", "")
        assert probe["travVendor"].get("status") in (403, 404)

        page.close()
        context.close()
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 3. `render_card()` Transparent Corner Backward Compatibility (`(0,0)` alpha == 0)
# ---------------------------------------------------------------------------


def test_render_card_retains_transparent_corner_alpha_zero(tmp_path: Path) -> None:
    assets_dir = tmp_path / "04_scenes" / "scene_01_card" / "assets"
    renderer = ra.PlaywrightCardRenderer()
    spec = {
        "asset_id": "v5_compat_card",
        "producer": "html_card",
        "template": "comparison_card",
        "width_px": 900,
        "dpr": 2,
        "expected_anchors": ["row_a"],
        "spec": {
            "title": "Backward Compatibility Check",
            "columns": ["Item", "Status"],
            "rows": [{"anchor_id": "row_a", "cells": ["Alpha Corner", "Transparent"]}],
        },
    }
    try:
        rec, _man, cached = ra.compile_asset(
            spec, assets_dir=assets_dir, workspace_dir=tmp_path, card_renderer=renderer
        )
        assert cached is False
        with Image.open(tmp_path / rec.png_path) as im:
            assert im.mode == "RGBA"
            assert im.getpixel((0, 0))[3] == 0
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 4. Async `await __ctlSetTime(t)` with `@xterm/xterm` Determinism
# ---------------------------------------------------------------------------


def test_async_ctl_set_time_settles_xterm_and_is_seek_deterministic(tmp_path: Path) -> None:
    spec = {
        "title": "Classifier Calibration Replay",
        "kicker": "EXECUTION REPLAY",
        "duration_s": 1.0,
        "language": "python",
        "code_before": "def judge(x):\n    return x > 0.5",
        "code_after": "def judge(x):\n    return x >= 0.72 and x.is_valid",
        "terminal_lines": [
            {"at_s": 0.1, "text": "\x1b[36m$ uv run eval_check.py\x1b[0m"},
            {"at_s": 0.4, "text": "\x1b[32mPASS\x1b[0m 42 / 48 cases aligned"},
            {"at_s": 0.7, "text": "Precision=0.914  Recall=0.875"},
        ],
        "confusion_matrix": [[28, 4], [2, 14]],
        "kpis": [
            {"label": "Precision", "value": 0.914, "decimals": 3},
            {"label": "Recall", "value": 0.875, "decimals": 3},
        ],
    }
    html = ra.compile_web_scene_template(
        "terminal_notebook_replay", spec, width_px=854, height_px=480
    )
    out_mp4 = tmp_path / "xterm_raw.mp4"
    out_kf = tmp_path / "xterm_kf.png"

    determinism_diff: dict[str, float] = {}

    def _gate_c_seek_check(page: Any) -> dict[str, Any]:
        # Two-pass arbitrary seek: 0.0 -> 0.9 -> 0.5 (capture A), repeat (capture B)
        pngs: list[np.ndarray] = []
        for _ in range(2):
            for ts in (0.0, 0.9, 0.5):
                page.evaluate(
                    "async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }",
                    ts,
                )
            raw_bytes = page.screenshot(type="png")
            pngs.append(
                np.asarray(Image.open(io.BytesIO(raw_bytes)).convert("RGB"), dtype=np.int32)
            )
        diff = np.abs(pngs[0] - pngs[1])
        determinism_diff["p999"] = float(np.percentile(diff, 99.9))
        determinism_diff["mean"] = float(diff.mean())
        # Verify terminal & KPIs settled to exact frozen floats at t=0.92
        page.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 0.92)
        kpi_text = page.locator("#tnr-kpi-col").inner_text()
        geom = _run_dom_geometry_probe(page, width_px=854, height_px=480)
        return {"passed": geom["ok"], "kpi_text": kpi_text, **determinism_diff, **geom}

    res = ra.render_web_scene_to_raw_mp4(
        html,
        out_mp4=out_mp4,
        duration_s=1.0,
        width_px=854,
        height_px=480,
        fps=15,
        data=ra.resolve_web_scene_data(spec),
        gate_c_fn=_gate_c_seek_check,
        out_keyframe_png=out_kf,
        keyframe_t_s=0.85,
        max_workers=1,
    )
    assert Path(res["raw_mp4_path"]).is_file()
    assert out_kf.is_file()
    assert res["workers_used"] == 1
    assert res["uses_webgl"] is False
    assert res["gate_c_report"]["passed"] is True
    assert determinism_diff["p999"] <= 2.0
    assert determinism_diff["mean"] <= 0.15
    assert "0.914" in res["gate_c_report"]["kpi_text"]
    assert "0.875" in res["gate_c_report"]["kpi_text"]


# ---------------------------------------------------------------------------
# 5. Seam B Payload Injection, SFX/BeatOffsets Sidecars & `__ctlWidget` Contract
# ---------------------------------------------------------------------------


def test_seam_b_payload_sfx_offsets_and_widget_contract(tmp_path: Path) -> None:
    exp_dir = tmp_path / "experiments"
    exp_dir.mkdir(parents=True)
    (exp_dir / "cal_run.json").write_text(
        json.dumps(
            {
                "value_start": 0.32,
                "value_end": 0.81,
                "bands": [
                    {"label": "Drift", "min": 0.0, "max": 0.4, "color": "#FAA99B"},
                    {"label": "Borderline", "min": 0.4, "max": 0.7, "color": "#F2CF6D"},
                    {"label": "Aligned", "min": 0.7, "max": 1.0, "color": "#8DD4A0"},
                ],
                "bars": [0.18, 0.42, 0.88, 0.74, 0.25],
            }
        ),
        encoding="utf-8",
    )

    anchors_payload = {
        "scene_id": "scene_08_web",
        "fps": 15,
        "total_scene_duration_s": 1.0,
        "cues": {"c_intro": 0.1, "c_morph": 0.5},
        "beats": [
            {
                "beat_id": "b01",
                "timeline_start_s": 0.0,
                "timeline_end_s": 1.0,
                "speech_start_s": 0.05,
                "speech_end_s": 0.90,
                "words": [
                    {"word": "observed", "start_s": 0.15, "end_s": 0.30},
                    {"word": "agreement", "start_s": 0.32, "end_s": 0.55},
                ],
            }
        ],
    }

    spec = {
        "title": "Calibration Morph",
        "experiment_ref": "experiments/cal_run.json",
        "duration_s": 1.0,
    }
    resolved_data = ra.resolve_web_scene_data(spec, workspace_dir=tmp_path)
    assert resolved_data["value_end"] == pytest.approx(0.81)
    assert len(resolved_data["bands"]) == 3

    html = ra.compile_web_scene_template("data_morph_katex", spec, width_px=1920, height_px=1080)
    out_mp4 = tmp_path / "morph_raw.mp4"

    def _inspect_seam_b(page: Any) -> dict[str, Any]:
        page.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 0.85)
        seam = page.evaluate(
            """() => {
                const w = window.__ctlWidget;
                return {
                    mode: window.__ctlMode,
                    hasTokens: Boolean(window.__ctlTokens && window.__ctlTokens.surfaces),
                    dataValEnd: window.__ctlData && window.__ctlData.value_end,
                    anchorsScene: window.__ctlAnchors && window.__ctlAnchors.scene_id,
                    widgetId: w ? w.id : null,
                    hasRenderState: Boolean(w && typeof w.renderState === 'function'),
                    hasSetTime: Boolean(w && typeof w.setTime === 'function'),
                    hasMountInteractive: Boolean(w && typeof w.mountInteractive === 'function'),
                    scalarText: document.getElementById('dm-scalar-val').textContent,
                    katexRendered: document.querySelectorAll('#katex-host .katex').length > 0,
                };
            }"""
        )
        # Verify interactive mount works cleanly for Spec 3 explorable.html reuse
        slider_count = page.evaluate(
            """() => {
                const bar = document.getElementById('dm-interactive-bar');
                window.__ctlWidget.mountInteractive(bar, { label: 'Threshold' });
                return bar.querySelectorAll('input[type="range"]').length;
            }"""
        )
        geom = _run_dom_geometry_probe(page, width_px=1920, height_px=1080)
        return {"seam": seam, "slider_count": slider_count, "geom": geom}

    res = ra.render_web_scene_to_raw_mp4(
        html,
        out_mp4=out_mp4,
        duration_s=1.0,
        width_px=1920,
        height_px=1080,
        fps=15,
        data=resolved_data,
        anchors=anchors_payload,
        workspace_dir=tmp_path,
        gate_c_fn=_inspect_seam_b,
        max_workers=1,
    )

    report = res["gate_c_report"]
    assert report["geom"]["ok"] is True, f"1080p DOM Gate C failed: {report['geom']['errors']}"
    assert report["seam"]["mode"] == "render"
    assert report["seam"]["hasTokens"] is True
    assert report["seam"]["dataValEnd"] == pytest.approx(0.81)
    assert report["seam"]["anchorsScene"] == "scene_08_web"
    assert report["seam"]["widgetId"] == "data_morph_katex"
    assert report["seam"]["hasRenderState"] is True
    assert report["seam"]["hasSetTime"] is True
    assert report["seam"]["hasMountInteractive"] is True
    assert report["seam"]["katexRendered"] is True
    assert report["seam"]["scalarText"] == "0.81"
    assert report["slider_count"] == 1

    # Validate sidecars strictly against Pydantic schemas
    sfx_manifest = SfxEventManifest.model_validate(res["sfx_events"])
    assert sfx_manifest.scene_id == "scene_08_web"
    assert len(sfx_manifest.events) >= 1

    beat_offsets = ActualBeatOffsets.model_validate(res["beat_offsets"])
    assert beat_offsets.scene_id == "scene_08_web"
    assert beat_offsets.has_overrun is False
    assert len(beat_offsets.beats) == 1


# ---------------------------------------------------------------------------
# 6. Smart 4-Worker 2D Sharding vs Single-Worker WebGL2 Guard
# ---------------------------------------------------------------------------


def test_sharding_policy_2d_multiworker_vs_single_worker_webgl2_guard(tmp_path: Path) -> None:
    # Unit checks for WebGL detection and worker count selection
    assert ra.detect_html_uses_webgl("<div data-webgl='true'></div>") is True
    assert ra.detect_html_uses_webgl("<script>new THREE.WebGLRenderer()</script>") is True
    assert ra.detect_html_uses_webgl("<script>c.getContext('webgl2')</script>") is True
    assert ra.detect_html_uses_webgl("<div></div>", template_name="world_3d_orbit") is True
    assert (
        ra.detect_html_uses_webgl(
            "<div data-webgl='false'></div>", template_name="data_morph_katex"
        )
        is False
    )

    # WebGL2 MUST ALWAYS force workers = 1 regardless of duration or CPU count
    assert (
        ra.choose_web_scene_worker_count(
            duration_s=60.0, fps=30, uses_webgl=True, max_workers=4, cpu_count=8
        )
        == 1
    )
    # Short 2D scenes <= 10s stay single-worker
    assert (
        ra.choose_web_scene_worker_count(
            duration_s=10.0, fps=30, uses_webgl=False, max_workers=4, cpu_count=8
        )
        == 1
    )
    # Long 2D scenes > 10s shard up to min(max_workers, cpu_count, total_frames // 90)
    assert (
        ra.choose_web_scene_worker_count(
            duration_s=15.0, fps=30, uses_webgl=False, max_workers=4, cpu_count=4
        )
        == 4
    )
    assert (
        ra.choose_web_scene_worker_count(
            duration_s=12.0, fps=15, uses_webgl=False, max_workers=4, cpu_count=4
        )
        == 2
    )

    # Real E2E multi-worker 2D sharded render (12.0s @ 15fps = 180 frames -> 2 workers!)
    stinger_spec = {
        "act_label": "SHARD TEST",
        "title": "Parallel 2D Frame Sharding",
        "subtitle": "Lossless concat across worker shards",
        "duration_s": 12.0,
    }
    html_2d = ra.compile_web_scene_template(
        "act_stinger_v2", stinger_spec, width_px=426, height_px=240
    )
    sharded_mp4 = tmp_path / "sharded_2d.mp4"
    res_2d = ra.render_web_scene_to_raw_mp4(
        html_2d,
        out_mp4=sharded_mp4,
        duration_s=12.0,
        width_px=426,
        height_px=240,
        fps=15,
        data=stinger_spec,
        max_workers=4,
    )
    assert res_2d["uses_webgl"] is False
    assert res_2d["workers_used"] >= 2
    assert res_2d["frame_count"] == 180
    assert sharded_mp4.is_file()
    info = _ffprobe_json(sharded_mp4)
    vs = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert int(vs["nb_frames"]) == 180
    assert vs["codec_name"] == "h264"
    assert vs["pix_fmt"] == "yuv420p"
    assert vs.get("color_space") == "bt709"
    assert vs.get("time_base") == "1/30000"
    assert res_2d["sfx_events"] is not None
    assert res_2d["beat_offsets"] is not None

    # Real E2E WebGL2 single-worker guard (> 10s duration STILL forces workers_used == 1!)
    orbit_spec = {
        "title": "WebGL2 Single-Worker Guard",
        "duration_s": 12.0,
    }
    html_gl = ra.compile_web_scene_template(
        "world_3d_orbit", orbit_spec, width_px=426, height_px=240
    )
    gl_mp4 = tmp_path / "webgl_1w.mp4"
    res_gl = ra.render_web_scene_to_raw_mp4(
        html_gl,
        out_mp4=gl_mp4,
        duration_s=12.0,
        width_px=426,
        height_px=240,
        fps=1,
        data=orbit_spec,
        max_workers=4,
    )
    assert res_gl["uses_webgl"] is True
    assert res_gl["workers_used"] == 1
    assert res_gl["frame_count"] == 12
    assert gl_mp4.is_file()


# ---------------------------------------------------------------------------
# 7. All 6 Tier-A `templates/web_scenes/*.html` Static Hygiene + Smoke Renders
# ---------------------------------------------------------------------------


def test_all_six_tier_a_web_scene_templates_static_hygiene_and_smoke_renders(
    tmp_path: Path,
) -> None:
    web_dir = ra.resolve_web_scenes_dir()
    expected_files = (
        "_base_web_scene.html",
        "world_3d_orbit.html",
        "data_morph_katex.html",
        "terminal_notebook_replay.html",
        "trace_stream_panel.html",
        "act_stinger_v2.html",
    )
    allowed_hexes = ctl_tokens.all_token_hex_colors(include_all_themes=True)
    assert len(allowed_hexes) >= 30
    ext_url_re = re.compile(r"""https?://[^\s'"`<>)]+""", re.IGNORECASE)
    hex_re = re.compile(r"#[0-9A-Fa-f]{6}\b")

    # 1. Static WCTL001-WCTL008 compliance across all 6 templates
    for fname in expected_files:
        fpath = web_dir / fname
        assert fpath.is_file(), f"Missing Tier-A WebScene template: {fname}"
        src = fpath.read_text(encoding="utf-8")

        # WCTL001: zero non-deterministic RNG / wall-clock APIs
        for banned in (
            "Math.random(",
            "Date.now(",
            "new Date(",
            "performance.now(",
            "getRandomValues(",
        ):
            assert banned not in src, f"{fname} contains banned non-deterministic call {banned}"

        # WCTL002: zero external URLs outside https://ctl.local/ and W3C SVG namespace
        for url in ext_url_re.findall(src):
            assert url.startswith("https://ctl.local/") or url == "http://www.w3.org/2000/svg", (
                f"{fname} contains disallowed external URL: {url}"
            )

        # WCTL003: zero CSS/JS wall-clock animations
        for banned_anim in (
            "requestAnimationFrame",
            "setInterval",
            "setTimeout",
            "@keyframes",
            "animation:",
            "transition:",
            "d3.transition(",
        ):
            assert banned_anim not in src, (
                f"{fname} contains banned wall-clock construct {banned_anim}"
            )

        # WCTL004: defines __ctlSetTime (and base links tokens.css + #scene-root + --ctl-bg-canvas)
        assert "__ctlSetTime" in src, f"{fname} must define window.__ctlSetTime"
        if fname == "_base_web_scene.html":
            assert "#scene-root" in src
            assert "https://ctl.local/tokens.css" in src
            assert "--ctl-bg-canvas" in src
        else:
            assert "_base_web_scene.html" in src

        # WCTL005: 100% tokenized across all 3 V6 themes (zero hardcoded raw #RRGGBB literals)
        raw_hexes = hex_re.findall(src)
        assert raw_hexes == [], (
            f"{fname} contains hardcoded raw hexes instead of CSS vars: {raw_hexes}"
        )

        # WCTL008: zero alpha:true WebGLRenderer or UnrealBloomPass
        assert "UnrealBloomPass" not in src
        assert not re.search(r"alpha\s*:\s*true", src)

    # Verify legacy V4 templates remain intact
    motion_dir = ra.resolve_templates_dir() / "motion"
    assert (motion_dir / "act_stinger.html").is_file()
    assert (motion_dir / "animated_code_diff.html").is_file()

    # 2. Smoke-render all 5 concrete archetypes (15 frames @ 480p15) + 1080p DOM Gate C audit
    smoke_cases: list[tuple[str, dict[str, Any]]] = [
        (
            "world_3d_orbit",
            {
                "title": "District Spatial Orbit",
                "kicker": "ISOMETRIC VIEW",
                "scene_mode": "district",
                "duration_s": 1.0,
            },
        ),
        (
            "world_3d_orbit",
            {
                "title": "Sensitivity Surface",
                "kicker": "PARAMETRIC SURFACE",
                "scene_mode": "surface",
                "surface": {"fn": "cliff", "segments": 18},
                "duration_s": 1.0,
            },
        ),
        (
            "data_morph_katex",
            {
                "title": "Distribution Calibration",
                "duration_s": 1.0,
                "bars": [0.25, 0.60, 0.90, 0.55],
                "value_start": 0.25,
                "value_end": 0.78,
            },
        ),
        (
            "terminal_notebook_replay",
            {
                "title": "Notebook Execution Trace",
                "duration_s": 1.0,
                "code_before": "x = 1",
                "code_after": "x = 2",
                "confusion_matrix": [[12, 2], [1, 15]],
                "kpis": [{"label": "Accuracy", "value": 0.90, "decimals": 2}],
            },
        ),
        (
            "trace_stream_panel",
            {
                "title": "Evaluation Trace Feed",
                "duration_s": 1.0,
                "traces": [
                    {
                        "id": "T14",
                        "status": "SPLIT",
                        "excerpt": "Includes a backyard perk for an investor query.",
                        "clash": "backyard perk",
                        "raters": ["A: PASS", "B: FAIL"],
                        "score": 0.50,
                    },
                    {
                        "id": "T15",
                        "status": "PASS",
                        "excerpt": "Strict single-family filter applied accurately.",
                        "clash": "",
                        "raters": ["A: PASS", "B: PASS"],
                        "score": 0.75,
                    },
                ],
            },
        ),
        (
            "act_stinger_v2",
            {
                "act_label": "ACT 2 · MECHANISM",
                "title": "Measure Agreement Beyond Chance",
                "subtitle": "Full-bleed warm chalkboard opener without double bezel",
                "duration_s": 1.0,
            },
        ),
    ]

    renderer = ra.PlaywrightCardRenderer()
    try:
        for idx, (tpl_name, spec) in enumerate(smoke_cases):
            # Render 15 frames at 854x480 @ 15fps
            html_480 = ra.compile_web_scene_template(tpl_name, spec, width_px=854, height_px=480)
            out_mp4 = tmp_path / f"smoke_{idx}_{tpl_name}.mp4"
            out_kf = tmp_path / f"smoke_{idx}_{tpl_name}_kf.png"
            res = ra.render_web_scene_to_raw_mp4(
                html_480,
                out_mp4=out_mp4,
                duration_s=1.0,
                width_px=854,
                height_px=480,
                fps=15,
                data=ra.resolve_web_scene_data(spec),
                template_name=tpl_name,
                spec=spec,
                out_keyframe_png=out_kf,
                keyframe_t_s=0.65,
                renderer=renderer,
                max_workers=1,
            )
            assert out_mp4.is_file() and out_mp4.stat().st_size > 1000
            assert res["frame_count"] == 15
            assert res["uses_webgl"] is (tpl_name == "world_3d_orbit")
            with Image.open(out_kf) as im:
                assert im.mode == "RGBA"
                assert im.size == (854, 480)
                arr = np.asarray(im)[..., :3].astype(np.float32)
                assert float(arr.std()) > 4.0, f"{tpl_name} rendered blank keyframe"

            # Verify 1080p DOM Gate C geometry + typography floors at t=0.0, 0.5, 0.9
            html_1080 = ra.compile_web_scene_template(tpl_name, spec, width_px=1920, height_px=1080)
            browser = renderer._ensure_browser()
            ctx = browser.new_context(
                viewport={"width": 1920, "height": 1080}, device_scale_factor=1
            )
            page = ctx.new_page()
            tokens_dict = ctl_tokens.load_ctl_tokens()
            page.add_init_script(
                ra._build_seam_b_init_script(
                    mode="render",
                    tokens=tokens_dict,
                    data=ra.resolve_web_scene_data(spec),
                    anchors={"fps": 30, "total_scene_duration_s": 1.0, "cues": {}, "beats": []},
                )
            )
            ra.PlaywrightCardRenderer._install_ctl_virtual_route(
                page, html=html_1080, tokens_dict=tokens_dict
            )
            try:
                page.goto("https://ctl.local/index.html", wait_until="load")
                page.evaluate("() => document.fonts.ready")
                page.evaluate(
                    "async () => { if (window.__ctlReady) await Promise.resolve(window.__ctlReady); }"
                )
                for ts in (0.0, 0.5, 0.9):
                    page.evaluate(
                        "async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", ts
                    )
                    geom = _run_dom_geometry_probe(page, width_px=1920, height_px=1080)
                    assert geom["ok"] is True, (
                        f"1080p DOM Gate C violation on {tpl_name} at t={ts}: {geom['errors']}"
                    )
            finally:
                page.close()
                ctx.close()
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 8. Stateless `generateContent` Batch Routing Matrix & CLI Help Update
# ---------------------------------------------------------------------------


def test_stateless_generate_content_batch_routing_matrix_and_retry_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    # Verify CLI --batch help text reflects V5 generateContent JSONL Batch (zero flex reference)
    parser = ra._build_parser()
    help_text = parser.format_help()
    assert "service_tier='flex'" not in help_text
    assert "generateContent" in help_text

    book_dir = tmp_path / "book_batch"
    ws = book_dir / "ch05_batch"
    ws.mkdir(parents=True)
    _make_fake_book_visual_bible(book_dir)

    now = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)
    save_project_manifest(
        ProjectManifest(
            book_id="test_book",
            chapter_id="ch05_batch",
            chapter_title="Batch Routing Test",
            created_at=now,
            updated_at=now,
            config=ProjectConfig(visual_tier="editorial_standard", saturation_boost=1.04),
            scenes={
                "scene_01_a": SceneManifestEntry(
                    scene_id="scene_01_a",
                    scene_index=1,
                    audio_manifest_path="03_audio/scene_01_a_audio_manifest.json",
                    code_path="04_scenes/scene_01_a/scene.py",
                    status="audio_ready",
                ),
                "scene_02_b": SceneManifestEntry(
                    scene_id="scene_02_b",
                    scene_index=2,
                    audio_manifest_path="03_audio/scene_02_b_audio_manifest.json",
                    code_path="04_scenes/scene_02_b/scene.py",
                    status="audio_ready",
                ),
            },
        ),
        ws / "project.json",
    )

    sb_path = ws / "02_pedagogy" / "director_storyboard.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_text(
        json.dumps(
            {
                "symbol_palette": {},
                "scenes": [
                    {
                        "scene_id": "scene_01_a",
                        "assets": [
                            {
                                "asset_id": "plate_single_1",
                                "producer": "editorial_plate",
                                "width_px": 1280,
                                "dpr": 2,
                                "expected_anchors": ["subject_bounds"],
                                "spec": {"prompt": "Warm chalkboard calibration gate", "layers": 1},
                            },
                            {
                                "asset_id": "plate_multi",
                                "producer": "editorial_plate",
                                "width_px": 1280,
                                "dpr": 2,
                                "expected_anchors": ["subject_bounds"],
                                "spec": {"prompt": "Multi-layer cutaway", "layers": 3},
                            },
                        ],
                    },
                    {
                        "scene_id": "scene_02_b",
                        "assets": [
                            {
                                "asset_id": "icon_single_2",
                                "producer": "icon_emblem",
                                "width_px": 512,
                                "dpr": 2,
                                "expected_anchors": ["subject_bounds"],
                                "spec": {"prompt": "Chalk balance scale icon", "layers": 1},
                            },
                            {
                                "asset_id": "plate_chained",
                                "producer": "editorial_plate",
                                "width_px": 1280,
                                "dpr": 2,
                                "expected_anchors": ["subject_bounds"],
                                "spec": {
                                    "prompt": "Erase stray label from prior turn",
                                    "layers": 1,
                                    "previous_interaction_id": "ix_prev_001",
                                },
                            },
                        ],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    submitted_batches: list[list[dict[str, Any]]] = []
    standard_calls: list[dict[str, Any]] = []

    def _fake_submit_batch(requests: list[dict[str, Any]], **_kwargs: Any) -> dict[str, str]:
        submitted_batches.append(list(requests))
        return {"name": "batches/fake_001", "state": "JOB_STATE_SUCCEEDED"}

    def _fake_poll_batch(
        _job: Any, **_kwargs: Any
    ) -> dict[str, tuple[list[bytes], gemini_qa.CallTelemetry]]:
        tel_2k = gemini_qa.CallTelemetry(
            model_id="gemini-nano-banana-3",
            endpoint="batch_generate_content",
            input_tokens=800,
            cached_input_tokens=0,
            output_tokens=0,
            thought_tokens=1600,
            media_output_tokens=1680,
            cost_usd=0.0318,
            cost_source="usage_metadata",
        )
        tel_1k = gemini_qa.CallTelemetry(
            model_id="gemini-nano-banana-3",
            endpoint="batch_generate_content",
            input_tokens=600,
            cached_input_tokens=0,
            output_tokens=0,
            thought_tokens=1200,
            media_output_tokens=1120,
            cost_usd=0.02175,
            cost_source="usage_metadata",
        )
        return {
            "plate_single_1": ([_make_chalk_png_bytes(transparent=False)], tel_2k),
            "icon_single_2": ([_make_chalk_png_bytes(transparent=True)], tel_1k),
        }

    def _fake_render_standard(**kwargs: Any) -> dict[str, Any]:
        standard_calls.append(dict(kwargs))
        out_png = Path(kwargs["out_png"])
        out_dir = Path(kwargs["out_dir"])
        aid = str(kwargs["asset_id"])
        sh = str(kwargs["spec_hash_short"])
        Image.open(io.BytesIO(_make_chalk_png_bytes(transparent=False))).save(out_png, format="PNG")
        v_qa = out_dir / f"{aid}_{sh}.qa.json"
        s_qa = out_dir / f"{aid}.qa.json"
        v_qa.write_text(json.dumps({"passed": True, "service_tier": "standard"}), encoding="utf-8")
        ra._atomic_link_or_copy(v_qa, s_qa)
        return {
            "canvas_px": {
                "width": 128,
                "height": 96,
                "dpr": 2,
                "physical_width": 256,
                "physical_height": 192,
            },
            "anchors": {"subject_bounds": {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}},
            "routes": {},
            "layers": {},
            "layer_paths": [],
            "qa_json_path": s_qa.resolve().relative_to(ws.resolve()).as_posix(),
            "fallback_used": False,
            "cohesion_score": 4.6,
            "gate_b5_metrics": {"passed": True},
            "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
            "billing": {
                "genmedia_images_generated": 1,
                "genmedia_layers_billed": int(kwargs["spec"].get("layers", 1)),
                "genmedia_vlm_qa_calls": 1,
                "decision_qa_calls": 1,
                "helium_qa_calls": 0,
                "nb3_thought_tokens": 1500,
                "estimated_api_cost_usd": 0.068,
                "actual_api_cost_usd": 0.068,
                "service_tier": "standard",
            },
        }

    def _passing_qa(**_kwargs: Any) -> dict[str, Any]:
        return {
            "ocr": {"has_text": False, "detected_tokens": []},
            "cohesion": {"cohesion_score": 4.7},
            "vlm_qa_calls": 1,
        }

    monkeypatch.setattr(ga, "submit_nb3_batch_job", _fake_submit_batch)
    monkeypatch.setattr(ga, "poll_and_collect_nb3_batch_job", _fake_poll_batch)
    monkeypatch.setattr(ga, "render_genmedia_asset", _fake_render_standard)

    dummy_client = object()
    summary = ra.render_workspace_assets(
        ws,
        scenes_arg="all",
        batch=True,
        genmedia_client=dummy_client,
        qa_fn=_passing_qa,
    )

    # 1. Exactly ONE batch job containing ONLY the 2 stateless single-layer plates
    assert len(submitted_batches) == 1
    batch_keys = [item["key"] for item in submitted_batches[0]]
    assert batch_keys == ["plate_single_1", "icon_single_2"]
    for item in submitted_batches[0]:
        assert "contents" in item["request"]
        assert "generationConfig" in item["request"]
        assert "service_tier" not in item["request"]
        assert "previous_interaction_id" not in item["request"]

    # 2. Multi-layer & chained plates routed directly to Standard Interactions
    std_ids = [c["asset_id"] for c in standard_calls]
    assert std_ids == ["plate_multi", "plate_chained"]

    # 3. Batched plates wrote baked PNG + .qa.json with service_tier == "batch"
    qa1 = json.loads(
        (ws / "04_scenes" / "scene_01_a" / "assets" / "plate_single_1.qa.json").read_text(
            encoding="utf-8"
        )
    )
    assert qa1["passed"] is True
    assert qa1["service_tier"] == "batch"
    assert qa1["billing"]["service_tier"] == "batch"
    assert qa1["billing"]["nb3_thought_tokens"] == 1600
    assert summary["genmedia_batch"]["eligible_count"] == 2
    assert summary["genmedia_batch"]["collected_count"] == 2

    proj = load_project_manifest(ws / "project.json")
    assert proj.telemetry.genmedia_images_generated == 4
    assert proj.telemetry.nb3_thought_tokens == 1600 + 1200 + 1500 + 1500
    assert (
        proj.telemetry.genmedia_actual_usd is not None and proj.telemetry.genmedia_actual_usd > 0.0
    )

    # 4. Re-running hits SHA-256 cache with ZERO additional batch or standard API calls
    ra.render_workspace_assets(
        ws,
        scenes_arg="all",
        batch=True,
        genmedia_client=dummy_client,
        qa_fn=_passing_qa,
    )
    assert len(submitted_batches) == 1
    assert len(standard_calls) == 2

    # 5. OCR failure on a batched plate MUST automatically fall back to Standard Interactions (batch=False)
    def _ocr_fail_qa(**_kwargs: Any) -> dict[str, Any]:
        return {
            "ocr": {"has_text": True, "detected_tokens": ["STRAY_LABEL"]},
            "cohesion": {"cohesion_score": 4.5},
            "vlm_qa_calls": 2,
        }

    ra.render_workspace_assets(
        ws,
        scenes_arg="scene_01_a",
        batch=True,
        force=True,
        genmedia_client=dummy_client,
        qa_fn=_ocr_fail_qa,
    )
    # plate_single_1 went to Batch, failed Gate B.5 OCR, and fell back to Standard Interactions with batch=False!
    retry_calls = [c for c in standard_calls if c["asset_id"] == "plate_single_1"]
    assert len(retry_calls) == 1
    assert retry_calls[0]["batch"] is False


def test_resolve_web_scene_data_preserves_explicit_spec_title_over_experiment_ref(
    tmp_path: Path,
) -> None:
    """Explicit web_scene_spec title/kicker must override experiment_ref metadata (WCTL006 hygiene)."""
    import lint_web_scene
    import schemas

    exp_dir = tmp_path / "02_pedagogy" / "experiments"
    exp_dir.mkdir(parents=True)
    script_path = exp_dir / "ch4_eval_experiment.py"
    script_path.write_text("def run_experiment(ctx):\n    return {}\n", encoding="utf-8")
    base_fields: dict[str, Any] = {
        "schema_version": "1.0",
        "exp_id": "ch4_eval_experiment",
        "title": "Chapter 4 Collaborative Eval: Skew Paradox",
        "hypothesis": "Skew collapses kappa while precision/FPR preserve error direction.",
        "domain": "ai_ml_evals",
        "source_type": "deterministic_python_sim",
        "epistemic_disclosure_required": False,
        "disclosure_note": None,
        "script_path": "02_pedagogy/experiments/ch4_eval_experiment.py",
        "script_sha256": schemas.file_sha256(script_path),
        "seed": 42,
        "prompts_sha256": None,
        "parameters": {"seed": 42},
        "metrics": {"panel_precision_vs_gold": 0.75, "panel_fpr_vs_gold": 0.3333},
        "traces": [],
        "series": {},
        "summary_tables": [],
        "sanity_assertions": [],
        "cost_ledger": {},
        "created_at": "2027-01-01T00:00:00Z",
    }
    base_fields["artifact_sha256"] = schemas.compute_experiment_artifact_sha256(base_fields)
    artifact = schemas.ExperimentArtifact.model_validate(base_fields)
    schemas.save_json_atomic(exp_dir / "ch4_eval_experiment.json", artifact)

    spec = {
        "kicker": "JUDGE EVALUATION HARNESS",
        "title": "Switch from Symmetric Kappa to Precision & FPR",
        "data": {"kpis": [{"label": "Precision", "value": 0.75}]},
    }
    resolved = ra.resolve_web_scene_data(
        spec,
        workspace_dir=tmp_path,
        experiment_ref="ch4_eval_experiment",
    )
    assert resolved["title"] == "Switch from Symmetric Kappa to Precision & FPR"
    assert resolved["kicker"] == "JUDGE EVALUATION HARNESS"
    assert resolved["metrics"]["panel_precision_vs_gold"] == pytest.approx(0.75)
    assert resolved["experiment"]["title"] == "Chapter 4 Collaborative Eval: Skew Paradox"
    assert resolved["kpis"] == [{"label": "Precision", "value": 0.75}]

    compiled_html = ra.compile_web_scene_template(
        "terminal_notebook_replay",
        resolved,
        width_px=1920,
        height_px=1080,
    )
    html_path = tmp_path / "terminal_notebook_replay.html"
    html_path.write_text(compiled_html, encoding="utf-8")
    report = lint_web_scene.lint_web_file(html_path)
    assert report.passed, f"Unexpected lint failures: {report.diagnostics}"
