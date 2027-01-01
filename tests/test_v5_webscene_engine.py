"""Phase 1 Wave 3-A offline E2E suite for WebScene engine, tokens, render_scene dispatch & full-bleed pass-through."""

from __future__ import annotations

import array
import ast
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import wave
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

import assemble
import ctl_tokens
import lecture_kit
import lint_scene
import lint_web_scene
import render_assets as ra
import render_scene as rs
import schemas
from schemas import (
    ActualBeatOffsets,
    DirectorStoryboard,
    ProjectConfig,
    ProjectManifest,
    RenderMeta,
    SceneManifestEntry,
    SfxEventManifest,
    VideoOverlayManifest,
    VideoOverlaySpec,
    load_project_manifest,
    save_json_atomic,
    save_project_manifest,
)


@pytest.fixture(autouse=True)
def _strip_latex_from_path(monkeypatch: pytest.MonkeyPatch) -> None:
    clean_path = os.pathsep.join(
        p
        for p in os.environ.get("PATH", "").split(os.pathsep)
        if p and not (Path(p) / "latex").exists() and not (Path(p) / "pdflatex").exists()
    )
    monkeypatch.setenv("PATH", clean_path)
    monkeypatch.setenv("CTL_PLUGIN_ROOT", str(REPO_ROOT))
    assert shutil.which("latex") is None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_speech_wav_24k(
    out_path: Path,
    *,
    duration_s: float,
    amplitude: float = 0.25,
    base_freq: float = 190.0,
) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sr = 24_000
    nframes = round(duration_s * sr)
    samples = array.array("h")
    peak = int(32767 * amplitude)
    for i in range(nframes):
        t = i / float(sr)
        env = 0.65 + 0.35 * math.sin(2.0 * math.pi * 3.5 * t)
        sig = (
            0.55 * math.sin(2.0 * math.pi * base_freq * t)
            + 0.30 * math.sin(2.0 * math.pi * (base_freq * 2.0) * t)
            + 0.15 * math.sin(2.0 * math.pi * (base_freq * 3.5) * t)
        )
        samples.append(int(max(-32767, min(32767, peak * env * sig))))
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return out_path


def _write_audio_manifest(
    workspace: Path,
    scene_id: str,
    *,
    duration_s: float = 1.2,
    beat_prefix: str = "s01",
    with_wav: bool = False,
) -> Path:
    mid = round(duration_s / 2.0, 4)
    wav1_rel = f"03_audio/{scene_id}/chunk01.wav"
    wav2_rel = f"03_audio/{scene_id}/chunk02.wav"
    if with_wav:
        _make_speech_wav_24k(workspace / wav1_rel, duration_s=max(0.2, mid - 0.1))
        _make_speech_wav_24k(workspace / wav2_rel, duration_s=max(0.2, duration_s - mid - 0.1))

    def _words(text: str, start_s: float, end_s: float) -> list[dict[str, Any]]:
        toks = text.split()
        step = (end_s - start_s) / max(1, len(toks))
        return [
            {
                "word": tok,
                "start_s": round(start_s + idx * step, 4),
                "end_s": round(start_s + (idx + 1) * step, 4),
            }
            for idx, tok in enumerate(toks)
        ]

    def _cap_words(text: str, start_s: float, end_s: float) -> list[dict[str, Any]]:
        toks = text.split()
        step = (end_s - start_s) / max(1, len(toks))
        return [
            {
                "text": tok,
                "start_s": round(start_s + idx * step, 4),
                "end_s": round(start_s + (idx + 1) * step, 4),
            }
            for idx, tok in enumerate(toks)
        ]

    t1 = "Inspect calibration signal."
    t2 = "Verify lossless stream parity."
    manifest = {
        "schema_version": "1.0",
        "scene_id": scene_id,
        "fps": 30,
        "sample_rate": 24000,
        "total_frames": round(duration_s * 30),
        "total_scene_duration_s": duration_s,
        "beats": [
            {
                "beat_id": f"{beat_prefix}_b01",
                "tts_chunk_id": f"{beat_prefix}_chunk_01",
                "audio_file": wav1_rel,
                "timeline_start_s": 0.0,
                "speech_start_s": 0.0,
                "speech_end_s": round(max(0.1, mid - 0.1), 4),
                "visual_hold_s": 0.1,
                "timeline_end_s": mid,
                "spoken_text": t1,
                "caption_text": t1,
                "cues": {"cue_open": 0.15},
                "words": _words(t1, 0.0, max(0.1, mid - 0.1)),
                "caption_words": _cap_words(t1, 0.0, max(0.1, mid - 0.1)),
            },
            {
                "beat_id": f"{beat_prefix}_b02",
                "tts_chunk_id": f"{beat_prefix}_chunk_02",
                "audio_file": wav2_rel,
                "timeline_start_s": mid,
                "speech_start_s": mid,
                "speech_end_s": round(max(mid + 0.1, duration_s - 0.1), 4),
                "visual_hold_s": 0.1,
                "timeline_end_s": duration_s,
                "spoken_text": t2,
                "caption_text": t2,
                "cues": {"cue_lock": round(min(duration_s - 0.1, mid + 0.15), 4)},
                "words": _words(t2, mid, max(mid + 0.1, duration_s - 0.1)),
                "caption_words": _cap_words(t2, mid, max(mid + 0.1, duration_s - 0.1)),
            },
        ],
    }
    out = workspace / "03_audio" / f"{scene_id}_audio_manifest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return out


def _init_project_manifest(
    workspace: Path,
    scene_ids: list[str],
    *,
    config: ProjectConfig | None = None,
    engines: dict[str, str] | None = None,
) -> None:
    now = datetime.now(UTC)
    eng_map = engines or {}
    scenes = {
        sid: SceneManifestEntry(
            scene_id=sid,
            scene_index=idx + 1,
            audio_manifest_path=f"03_audio/{sid}_audio_manifest.json",
            code_path=(
                f"04_scenes/{sid}/scene.html"
                if eng_map.get(sid) == "web"
                else f"04_scenes/{sid}/scene.py"
            ),
            scene_engine="web" if eng_map.get(sid) == "web" else "manim",
        )
        for idx, sid in enumerate(scene_ids)
    }
    manifest = ProjectManifest(
        book_id="test_book",
        chapter_id="ch04_webscene",
        chapter_title="WebScene Engine Verification",
        created_at=now,
        updated_at=now,
        config=config or ProjectConfig(),
        scenes=scenes,
    )
    save_project_manifest(manifest, workspace / "project.json")


def _make_solid_mp4(
    out_mp4: Path,
    rgb: tuple[int, int, int],
    *,
    width: int = 640,
    height: int = 360,
    duration_s: float = 1.6,
    fps: int = 30,
) -> Path:
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    frame_png = out_mp4.with_suffix(".src.png")
    Image.new("RGB", (width, height), rgb).save(frame_png, format="PNG")
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-v",
            "error",
            "-loop",
            "1",
            "-framerate",
            str(fps),
            "-t",
            f"{duration_s:.4f}",
            "-i",
            str(frame_png),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            "10",
            "-vf",
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_range",
            "tv",
            str(out_mp4),
        ],
        check=True,
        capture_output=True,
    )
    return out_mp4


def _extract_frame_rgb(mp4_path: Path, timestamp_s: float) -> np.ndarray:
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    res = subprocess.run(
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-ss",
            f"{max(0.0, timestamp_s):.4f}",
            "-i",
            str(mp4_path),
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    with Image.open(io.BytesIO(res.stdout)) as im:
        return np.asarray(im.convert("RGB"), dtype=np.int16)


def _extract_frame_by_index(mp4_path: Path, frame_idx: int) -> np.ndarray:
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    res = subprocess.run(
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-i",
            str(mp4_path),
            "-vf",
            f"select=eq(n\\,{int(frame_idx)})",
            "-fps_mode",
            "passthrough",
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    with Image.open(io.BytesIO(res.stdout)) as im:
        return np.asarray(im.convert("RGB"), dtype=np.int16)


# ---------------------------------------------------------------------------
# 1. Single-Source Token Parity, Pure-MIT Vendor Integrity & Stdlib Hook Guard
# ---------------------------------------------------------------------------


def test_ctl_tokens_hex_parity_across_python_schemas_base_card_and_css() -> None:
    css_var_re = re.compile(r"(--[a-z0-9-]+)\s*:\s*(#[0-9A-Fa-f]{6})\s*;")
    base_card_html = (
        REPO_ROOT / "skills" / "chapter-to-lecture" / "templates" / "_base_card.html"
    ).read_text(encoding="utf-8")

    # Explicit negative rejection: permanently removed obsidian preset must fail fast!
    with pytest.raises(ctl_tokens.ObsidianThemeRemovedError):
        ctl_tokens.load_theme_dict("obsidian_isometric_minimal")

    # _base_card.html delegates theme colors dynamically to compiled {{ tokens_css | safe }}
    assert "{{ tokens_css | safe }}" in base_card_html
    for alias_decl in (
        "--bg-canvas: var(--ctl-bg-canvas);",
        "--bg-card: var(--ctl-surface);",
        "--bg-elevated: var(--ctl-surface-elevated);",
        "--bg-code: var(--ctl-surface-code);",
        "--border: var(--ctl-border);",
        "--text: var(--ctl-text-primary);",
        "--muted: var(--ctl-text-muted);",
    ):
        assert alias_decl in base_card_html, f"_base_card.html missing dynamic alias {alias_decl}"

    # Verify 1:1 token parity across ALL 3 locked V6 themes!
    try:
        for theme_id in ctl_tokens.VALID_THEME_IDS:
            theme = ctl_tokens.load_theme_dict(theme_id)
            tokens = ctl_tokens.compile_tokens_dict(theme)
            surfaces = tokens["surfaces"]
            accents = tokens["accents"]
            palette = tokens["palette"]

            # Zero legacy obsidian_* keys anywhere in compiled tokens or CSS
            assert not any("obsidian" in k.lower() for k in surfaces)
            assert not any("obsidian" in k.lower() for k in palette)
            assert not any("obsidian" in k.lower() for k in accents)
            assert not hasattr(lecture_kit, "OBSIDIAN_DIM_BG")

            # 1. Parity with live lecture_kit.apply_theme(theme_id) -> _C namespace
            lecture_kit.apply_theme(theme_id)
            surface_to_lk = {
                "canvas_bg": lecture_kit._C.CANVAS_BG,
                "canvas_center": lecture_kit._C.CANVAS_CENTER,
                "canvas_edge": lecture_kit._C.CANVAS_EDGE,
                "surface": lecture_kit._C.SURFACE,
                "surface_elevated": lecture_kit._C.SURFACE_ELEVATED,
                "surface_code": lecture_kit._C.SURFACE_CODE,
                "scrim": lecture_kit._C.SCRIM_BG,
                "card_bg": lecture_kit._C.CARD_BG,
                "card_bg_elevated": lecture_kit._C.CARD_BG_ELEVATED,
                "card_border": lecture_kit._C.CARD_BORDER,
                "dark_ink": lecture_kit._C.DARK_INK,
            }
            for key, lk_hex in surface_to_lk.items():
                assert surfaces[key].upper() == lk_hex.upper(), (
                    f"[{theme_id}] Surface {key} drifted from lecture_kit._C"
                )

            lk_palette_keys = (
                "BLUE",
                "YELLOW",
                "TEAL",
                "GREEN",
                "RED",
                "ORANGE",
                "GOLD",
                "PURPLE",
                "PINK",
                "WHITE",
                "GREY_A",
                "GREY_B",
                "GREY_C",
                "GREY_D",
                "GREY_E",
            )
            for key in lk_palette_keys:
                assert palette[key].upper() == getattr(lecture_kit._C, key).upper(), (
                    f"[{theme_id}] Palette {key} drifted from lecture_kit._C"
                )

            # 2. Parity with schemas.canonical_theme_palette & default_visual_bible_palette
            canonical_pal = schemas.canonical_theme_palette(theme_id)
            schema_canonical_map = {
                "CANVAS_BG": surfaces["canvas_bg"],
                "DARK_INK": surfaces["dark_ink"],
                "SURFACE": surfaces["surface"],
                "SURFACE_ELEVATED": surfaces["surface_elevated"],
                "SURFACE_CODE": surfaces["surface_code"],
                "CARD_BG": surfaces["card_bg"],
                "CARD_BG_ELEVATED": surfaces["card_bg_elevated"],
                "CARD_BORDER": surfaces["card_border"],
                "BLUE": palette["BLUE"],
                "YELLOW": palette["YELLOW"],
                "TEAL": palette["TEAL"],
                "GREEN": palette["GREEN"],
                "RED": palette["RED"],
                "ORANGE": palette["ORANGE"],
                "PURPLE": palette["PURPLE"],
                "WHITE": palette["WHITE"],
                "GREY_B": palette["GREY_B"],
                "GREY_D": palette["GREY_D"],
            }
            for key, expected_hex in schema_canonical_map.items():
                assert canonical_pal[key].upper() == expected_hex.upper(), (
                    f"[{theme_id}] canonical_theme_palette[{key}] drifted"
                )

            vb_pal = schemas.default_visual_bible_palette(theme_id)
            vb_map = {
                "canvas_bg": surfaces["canvas_bg"],
                "surface": surfaces["surface"],
                "surface_elevated": surfaces["surface_elevated"],
                "border": surfaces["border"],
                "text_primary": surfaces["text_primary"],
                "primary": accents["primary"],
                "secondary": accents["secondary"],
                "positive": accents["positive"],
                "warning_ink": accents["warning_ink"],
                "warning_fill": accents["warning_fill"],
                "negative": accents["negative"],
                "tertiary": accents["tertiary"],
            }
            for key, expected_hex in vb_map.items():
                assert vb_pal[key].upper() == expected_hex.upper(), (
                    f"[{theme_id}] default_visual_bible_palette[{key}] drifted"
                )

            # 3. Parity with compiled ctl_tokens.render_css_variables(theme)
            tokens_css = ctl_tokens.render_css_variables(theme)
            assert "obsidian" not in tokens_css.lower()
            rendered_vars = {
                m.group(1): m.group(2).upper() for m in css_var_re.finditer(tokens_css)
            }
            assert "--ctl-bg-void" not in rendered_vars
            assert rendered_vars["--ctl-bg-canvas"] == surfaces["canvas_bg"].upper()
            assert rendered_vars["--ctl-bg-center"] == surfaces["canvas_center"].upper()
            assert rendered_vars["--ctl-bg-edge"] == surfaces["canvas_edge"].upper()
            assert rendered_vars["--ctl-surface"] == surfaces["surface"].upper()
            assert rendered_vars["--ctl-surface-elevated"] == surfaces["surface_elevated"].upper()
            assert rendered_vars["--ctl-surface-code"] == surfaces["surface_code"].upper()
            assert rendered_vars["--ctl-border"] == surfaces["border"].upper()
            assert rendered_vars["--ctl-card-bg"] == surfaces["card_bg"].upper()
            assert rendered_vars["--ctl-text-primary"] == palette["TEXT_PRIMARY"].upper()
            assert rendered_vars["--ctl-text-muted"] == palette["TEXT_MUTED"].upper()
            assert rendered_vars["--ctl-accent-primary"] == accents["primary"].upper()
            assert rendered_vars["--ctl-accent-secondary"] == accents["secondary"].upper()
            assert rendered_vars["--ctl-accent-positive"] == accents["positive"].upper()
            assert rendered_vars["--ctl-accent-warning"] == accents["warning_ink"].upper()
            assert rendered_vars["--ctl-accent-warning-fill"] == accents["warning_fill"].upper()
            assert rendered_vars["--ctl-accent-negative"] == accents["negative"].upper()
            assert rendered_vars["--ctl-accent-tertiary"] == accents["tertiary"].upper()
            for key, val in palette.items():
                css_key = f"--ctl-{key.lower().replace('_', '-')}"
                assert rendered_vars[css_key] == val.upper()

            # 4. Caption safe-zone 1080p parity with Manim SAFE_FRAME.y_min = -2.85
            expected_cap_y = round(((4.0 - (-2.85)) / 8.0) * 1080)
            assert tokens["safe_zones_1080p"]["caption_safe_y_px"] == 925
            assert tokens["safe_zones_1080p"]["caption_safe_y_px"] == expected_cap_y
    finally:
        lecture_kit.apply_theme(ctl_tokens.DEFAULT_THEME_ID)


def test_vendor_manifest_sha256_mit_isc_only_zero_gsap_and_size_cap() -> None:
    ok, issues, stats = ctl_tokens.verify_vendor_manifest()
    assert ok is True, f"Vendor manifest verification failed: {issues}"
    assert issues == []
    assert stats["library_count"] >= 7
    assert stats["total_bytes"] <= ctl_tokens.MAX_VENDOR_PACK_BYTES

    manifest = ctl_tokens.load_vendor_manifest()
    for lib in manifest["libraries"]:
        assert lib["license"] in {"MIT", "ISC"}
        assert "gsap" not in str(lib.get("id", "")).lower()
        assert "gsap" not in str(lib.get("package", "")).lower()

    for entry in manifest["files"]:
        assert entry["license"] in {"MIT", "ISC"}
        assert "gsap" not in str(entry["path"]).lower()

    vendor_dir = ctl_tokens.resolve_vendor_dir()
    for p in vendor_dir.rglob("*"):
        if p.is_file():
            assert "gsap" not in p.as_posix().lower()

    # Canonical digests are valid sha256:<64hex>
    for digest in (
        ctl_tokens.tokens_sha256(),
        ctl_tokens.vendor_sha256(),
        ctl_tokens.web_kit_sha256(),
    ):
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest)


def test_lint_web_scene_top_level_imports_are_100_percent_stdlib(tmp_path: Path) -> None:
    src_path = SCRIPTS_DIR / "lint_web_scene.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"), filename=str(src_path))
    stdlib = sys.stdlib_module_names

    top_level_modules: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_level_modules.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_level_modules.add(node.module.split(".", 1)[0])

    non_stdlib = sorted(m for m in top_level_modules if m not in stdlib)
    assert non_stdlib == [], f"lint_web_scene.py has non-stdlib top-level imports: {non_stdlib}"

    # Verify lint_scene.py --hook dispatches cleanly to lint_web_scene on scene.html
    scene_html = tmp_path / "04_scenes" / "scene_01_hook" / "scene.html"
    scene_html.parent.mkdir(parents=True)
    scene_html.write_text(
        """<!DOCTYPE html>
<html><head><link rel="stylesheet" href="https://ctl.local/tokens.css"></head>
<body><div id="scene-root"></div>
<script>window.__ctlSetTime = (t) => Math.random();</script>
</body></html>""",
        encoding="utf-8",
    )
    hook_out = lint_scene.handle_hook_payload(
        {"toolCall": {"args": {"TargetFile": str(scene_html)}}}
    )
    assert list(hook_out.keys()) == ["overwriteResult"]
    assert "WCTL001" in hook_out["overwriteResult"]

    # Clean scene.html returns {}
    scene_html.write_text(
        """<!DOCTYPE html>
<html><head><link rel="stylesheet" href="https://ctl.local/tokens.css"></head>
<body><div id="scene-root"></div>
<script>window.__ctlSetTime = (t) => true;</script>
</body></html>""",
        encoding="utf-8",
    )
    assert (
        lint_scene.handle_hook_payload({"toolCall": {"args": {"TargetFile": str(scene_html)}}})
        == {}
    )


# ---------------------------------------------------------------------------
# 2. Virtual https://ctl.local/** Route, Card Alpha, Async Tick & Sharding
# ---------------------------------------------------------------------------


def test_ctl_virtual_route_esm_three_blocks_external_and_preserves_render_card_alpha(
    tmp_path: Path,
) -> None:
    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()
        context = browser.new_context(viewport={"width": 640, "height": 360}, device_scale_factor=1)
        page = context.new_page()
        esm_html = """<!DOCTYPE html>
<html>
<head><link rel="stylesheet" href="https://ctl.local/tokens.css" /></head>
<body style="background: var(--ctl-bg-canvas);">
  <div id="scene-root"></div>
  <script type="module">
    import * as THREE from 'https://ctl.local/vendor/three/three.module.js';
    window.__threeLoaded = Boolean(THREE && typeof THREE.Vector3 === 'function');
    try {
      await fetch('https://example.com/should-be-blocked.json');
      window.__externalBlocked = false;
    } catch (e) {
      window.__externalBlocked = true;
    }
    window.__ctlSetTime = () => true;
    window.__esmDone = true;
  </script>
</body>
</html>"""
        ra.PlaywrightCardRenderer._install_ctl_virtual_route(page, html=esm_html)
        try:
            page.goto("https://ctl.local/index.html", wait_until="load")
            page.wait_for_function("() => window.__esmDone === true", timeout=10_000)
            assert page.evaluate("() => window.__threeLoaded") is True
            assert page.evaluate("() => window.__externalBlocked") is True
        finally:
            page.close()
            context.close()

        # Verify legacy render_card() retains transparent (0, 0) rounded-corner alpha == 0
        assets_dir = tmp_path / "assets"
        rec, _anc, _cached = ra.compile_asset(
            {
                "asset_id": "alpha_check_card",
                "producer": "html_card",
                "template": "code_card",
                "width_px": 720,
                "dpr": 2,
                "expected_anchors": [],
                "spec": {
                    "title": "Alpha Corner Check",
                    "language": "python",
                    "code": "x = 1 + 1\n",
                },
            },
            assets_dir=assets_dir,
            workspace_dir=tmp_path,
            card_renderer=renderer,
        )
        png_path = assets_dir / f"{rec.asset_id}.png"
        with Image.open(png_path) as im:
            assert im.mode == "RGBA"
            assert im.getpixel((0, 0))[3] == 0
    finally:
        renderer.close()


def test_async_xterm_settle_seam_b_widget_and_sharding_policy(tmp_path: Path) -> None:
    # 1. Sharding policy: WebGL forces 1 worker; 2D > 10s shards up to max_workers
    assert ra.choose_web_scene_worker_count(duration_s=30.0, fps=30, uses_webgl=True) == 1
    assert (
        ra.choose_web_scene_worker_count(
            duration_s=20.0, fps=30, uses_webgl=False, max_workers=4, cpu_count=4
        )
        == 4
    )
    assert (
        ra.choose_web_scene_worker_count(
            duration_s=8.0, fps=30, uses_webgl=False, max_workers=4, cpu_count=4
        )
        == 1
    )
    assert ra.detect_html_uses_webgl("<canvas></canvas>", template_name="world_3d_orbit") is True
    assert ra.detect_html_uses_webgl("<div></div>", template_name="data_morph_katex") is False

    # 2. All 6 templates exist under templates/web_scenes/
    ws_dir = ra.resolve_web_scenes_dir()
    expected_templates = {
        "_base_web_scene.html",
        "act_stinger_v2.html",
        "data_morph_katex.html",
        "terminal_notebook_replay.html",
        "trace_stream_panel.html",
        "world_3d_orbit.html",
    }
    assert expected_templates.issubset({p.name for p in ws_dir.glob("*.html")})

    # 3. Smoke-render all 5 concrete archetypes (15f @ 480p15) + verify async xterm & Seam B widget
    renderer = ra.PlaywrightCardRenderer()
    try:
        for tpl in (
            "act_stinger_v2",
            "data_morph_katex",
            "terminal_notebook_replay",
            "trace_stream_panel",
            "world_3d_orbit",
        ):
            html = ra.compile_web_scene_template(
                tpl,
                {"title": f"Smoke {tpl}", "duration_s": 1.0},
                width_px=854,
                height_px=480,
            )
            lint_rep = lint_web_scene.lint_web_source(html, path=f"{tpl}.html")
            assert lint_rep.passed is True, lint_rep.to_dict()

            out_mp4 = tmp_path / f"{tpl}.mp4"
            res = ra.render_web_scene_to_raw_mp4(
                html,
                out_mp4=out_mp4,
                duration_s=1.0,
                width_px=854,
                height_px=480,
                fps=15,
                template_name=tpl,
                max_workers=1,
                renderer=renderer,
            )
            assert out_mp4.is_file() and out_mp4.stat().st_size > 0
            assert res["frame_count"] == 15
            if tpl == "world_3d_orbit":
                assert res["uses_webgl"] is True
                assert res["workers_used"] == 1

        # Verify Seam B globals & window.__ctlWidget contract on data_morph_katex
        dm_html = ra.compile_web_scene_template(
            "data_morph_katex",
            {"title": "Seam B Widget", "duration_s": 2.0},
            width_px=1920,
            height_px=1080,
        )
        browser = renderer._ensure_browser()
        ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        page = ctx.new_page()
        page.add_init_script(
            ra._build_seam_b_init_script(
                mode="render",
                tokens=ctl_tokens.load_ctl_tokens(),
                data={"scalar_value": 0.82, "title": "Injected Seam B"},
                anchors={"scene_id": "scene_01_seam", "fps": 30, "total_scene_duration_s": 2.0},
            )
        )
        ra.PlaywrightCardRenderer._install_ctl_virtual_route(page, html=dm_html)
        try:
            page.goto("https://ctl.local/index.html", wait_until="load")
            page.evaluate("() => document.fonts.ready")
            page.evaluate("async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }", 1.0)
            widget_info = page.evaluate(
                """() => ({
                    mode: window.__ctlMode,
                    dataTitle: window.__ctlData && window.__ctlData.title,
                    anchorScene: window.__ctlAnchors && window.__ctlAnchors.scene_id,
                    hasWidget: Boolean(window.__ctlWidget && typeof window.__ctlWidget.setTime === 'function'),
                    hasRenderState: Boolean(window.__ctlWidget && typeof window.__ctlWidget.renderState === 'function'),
                    hasMountInteractive: Boolean(window.__ctlWidget && typeof window.__ctlWidget.mountInteractive === 'function'),
                    sfx: typeof window.__ctlCollectSfx === 'function' ? window.__ctlCollectSfx() : null,
                })"""
            )
            assert widget_info["mode"] == "render"
            assert widget_info["dataTitle"] == "Injected Seam B"
            assert widget_info["anchorScene"] == "scene_01_seam"
            assert widget_info["hasWidget"] is True
            assert widget_info["hasRenderState"] is True
            assert widget_info["hasMountInteractive"] is True
            assert isinstance(widget_info["sfx"], dict)
        finally:
            page.close()
            ctx.close()
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 3. DOM Gate C: Catches Overlap / Overflow / Caption Intrusion & Verifies Determinism
# ---------------------------------------------------------------------------


def test_dom_gate_c_catches_injected_defects_and_passes_clean_determinism() -> None:
    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()

        # Clean 1080p scene -> passes DOM Gate C with max_pixel_diff <= 2
        clean_html = ra.compile_web_scene_template(
            "act_stinger_v2",
            {"act_label": "ACT I", "title": "Deterministic Motion", "duration_s": 1.2},
            width_px=1920,
            height_px=1080,
        )
        ctx_ok = browser.new_context(
            viewport={"width": 1920, "height": 1080}, device_scale_factor=1
        )
        p_ok = ctx_ok.new_page()
        ra.PlaywrightCardRenderer._install_ctl_virtual_route(p_ok, html=clean_html)
        try:
            p_ok.goto("https://ctl.local/index.html", wait_until="load")
            p_ok.evaluate("() => document.fonts.ready")
            rep_ok = lint_web_scene.run_dom_gate_c(
                p_ok,
                cues={"c1": 0.2},
                duration_s=1.2,
                width_px=1920,
                height_px=1080,
                scene_id="scene_01_clean",
            )
            assert rep_ok["passed"] is True, rep_ok
            assert rep_ok["checks"]["determinism"]["passed"] is True
            assert rep_ok["checks"]["determinism"]["p99_9_diff"] <= 2
            assert rep_ok["checks"]["determinism"]["mean_diff"] <= 0.15
        finally:
            p_ok.close()
            ctx_ok.close()

        # Injected defect scene: pairwise overlap + caption intrusion (>925px) + scroll overflow
        bad_html = """<!DOCTYPE html>
<html>
<head>
  <link rel="stylesheet" href="https://ctl.local/tokens.css" />
  <style>
    html, body { margin: 0; padding: 0; width: 1920px; height: 1080px; background: var(--ctl-bg-canvas); }
    #scene-root { position: relative; width: 1920px; height: 1080px; overflow: auto; }
    .box-a { position: absolute; left: 100px; top: 100px; width: 400px; height: 120px; background: var(--ctl-card-bg); }
    .box-b { position: absolute; left: 150px; top: 120px; width: 400px; height: 120px; background: var(--ctl-card-bg); }
    .cap-intruder { position: absolute; left: 100px; top: 960px; width: 500px; height: 60px; font-size: 28px; color: var(--ctl-text-primary); }
    .wide-overflow { position: absolute; left: 1900px; top: 200px; width: 300px; height: 40px; }
  </style>
</head>
<body>
  <div id="scene-root">
    <div class="box-a" data-no-overlap="true" data-anchor="a">Box A</div>
    <div class="box-b" data-no-overlap="true" data-anchor="b">Box B</div>
    <h2 class="cap-intruder" data-hud="true">Caption Intruder</h2>
    <div class="wide-overflow">Overflow</div>
  </div>
  <script>window.__ctlSetTime = (t) => true;</script>
</body>
</html>"""
        ctx_bad = browser.new_context(
            viewport={"width": 1920, "height": 1080}, device_scale_factor=1
        )
        p_bad = ctx_bad.new_page()
        ra.PlaywrightCardRenderer._install_ctl_virtual_route(p_bad, html=bad_html)
        try:
            p_bad.goto("https://ctl.local/index.html", wait_until="load")
            rep_bad = lint_web_scene.run_dom_gate_c(
                p_bad,
                cues={},
                duration_s=1.0,
                width_px=1920,
                height_px=1080,
                scene_id="scene_02_bad",
            )
            assert rep_bad["passed"] is False
            err_kinds = {e["kind"] for e in rep_bad["errors"]}
            assert "DOM_OVERLAP" in err_kinds
            assert "CAPTION_ZONE_INTRUSION" in err_kinds
            assert "DOM_OVERFLOW" in err_kinds
        finally:
            p_bad.close()
            ctx_bad.close()
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 4. render_scene.py Engine Resolution, Prebuild & Tier-A / Tier-B Dispatch
# ---------------------------------------------------------------------------


def test_resolve_scene_engine_and_prebuild_missing_assets_for_web_scenes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Storyboard explicit scene_engine wins over disk files
    sb_path = tmp_path / "02_pedagogy" / "director_storyboard.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_text(
        json.dumps(
            {
                "symbol_palette": {},
                "scenes": [
                    {
                        "scene_id": "scene_01_sb_web",
                        "scene_engine": "web",
                        "web_scene_template": "act_stinger_v2",
                        "assets": [
                            {
                                "asset_id": "plate_tiera",
                                "producer": "mpl_chart",
                                "width_px": 450,
                                "dpr": 2,
                                "expected_anchors": ["plot_area"],
                                "spec": {
                                    "chart_type": "heatmap",
                                    "height_px": 300,
                                    "values": [[0.2, 0.8], [0.7, 0.3]],
                                },
                            }
                        ],
                    },
                    {
                        "scene_id": "scene_02_sb_manim",
                        "scene_engine": "manim",
                        "assets": [
                            {
                                "asset_id": "plate_manim_missing",
                                "producer": "mpl_chart",
                                "width_px": 450,
                                "dpr": 2,
                                "expected_anchors": ["plot_area"],
                                "spec": {
                                    "chart_type": "heatmap",
                                    "height_px": 300,
                                    "values": [[0.1, 0.9], [0.8, 0.2]],
                                },
                            }
                        ],
                    },
                    {
                        "scene_id": "scene_03_tierb_fallback",
                        "assets": [
                            {
                                "asset_id": "plate_tierb",
                                "producer": "mpl_chart",
                                "width_px": 450,
                                "dpr": 2,
                                "expected_anchors": ["plot_area"],
                                "spec": {
                                    "chart_type": "heatmap",
                                    "height_px": 300,
                                    "values": [[0.3, 0.7], [0.6, 0.4]],
                                },
                            }
                        ],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    # scene_03_tierb_fallback has ONLY scene.html (no scene.py) -> fallback to "web"
    s3_dir = tmp_path / "04_scenes" / "scene_03_tierb_fallback"
    s3_dir.mkdir(parents=True)
    (s3_dir / "scene.html").write_text("<html></html>", encoding="utf-8")

    # scene_04_both has BOTH scene.py and scene.html and is not in storyboard -> "manim"
    s4_dir = tmp_path / "04_scenes" / "scene_04_both"
    s4_dir.mkdir(parents=True)
    (s4_dir / "scene.py").write_text("", encoding="utf-8")
    (s4_dir / "scene.html").write_text("", encoding="utf-8")

    # scene_05_neither has neither -> "manim"
    assert rs._resolve_scene_engine(tmp_path, "scene_01_sb_web") == "web"
    assert rs._resolve_scene_engine(tmp_path, "scene_02_sb_manim") == "manim"
    assert rs._resolve_scene_engine(tmp_path, "scene_03_tierb_fallback") == "web"
    assert rs._resolve_scene_engine(tmp_path, "scene_04_both") == "manim"
    assert rs._resolve_scene_engine(tmp_path, "scene_05_neither") == "manim"

    # 2. _prebuild_missing_scene_assets builds assets for BOTH Tier-A & Tier-B WebScenes without scene.py!
    for sid in ("scene_01_sb_web", "scene_02_sb_manim", "scene_03_tierb_fallback"):
        _write_audio_manifest(tmp_path, sid, duration_s=1.0)

    captured: list[str] = []

    def _spy_render_ws(workspace: Path, **kwargs: object) -> dict[str, object]:
        captured.append(str(kwargs.get("scenes_arg", "")))
        return {"ok": True}

    monkeypatch.setattr(ra, "render_workspace_assets", _spy_render_ws)
    built = rs._prebuild_missing_scene_assets(
        tmp_path, ["scene_01_sb_web", "scene_02_sb_manim", "scene_03_tierb_fallback"]
    )
    assert built == ["scene_01_sb_web", "scene_03_tierb_fallback"]
    assert captured == ["scene_01_sb_web,scene_03_tierb_fallback"]

    # 3. _discover_workspace_scene_ids fallback recognizes scene.html without storyboard
    sb_path.unlink()
    discovered = rs._discover_workspace_scene_ids(tmp_path)
    assert discovered == ["scene_03_tierb_fallback", "scene_04_both"]


def test_render_scene_web_tier_a_with_experiment_ref_sidecars_and_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_id = "scene_01_web_tiera"
    _init_project_manifest(
        tmp_path,
        [scene_id],
        config=ProjectConfig(saturation_boost=1.35, enable_web_gate_c=True),
    )
    _write_audio_manifest(tmp_path, scene_id, duration_s=1.2)

    exp_path = tmp_path / "experiments" / "sim_01.json"
    exp_path.parent.mkdir(parents=True, exist_ok=True)
    exp_path.write_text(
        json.dumps(
            {
                "title": "Experiment Driven Stinger",
                "subtitle": "Loaded cleanly from experiment_ref JSON",
            }
        ),
        encoding="utf-8",
    )

    sb_path = tmp_path / "02_pedagogy" / "director_storyboard.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_text(
        json.dumps(
            {
                "symbol_palette": {},
                "scenes": [
                    {
                        "scene_id": scene_id,
                        "scene_engine": "web",
                        "web_scene_template": "act_stinger_v2",
                        "experiment_ref": "experiments/sim_01.json",
                        "web_scene_spec": {
                            "act_label": "ACT II",
                            "accent_hex": "#93D2EC",
                        },
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # 1. First render (draft 480p15)
    summary1 = rs.render_scenes_batch(tmp_path, scenes_arg=scene_id, quality="draft", workers=1)
    assert summary1["ok"] is True, summary1
    res1 = summary1["results"][0]
    assert res1["cached"] is False
    assert res1["scene_engine"] == "web"

    scene_dir = tmp_path / "04_scenes" / scene_id
    built_html = scene_dir / ".web_build" / "index.html"
    assert built_html.is_file()
    assert "Experiment Driven Stinger" in built_html.read_text(encoding="utf-8")

    mp4_path = scene_dir / "draft_480p15.mp4"
    assert mp4_path.is_file()
    probed = rs.probe_video_stream(mp4_path)
    assert probed.codec == "h264"
    assert probed.profile == "High"
    assert (probed.width, probed.height) == (854, 480)
    assert probed.fps == 15.0
    assert probed.pix_fmt == "yuv420p"
    assert probed.video_track_timescale == 15000
    assert probed.color_space == "bt709"
    assert probed.has_audio is False

    meta = RenderMeta.model_validate_json((scene_dir / "render_meta.json").read_text("utf-8"))
    assert meta.quality == "draft_480p15"
    assert meta.color_graded is True
    assert meta.saturation == 1.0  # Untouched 1.00x (NOT Manim 1.35x!)
    assert meta.geometry_passed is True
    assert meta.geometry_error_count == 0
    assert meta.has_timing_overrun is False
    assert (scene_dir / "render_meta_draft.json").is_file()

    # Sidecars: geometry_report.json (Manim schema), web_gate_c_report.json, actual_beat_offsets.json, sfx_events.json
    geo = json.loads((scene_dir / "geometry_report.json").read_text("utf-8"))
    assert geo["schema_version"] == "1.0"
    assert geo["scene_id"] == scene_id
    assert geo["passed"] is True
    assert geo["error_count"] == 0
    assert len(geo["beat_timestamps_s"]) == 2

    gate_c = json.loads((scene_dir / "web_gate_c_report.json").read_text("utf-8"))
    assert gate_c["passed"] is True
    assert gate_c["checks"]["determinism"]["passed"] is True

    offsets = ActualBeatOffsets.model_validate_json(
        (scene_dir / "actual_beat_offsets.json").read_text("utf-8")
    )
    assert offsets.fps == 15
    assert offsets.has_overrun is False
    assert len(offsets.beats) == 2

    sfx = SfxEventManifest.model_validate_json((scene_dir / "sfx_events.json").read_text("utf-8"))
    assert sfx.scene_id == scene_id
    assert sfx.fps == 15
    assert len(sfx.events) >= 1

    # 3x3 QA contact sheet
    sheet_path = scene_dir / "qa_contact_sheet.png"
    assert sheet_path.is_file()
    with Image.open(sheet_path) as im:
        assert im.size == (1920, 1080)

    # project.json updated cleanly with scene_engine="web"
    proj = load_project_manifest(tmp_path / "project.json")
    assert proj.scenes[scene_id].scene_engine == "web"
    assert proj.scenes[scene_id].draft_mp4_path == f"04_scenes/{scene_id}/draft_480p15.mp4"
    assert proj.scenes[scene_id].geometry_passed is True

    # 2. Second identical run hits N4 cache immediately ($0 / 0s, never invokes Playwright!)
    real_render_web = ra.render_web_scene_to_raw_mp4

    def _boom(*_args: object, **_kwargs: object) -> dict[str, Any]:
        raise AssertionError("Cache hit should NOT invoke render_web_scene_to_raw_mp4!")

    monkeypatch.setattr(ra, "render_web_scene_to_raw_mp4", _boom)
    summary2 = rs.render_scenes_batch(tmp_path, scenes_arg=scene_id, quality="draft", workers=1)
    assert summary2["ok"] is True
    assert summary2["results"][0]["cached"] is True

    # 3. Mutating experiment_ref JSON invalidates N4 cache via data_payload_sha256 & code_hash!
    monkeypatch.setattr(ra, "render_web_scene_to_raw_mp4", real_render_web)
    exp_path.write_text(
        json.dumps(
            {
                "title": "Updated Experiment Stinger",
                "subtitle": "Changed payload invalidates cache",
            }
        ),
        encoding="utf-8",
    )
    summary3 = rs.render_scenes_batch(tmp_path, scenes_arg=scene_id, quality="draft", workers=1)
    assert summary3["ok"] is True
    assert summary3["results"][0]["cached"] is False
    assert "Updated Experiment Stinger" in built_html.read_text(encoding="utf-8")


def test_render_scene_web_tier_b_lint_fail_fast_saturation_fidelity_and_gate_c_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_id = "scene_02_web_tierb"
    _init_project_manifest(
        tmp_path,
        [scene_id],
        config=ProjectConfig(saturation_boost=1.40, scene_edge_fade_s=0.0, enable_web_gate_c=True),
        engines={scene_id: "web"},
    )
    _write_audio_manifest(tmp_path, scene_id, duration_s=1.0)
    scene_dir = tmp_path / "04_scenes" / scene_id
    scene_dir.mkdir(parents=True, exist_ok=True)
    scene_html = scene_dir / "scene.html"

    # 1. Static Web Gate C fails fast BEFORE launching Playwright
    scene_html.write_text(
        """<!DOCTYPE html>
<html>
<head><link rel="stylesheet" href="https://ctl.local/tokens.css" /></head>
<body>
  <div id="scene-root"></div>
  <script>window.__ctlSetTime = (t) => Math.random();</script>
</body>
</html>""",
        encoding="utf-8",
    )
    real_render_web = ra.render_web_scene_to_raw_mp4
    monkeypatch.setattr(
        ra,
        "render_web_scene_to_raw_mp4",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Must fail fast in static lint")),
    )
    fail_res = rs.render_single_scene(str(tmp_path), scene_id, quality="draft", skip_qa_sheet=True)
    assert fail_res["ok"] is False
    assert fail_res["stage"] == "web_lint"
    assert fail_res["lint_report"]["error_count"] >= 1
    monkeypatch.setattr(ra, "render_web_scene_to_raw_mp4", real_render_web)

    # 2. Clean Tier-B scene.html with canonical #93D2EC chalk-blue patch verifies saturation=1.00 fidelity
    scene_html.write_text(
        """<!DOCTYPE html>
<html>
<head>
  <link rel="stylesheet" href="https://ctl.local/tokens.css" />
  <style>
    html, body { margin: 0; padding: 0; width: 100vw; height: 100vh; overflow: hidden; background: var(--ctl-bg-canvas); }
    #scene-root { position: relative; width: 100vw; height: 100vh; overflow: hidden; background: var(--ctl-bg-canvas); }
    .swatch { position: absolute; left: 25%; top: 20%; width: 50%; height: 45%; background: var(--ctl-blue); border-radius: 12px; }
  </style>
</head>
<body>
  <div id="scene-root">
    <div class="swatch" data-no-overlap="true" data-anchor="chalk_blue_swatch"></div>
  </div>
  <script src="https://ctl.local/vendor/ctl/web_lecture_kit.js"></script>
  <script>
    window.ctl.sfx('pop_reveal', 0.2, -2.0);
    window.__ctlSetTime = (t) => true;
  </script>
</body>
</html>""",
        encoding="utf-8",
    )
    ok_batch = rs.render_scenes_batch(
        tmp_path,
        scenes_arg=scene_id,
        quality="draft",
        workers=1,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
    )
    assert ok_batch["ok"] is True, ok_batch
    ok_meta = RenderMeta.model_validate_json((scene_dir / "render_meta.json").read_text("utf-8"))
    assert ok_meta.saturation == 1.0

    # Compare center chalk-blue swatch pixel against untouched #93D2EC (147, 210, 236) vs 1.40x boosted
    out_mp4 = scene_dir / "draft_480p15.mp4"
    mid_frame = _extract_frame_rgb(out_mp4, 0.5)
    swatch_px = mid_frame[200, 427]
    expected_chalk_blue = np.array([147, 210, 236], dtype=np.int16)

    boosted_mp4 = tmp_path / "chalk_blue_boosted.mp4"
    src_chalk_blue = _make_solid_mp4(
        tmp_path / "chalk_blue_src.mp4",
        (147, 210, 236),
        width=854,
        height=480,
        duration_s=0.5,
        fps=15,
    )
    rs._normalize_video_with_ffmpeg(
        src_chalk_blue,
        boosted_mp4,
        profile=rs.QUALITY_PROFILES["draft"],
        saturation=1.40,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
    )
    boosted_px = _extract_frame_rgb(boosted_mp4, 0.2)[200, 427]
    dist_untouched = float(np.linalg.norm(swatch_px - expected_chalk_blue))
    dist_boosted = float(np.linalg.norm(swatch_px - boosted_px))
    assert dist_untouched <= 8.0, f"Swatch drifted from #93D2EC: got {swatch_px.tolist()}"
    assert dist_untouched < dist_boosted, (
        f"WebScene swatch should stay closer to 1.00x ({dist_untouched:.2f}) than 1.40x ({dist_boosted:.2f})"
    )

    sfx_manifest = SfxEventManifest.model_validate_json(
        (scene_dir / "sfx_events.json").read_text("utf-8")
    )
    assert [ev.cue_name for ev in sfx_manifest.events] == ["pop_reveal"]

    # 3. DOM Gate C failure propagates to web_gate_c_report.json, geometry_report.json & project.json
    scene_html.write_text(
        """<!DOCTYPE html>
<html>
<head>
  <link rel="stylesheet" href="https://ctl.local/tokens.css" />
  <style>
    html, body { margin: 0; padding: 0; width: 100vw; height: 100vh; overflow: hidden; background: var(--ctl-bg-canvas); }
    #scene-root { position: relative; width: 100vw; height: 100vh; overflow: hidden; background: var(--ctl-bg-canvas); }
    .a { position: absolute; left: 40px; top: 40px; width: 220px; height: 80px; background: var(--ctl-card-bg); }
    .b { position: absolute; left: 60px; top: 50px; width: 220px; height: 80px; background: var(--ctl-card-bg); }
    .low { position: absolute; left: 40px; top: 430px; width: 240px; height: 40px; font-size: 20px; color: var(--ctl-text-primary); }
  </style>
</head>
<body>
  <div id="scene-root">
    <div class="a" data-no-overlap="true" data-anchor="a">A</div>
    <div class="b" data-no-overlap="true" data-anchor="b">B</div>
    <h2 class="low" data-hud="true">Low Intruder</h2>
  </div>
  <script>window.__ctlSetTime = (t) => true;</script>
</body>
</html>""",
        encoding="utf-8",
    )
    bad_batch = rs.render_scenes_batch(tmp_path, scenes_arg=scene_id, quality="draft", workers=1)
    assert bad_batch["ok"] is True
    bad_meta = RenderMeta.model_validate_json((scene_dir / "render_meta.json").read_text("utf-8"))
    assert bad_meta.geometry_passed is False
    assert bad_meta.geometry_error_count >= 2

    bad_geo = json.loads((scene_dir / "geometry_report.json").read_text("utf-8"))
    assert bad_geo["passed"] is False
    codes = {v["code"] for v in bad_geo["violations"]}
    assert "DOM_OVERLAP" in codes
    assert "CAPTION_ZONE_INTRUSION" in codes

    # No SFX registered in new scene.html -> stale sfx_events.json MUST have been cleaned up!
    assert not (scene_dir / "sfx_events.json").exists()

    proj = load_project_manifest(tmp_path / "project.json")
    assert proj.scenes[scene_id].geometry_passed is False
    assert proj.scenes[scene_id].status == "qa_failed"


# ---------------------------------------------------------------------------
# 5. Mixed Manim + WebScene Lecture Lossless `-c:v copy` Stream Parity
# ---------------------------------------------------------------------------


def test_mixed_manim_and_webscene_assemble_lossless_stream_copy(tmp_path: Path) -> None:
    s1_id = "scene_01_manim_open"
    s2_id = "scene_02_web_stinger"
    _init_project_manifest(
        tmp_path,
        [s1_id, s2_id],
        config=ProjectConfig(
            saturation_boost=1.04,
            enable_bloom=False,
            enable_sfx=True,
            music_enabled=False,
            scene_edge_fade_s=0.15,
        ),
        engines={s1_id: "manim", s2_id: "web"},
    )
    _write_audio_manifest(tmp_path, s1_id, duration_s=1.0, beat_prefix="s01", with_wav=True)
    _write_audio_manifest(tmp_path, s2_id, duration_s=1.0, beat_prefix="s02", with_wav=True)

    # Scene 1: real ManimCE LectureScene
    s1_dir = tmp_path / "04_scenes" / s1_id
    s1_dir.mkdir(parents=True, exist_ok=True)
    (s1_dir / "scene.py").write_text(
        """\
from manim import FadeIn
from lecture_kit import Formula, LectureScene, MAIN_STAGE, SafeTitle, fit_in_zone


class MixedManimScene(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        title = SafeTitle("Manim Foundation")
        eq = Formula(r"\\kappa = 0.80")
        fit_in_zone(eq, MAIN_STAGE)
        self.timeline.wait_until("cue_open")
        self.play(FadeIn(title), FadeIn(eq), run_time=0.25)
        self.timeline.finish_beat("s01_b01")

        self.timeline.begin_beat("s01_b02")
        self.timeline.wait_until("cue_lock")
        self.timeline.finish_beat("s01_b02")
""",
        encoding="utf-8",
    )

    # Storyboard combining Manim Scene 1 + Tier-A WebScene Scene 2
    sb = DirectorStoryboard.model_validate(
        {
            "schema_version": "1.0",
            "book_id": "test_book",
            "chapter_id": "ch04_mixed",
            "lesson_id": "ch04_mixed_parity",
            "title": "Mixed Engine Parity Lecture",
            "running_example": "Calibration Signal",
            "target_duration_sec": 60,
            "is_vertical_slice": True,
            "scenes": [
                {
                    "scene_id": s1_id,
                    "scene_index": 1,
                    "act": "act1_hook",
                    "title": "Manim Open",
                    "chapter_marker_label": "Manim Open",
                    "music_mood": "curiosity",
                    "visual_modality": "manim",
                    "scene_engine": "manim",
                    "estimated_duration_sec": 1.0,
                    "active_palette_keys": ["BLUE"],
                    "source_grounding": {"source_pages": [1]},
                    "canvas_entry_state": "blank",
                    "canvas_exit_state": "formula",
                    "audio_manifest_ref": f"03_audio/{s1_id}_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s01_b01",
                            "tts_chunk_id": "s01_chunk_01",
                            "pedagogical_intent": "Open with Manim",
                            "audio_track": {
                                "spoken_text": "Inspect calibration signal.",
                                "caption_text": "Inspect calibration signal.",
                                "visual_hold_s": 0.1,
                                "estimated_speech_sec": 0.4,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 5,
                                "visual_events": [{"trigger": "beat_start", "action": "FadeIn"}],
                            },
                        },
                        {
                            "beat_id": "s01_b02",
                            "tts_chunk_id": "s01_chunk_02",
                            "pedagogical_intent": "Lock beat",
                            "audio_track": {
                                "spoken_text": "Verify lossless stream parity.",
                                "caption_text": "Verify lossless stream parity.",
                                "visual_hold_s": 0.1,
                                "estimated_speech_sec": 0.4,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 5,
                                "visual_events": [{"trigger": "beat_start", "action": "Hold"}],
                            },
                        },
                    ],
                },
                {
                    "scene_id": s2_id,
                    "scene_index": 2,
                    "act": "act4_formalism_reveal",
                    "title": "WebScene Stinger",
                    "chapter_marker_label": "WebScene Stinger",
                    "music_mood": "derivation",
                    "visual_modality": "web_scene",
                    "scene_engine": "web",
                    "web_scene_template": "act_stinger_v2",
                    "web_scene_spec": {
                        "act_label": "ACT II",
                        "title": "Co-Equal WebScene",
                        "subtitle": "Lossless stream parity with ManimCE",
                    },
                    "estimated_duration_sec": 1.0,
                    "active_palette_keys": ["BLUE", "TEAL"],
                    "source_grounding": {"source_pages": [2]},
                    "canvas_entry_state": "blank",
                    "canvas_exit_state": "stinger",
                    "audio_manifest_ref": f"03_audio/{s2_id}_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s02_b01",
                            "tts_chunk_id": "s02_chunk_01",
                            "pedagogical_intent": "WebScene kinetic reveal",
                            "audio_track": {
                                "spoken_text": "Inspect calibration signal.",
                                "caption_text": "Inspect calibration signal.",
                                "visual_hold_s": 0.1,
                                "estimated_speech_sec": 0.4,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 6,
                                "visual_events": [{"trigger": "beat_start", "action": "Reveal"}],
                            },
                        },
                        {
                            "beat_id": "s02_b02",
                            "tts_chunk_id": "s02_chunk_02",
                            "pedagogical_intent": "WebScene settle",
                            "audio_track": {
                                "spoken_text": "Verify lossless stream parity.",
                                "caption_text": "Verify lossless stream parity.",
                                "visual_hold_s": 0.1,
                                "estimated_speech_sec": 0.4,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 6,
                                "visual_events": [{"trigger": "beat_start", "action": "Hold"}],
                            },
                        },
                    ],
                },
            ],
        }
    )
    save_json_atomic(tmp_path / "02_pedagogy" / "director_storyboard.json", sb)

    # Render both scenes at final 1080p30 via render_scene.py batch dispatch
    batch = rs.render_scenes_batch(tmp_path, scenes_arg="all", quality="final", workers=1)
    assert batch["ok"] is True, batch
    assert [r["scene_engine"] for r in batch["results"]] == ["manim", "web"]

    # Check exact stream parity & lossless -c:v copy assembly via assemble.py
    timeline = assemble.build_reconciled_timeline(tmp_path, sb, quality="final")
    parity_ok, parity_reasons = assemble.check_stream_parity(timeline)
    assert parity_ok is True, f"Stream parity failed between Manim & WebScene: {parity_reasons}"

    report = assemble.assemble_lecture(
        tmp_path,
        sb,
        quality="final",
        no_music=True,
        no_sfx=False,
    )
    assert report["used_stream_copy"] is True, report
    assert report["sfx_events_mixed"] >= 1
    out_mp4 = tmp_path / report["output_mp4"]
    assert out_mp4.is_file()
    final_spec = rs.probe_video_stream(out_mp4)
    assert (final_spec.width, final_spec.height) == (1920, 1080)
    assert final_spec.fps == 30.0
    assert final_spec.codec == "h264"
    assert final_spec.color_space == "bt709"
    assert final_spec.has_audio is True


# ---------------------------------------------------------------------------
# 6. Full-Bleed Mask-Free Overlay Pass-Through (bezel=False, corner_radius_px=0)
# ---------------------------------------------------------------------------


def test_full_bleed_mask_free_overlay_passthrough_filtergraph_and_pixels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, h = 640, 360
    base_rgb = (25, 35, 31)
    ov_rgb = (147, 210, 236)
    raw_mp4 = _make_solid_mp4(tmp_path / "base.mp4", base_rgb, width=w, height=h, duration_s=1.6)
    ov_mp4 = _make_solid_mp4(tmp_path / "fullbleed.mp4", ov_rgb, width=w, height=h, duration_s=0.8)

    entry = VideoOverlaySpec(
        asset_id="act_stinger_v2_full",
        mp4_path=str(ov_mp4),
        start_frame=12,  # 0.40s
        end_frame=36,  # 1.20s
        rect_px=(0, 0, w, h),
        corner_radius_px=0,
        fade_in_frames=3,
        fade_out_frames=3,
        apply_saturation_grade=False,
    )

    # 1. Filtergraph unit check: skips alphamerge / mask input AND forces optical bloom OFF!
    raw_spec = rs.probe_video_stream(raw_mp4)
    dummy_mask = tmp_path / "ignored_mask.png"
    extra_in, fc = rs.build_step4_filtergraph(
        raw_spec=raw_spec,
        profile=rs.QUALITY_PROFILES["final"],
        saturation=1.25,
        enable_bloom=True,  # V6 permanently disables optical bloom even when requested!
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
        resolved_overlays=[(entry, ov_mp4, 0, 0, w, h, 0, dummy_mask)],
        overlay_fps=30,
    )
    assert extra_in == [ov_mp4], "Full-bleed pass-through must NOT attach a mask PNG input"
    assert "gblur" not in fc
    assert "alphamerge" not in fc
    assert "ov_mask_0" not in fc
    assert "overlay=0:0:format=rgb:eof_action=pass" in fc
    assert "fade=t=in:st=0.400000:d=0.100000:alpha=1" in fc
    assert "fade=t=out:st=1.100000:d=0.100000:alpha=1" in fc
    assert fc.count("eq=saturation=") == 1, "Full-bleed overlay must stay at 1.00x untouched color"

    # 2. End-to-end FFmpeg execution: _ensure_rounded_rect_mask MUST NOT be called!
    mask_calls: list[tuple[int, int, int]] = []
    real_mask_fn = rs._ensure_rounded_rect_mask

    def _spy_mask(mw: int, mh: int, rad: int, cdir: Path) -> Path:
        mask_calls.append((mw, mh, rad))
        return real_mask_fn(mw, mh, rad, cdir)

    monkeypatch.setattr(rs, "_ensure_rounded_rect_mask", _spy_mask)

    # Measure untouched 1.00x overlay reference vs 1.25x boosted overlay reference
    ov_ref_px = _extract_frame_rgb(ov_mp4, 0.3)[h // 2, w // 2]
    ov_boosted_mp4 = tmp_path / "ov_boosted.mp4"
    rs._normalize_video_with_ffmpeg(
        ov_mp4,
        ov_boosted_mp4,
        profile=rs.QUALITY_PROFILES["final"],
        saturation=1.25,
        enable_bloom=False,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
    )
    ov_boosted_px = _extract_frame_rgb(ov_boosted_mp4, 0.3)[h // 2, w // 2]

    manifest = VideoOverlayManifest(
        scene_id="scene_01_fullbleed",
        fps=30,
        resolution=(w, h),
        overlays=[entry],
    )
    out_mp4 = tmp_path / "fullbleed_final.mp4"
    spec = rs._normalize_video_with_ffmpeg(
        raw_mp4,
        out_mp4,
        profile=rs.QUALITY_PROFILES["final"],
        saturation=1.25,
        enable_bloom=False,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
        video_overlays=manifest,
        mask_cache_dir=tmp_path / "masks_should_remain_unused",
    )
    assert mask_calls == [], "Full-bleed corner_radius_px=0 must skip rounded-rect PNG mask"
    assert not (tmp_path / "masks_should_remain_unused").exists()
    assert spec.frame_count == 48
    assert spec.color_space == "bt709"

    f_before = _extract_frame_by_index(out_mp4, 4)  # 0.13s (before overlay)
    f_fadein = _extract_frame_by_index(out_mp4, 13)  # 0.433s (mid alpha fade-in)
    f_mid = _extract_frame_by_index(out_mp4, 24)  # 0.80s (full-bleed active)
    f_after = _extract_frame_by_index(out_mp4, 42)  # 1.40s (after overlay)

    bg_px = f_before[h // 2, w // 2]
    assert np.all(np.abs(f_after[h // 2, w // 2] - bg_px) <= 3)

    # Mid-overlay: center AND all 4 extreme corners match untouched 1.00x color (zero corner mask!)
    for py, px in ((h // 2, w // 2), (0, 0), (0, w - 1), (h - 1, 0), (h - 1, w - 1)):
        sample = f_mid[py, px]
        assert np.all(np.abs(sample - ov_ref_px) <= 3), (
            f"Full-bleed pixel ({px},{py}) drifted: got {sample.tolist()} vs {ov_ref_px.tolist()}"
        )
    center_px = f_mid[h // 2, w // 2]
    assert float(np.linalg.norm(center_px - ov_ref_px)) < float(
        np.linalg.norm(center_px - ov_boosted_px)
    )

    # Alpha fade-in blends strictly between matte chalkboard base and full-bleed overlay
    fade_b = int(f_fadein[h // 2, w // 2][2])
    assert int(bg_px[2]) + 10 < fade_b < int(ov_ref_px[2]) - 10
