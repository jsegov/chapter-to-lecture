"""Offline V6 Light-Paper Pipeline Test Suite (`engineering_vellum` & `editorial_broadsheet`).

Verifies the full dual-polarity V6 light-paper stack end-to-end without network, TeX, or
``GEMINI_API_KEY``:
  1. ``visual_bible.py``: ``normalize_light_paper_multiply()`` (0.00 seam Porter-Duff multiply +
     crisp ink preservation), 3-theme presets & diverse 6-pose human cast locks, deterministic
     light-paper backdrops, and interior-preserving border keying.
  2. ``genmedia_assets.py``: ``postprocess_genmedia_plate()`` & Gate B.5 Stage 1 bounds
     (``mean_luma_bounds=[0.62, 0.96]``, ``ink_floor_p05_min >= 0.04``, multiply border >= 252),
     ``33x33x33`` ``.cube`` LUT + real FFmpeg ``lut3d``, ``ink_wipe`` / ``paper_dissolve`` Omni
     fallback MP4s, and matte studio ``normal_relight`` (``ambient >= 0.90``, ``specular=0.04``).
  3. ``render_assets.py``: ``engineering_vellum`` ``dark_inset`` vs ``editorial_broadsheet``
     ``match_theme`` code polarity in Playwright (``code_card.html`` &
     ``terminal_notebook_replay.html``, ``(0, 0)`` alpha == 0), ``world_3d_orbit.html`` GLSL
     ``uIsLight`` shader rendering, dynamic Matplotlib ``rcParams`` + ``ctl_*_seq`` colormaps +
     real PNG render, and D2 preamble + ``IBMPlexMono`` font flags.
  4. ``compile_shorts.py``: ``4x4`` box-blur ``SHORT_ART_COVERAGE`` rejecting 100% blank canvases
     with ``+-4 LSB`` procedural grain across all 3 themes while passing real artwork.
  5. ``export_explorable.py``: self-contained single-file HTML ``<= 2.5 MB``, zero CDN, 3-theme
     client-side switcher, and clean Playwright render with 0 JS/console errors.
  6. ``render_scene.py`` & ``assemble.py``: Step-4 FFmpeg postprod with ``enable_bloom=False``
     hard-enforced, ``saturation_boost == 1.02``, theme-matched paper edge-dip fades (zero black
     flash on frame 0), and themed pure-FFmpeg codas.
"""

from __future__ import annotations

import dataclasses
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import assemble
import compile_shorts
import ctl_tokens
import export_explorable as ee
import genmedia_assets as gm
import render_assets as ra
import render_scene as rs
import schemas
import visual_bible as vb

LIGHT_THEMES: tuple[tuple[str, str, str], ...] = (
    ("engineering_vellum", "#F3EFE6", "#1A222D"),
    ("editorial_broadsheet", "#F6F3EC", "#1B1917"),
)

ALL_THEMES: tuple[str, ...] = (
    "warm_chalkboard",
    "engineering_vellum",
    "editorial_broadsheet",
)


def _hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    cleaned = hex_str.strip().lstrip("#")
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _rec709_luma_u8(rgb: np.ndarray) -> np.ndarray:
    arr = rgb.astype(np.float32) / 255.0
    return 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]


def _extract_mp4_frame(mp4_path: Path, *, frame_index: int) -> np.ndarray:
    ffmpeg_bin = shutil.which("ffmpeg")
    assert ffmpeg_bin is not None, "ffmpeg binary is required for video frame verification"
    out_png = mp4_path.with_name(f"{mp4_path.stem}_frame_{frame_index}.png")
    if frame_index < 0:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-sseof",
            "-0.15",
            "-i",
            str(mp4_path),
            "-update",
            "1",
            "-frames:v",
            "1",
            str(out_png),
        ]
    else:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(mp4_path),
            "-vf",
            f"select=eq(n\\,{frame_index})",
            "-fps_mode",
            "passthrough",
            "-update",
            "1",
            "-frames:v",
            "1",
            str(out_png),
        ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"ffmpeg frame extract failed: {proc.stderr}"
    with Image.open(out_png) as im:
        return np.asarray(im.convert("RGB"), dtype=np.uint8)


def _make_light_paper_illustration(
    theme_id: str,
    *,
    width: int = 384,
    height: int = 216,
    paper_rgb: tuple[int, int, int] = (244, 241, 236),
) -> Image.Image:
    """Create a synthetic light-paper pen-and-wash illustration with off-white border."""
    theme = schemas.load_theme_manifest(theme_id)
    ink_rgb = _hex_to_rgb(theme.surfaces.text_primary)
    primary_rgb = _hex_to_rgb(theme.accents.primary)
    positive_rgb = _hex_to_rgb(theme.accents.positive)
    warning_fill_rgb = _hex_to_rgb(theme.accents.warning_fill)

    img = Image.new("RGB", (width, height), paper_rgb)
    draw = ImageDraw.Draw(img)

    # Subtle near-white vignette smudge inside paper shoulder (luma > 0.92, chroma < 0.08)
    smudge = (240, 238, 234)
    draw.rectangle([20, 20, width - 21, 56], fill=smudge)

    # Central translucent pigment washes & architectural ink strokes
    cx, cy = width // 2, height // 2
    draw.rectangle(
        [cx - 88, cy - 42, cx - 18, cy + 38], fill=warning_fill_rgb, outline=ink_rgb, width=4
    )
    draw.ellipse([cx + 12, cy - 38, cx + 88, cy + 38], fill=primary_rgb, outline=ink_rgb, width=4)
    draw.rectangle(
        [cx - 56, cy + 44, cx + 56, cy + 62], fill=positive_rgb, outline=ink_rgb, width=3
    )
    draw.line([(cx - 95, cy - 46), (cx + 95, cy - 46)], fill=ink_rgb, width=5)
    draw.line([(cx - 95, cy + 68), (cx + 95, cy + 68)], fill=ink_rgb, width=5)
    return img


def _make_verified_experiment(out_path: Path) -> schemas.ExperimentArtifact:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    xs = [round(0.50 + i * 0.02, 2) for i in range(25)]
    po_fixed = 0.905
    pe_vals: list[float] = []
    kap_vals: list[float] = []
    for p in xs:
        q = p * 0.95 + (1.0 - p) * 0.05
        pe = q * q + (1.0 - q) * (1.0 - q)
        kap = (po_fixed - pe) / (1.0 - pe)
        pe_vals.append(round(pe, 6))
        kap_vals.append(round(kap, 6))

    draft = schemas.ExperimentArtifact(
        exp_id="ch4_eval_experiment",
        title="Collaborative Eval: Skew Paradox & 3-Rater Panel",
        hypothesis="98/2 class skew inflates chance agreement and collapses Cohen's kappa.",
        domain="ai_ml_evals",
        source_type="llm_simulated_raters",
        epistemic_disclosure_required=True,
        disclosure_note="Simulated 3-persona raters for deterministic demonstration only.",
        script_path="02_pedagogy/experiments/ch4_eval_experiment.py",
        script_sha256="sha256:" + ("a" * 64),
        seed=42,
        metrics={
            "email_85_80_po": 0.85,
            "email_85_80_pe": 0.71,
            "email_85_80_kappa": 0.482759,
            "skew_98_2_pe": 0.873248,
            "skew_98_2_kappa": 0.250505,
            "kappa": 0.50,
            "precision": 0.75,
            "fpr": 0.3333,
        },
        traces=[
            {
                "id": "T01",
                "trace_name": "Trace #11 — Cap Rate Filter",
                "status": "PASS",
                "excerpt": "Filtered 3 duplexes under $420K with verified cap rate.",
                "clash": "",
                "raters": ["M1: PASS", "M2: PASS", "M3: PASS"],
                "kappa": 1.0,
                "precision": 1.0,
                "fpr": 0.0,
            },
            {
                "id": "T02",
                "trace_name": "Trace #23 — Disputed Duplex",
                "status": "SPLIT",
                "excerpt": "Strong yield with optional fenced backyard note.",
                "clash": "fenced backyard",
                "raters": ["M1: PASS", "M2: FAIL", "M3: PASS"],
                "kappa": 0.43,
                "precision": 0.58,
                "fpr": 0.38,
            },
        ],
        series={
            "p": xs,
            "cohens_kappa": kap_vals,
            "chance_pe": pe_vals,
            "observed_po": [po_fixed for _ in xs],
        },
        created_at=datetime(2027, 1, 1, 4, 34, 22, tzinfo=UTC),
        artifact_sha256="sha256:" + ("0" * 64),
    )
    real_sha = schemas.compute_experiment_artifact_sha256(draft)
    verified = draft.model_copy(update={"artifact_sha256": real_sha})
    schemas.save_json_atomic(out_path, verified)
    return verified


def _build_explorable_workspace(tmp_path: Path, theme_id: str) -> Path:
    theme = schemas.load_theme_manifest(theme_id)
    ws = tmp_path / f"book_{theme_id}" / "ch04_light_fixture"
    (ws / "02_pedagogy" / "experiments").mkdir(parents=True, exist_ok=True)
    (ws / "04_scenes" / "scene_01_intro" / "assets").mkdir(parents=True, exist_ok=True)
    (ws / "05_output").mkdir(parents=True, exist_ok=True)

    _make_verified_experiment(ws / "02_pedagogy" / "experiments" / "ch4_eval_experiment.json")

    # Two 640x360 theme-native plates to exercise before/after scrubber + size cap
    bg_rgb = _hex_to_rgb(theme.surfaces.canvas_bg)
    acc0 = _hex_to_rgb(theme.accents.primary)
    acc1 = _hex_to_rgb(theme.accents.positive)
    for idx, acc in ((0, acc0), (1, acc1)):
        arr = np.empty((360, 640, 3), dtype=np.uint8)
        arr[:, :] = bg_rgb
        arr[90:270, 160:480] = acc
        Image.fromarray(arr, mode="RGB").save(
            ws / "04_scenes" / "scene_01_intro" / "assets" / f"duplex_layer_{idx}.png",
            format="PNG",
        )

    storyboard = schemas.DirectorStoryboard(
        book_id="evals_for_ai_engineers",
        chapter_id="ch04_light_fixture",
        lesson_id="collaborative_eval_alignment",
        title="How Engineering Teams Calibrate AI Evaluation",
        running_example="Real-estate investor duplex listing reviewed by three analysts.",
        target_duration_sec=480,
        symbol_palette={
            "kappa": schemas.SymbolPaletteEntry(
                hex=theme.accents.primary,
                color_name="BLUE",
                meaning="Cohen's Kappa chance-corrected agreement",
                spoken_as="kappa",
            )
        },
        scenes=[
            schemas.StoryboardScene(
                scene_id="scene_01_intro",
                scene_index=1,
                act="act1_hook",
                title="Why Teams Clash on Quality",
                chapter_marker_label="1. Why Teams Clash on Quality",
                visual_modality="manim_editorial",
                estimated_duration_sec=120.0,
                active_palette_keys=["kappa"],
                source_grounding=schemas.SourceGrounding(source_pages=[1]),
                canvas_entry_state="Clean archival drafting canvas",
                canvas_exit_state="Duplex verdict card",
                audio_manifest_ref="03_audio/scene_01_intro_audio_manifest.json",
                experiment_ref="ch4_eval_experiment",
                beats=[
                    schemas.StoryboardBeat(
                        beat_id="s01_b01",
                        tts_chunk_id="s01_chunk_01",
                        pedagogical_intent="Introduce 2-to-1 rater split",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text="Two reviewers passed the trace while one failed it.",
                            caption_text="Two reviewers passed the trace while one failed it.",
                            style_cue="wonder",
                            pause_and_ponder=True,
                            estimated_speech_sec=6.0,
                        ),
                        visual_track=schemas.BeatVisualTrack(
                            on_screen_text_max_words=10,
                            visual_events=[
                                schemas.VisualEvent(trigger="beat_start", action="Show clash")
                            ],
                        ),
                    )
                ],
            ),
            schemas.StoryboardScene(
                scene_id="scene_02_kappa_skew",
                scene_index=2,
                act="act3_visual_discovery",
                title="Cohen's Kappa and the Skew Paradox",
                chapter_marker_label="2. Cohen's Kappa and the Skew Paradox",
                visual_modality="manim",
                estimated_duration_sec=180.0,
                active_palette_keys=["kappa"],
                source_grounding=schemas.SourceGrounding(source_pages=[2]),
                canvas_entry_state="Unit square calibration diagram",
                canvas_exit_state="Collapsed kappa readout",
                audio_manifest_ref="03_audio/scene_02_kappa_skew_audio_manifest.json",
                experiment_ref="ch4_eval_experiment",
                explorable_widget="kappa_chance_explorer",
                beats=[
                    schemas.StoryboardBeat(
                        beat_id="s02_b01",
                        tts_chunk_id="s02_chunk_01",
                        pedagogical_intent="Explain chance agreement under class skew",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text="Chance agreement climbs fast when one label dominates.",
                            caption_text="Chance agreement climbs fast when one label dominates.",
                            style_cue="exposition",
                            estimated_speech_sec=6.0,
                        ),
                        visual_track=schemas.BeatVisualTrack(
                            on_screen_text_max_words=10,
                            display_latex=[
                                schemas.DisplayEquationRef(
                                    latex=r"\kappa = \frac{P_o - P_e}{1 - P_e}"
                                )
                            ],
                            visual_events=[
                                schemas.VisualEvent(trigger="beat_start", action="Reveal equation")
                            ],
                        ),
                    )
                ],
            ),
        ],
    )
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", storyboard)
    (ws / "05_output" / "assembly_report.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "chapters": [
                    {
                        "title": "1. Why Teams Clash on Quality",
                        "start_frame": 0,
                        "end_frame": 3600,
                        "start_ms": 0,
                        "end_ms": 120000,
                    },
                    {
                        "title": "2. Cohen's Kappa and the Skew Paradox",
                        "start_frame": 3600,
                        "end_frame": 9000,
                        "start_ms": 120000,
                        "end_ms": 300000,
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return ws


@pytest.fixture(scope="module")
def pw_renderer() -> Iterator[ra.PlaywrightCardRenderer]:
    renderer = ra.PlaywrightCardRenderer()
    try:
        yield renderer
    finally:
        renderer.close()


# ===========================================================================
# 1. visual_bible.py — Light-Paper Multiply, Cast Prompts & Backdrops
# ===========================================================================


@pytest.mark.parametrize(("theme_id", "canvas_hex", "ink_hex"), LIGHT_THEMES)
def test_normalize_light_paper_multiply_zero_seam_and_ink_preservation(
    theme_id: str,
    canvas_hex: str,
    ink_hex: str,
) -> None:
    """Near-white shoulder -> #FFFFFF produces 0.00 seam delta under multiply while keeping ink."""
    raw_img = _make_light_paper_illustration(theme_id, width=320, height=200)
    norm_img = vb.normalize_light_paper_multiply(raw_img, theme=theme_id)
    assert norm_img.mode == "RGB"
    assert norm_img.size == raw_img.size

    arr = np.asarray(norm_img, dtype=np.float32)

    # Outer 2px border must be exact #FFFFFF so multiply over any paper substrate has 0.00 delta
    border = np.concatenate(
        [
            arr[:2, :, :].reshape(-1, 3),
            arr[-2:, :, :].reshape(-1, 3),
            arr[:, :2, :].reshape(-1, 3),
            arr[:, -2:, :].reshape(-1, 3),
        ],
        axis=0,
    )
    assert float(border.min()) == 255.0

    # Near-white paper shoulder smudge (y=24..50, x=24..296) lifts cleanly to pure white
    shoulder_patch = arr[26:48, 40:280, :]
    assert float(shoulder_patch.min()) >= 253.0

    # Porter-Duff multiply over theme canvas (#F3EFE6 / #F6F3EC): exact 0.00 border seam delta
    canvas_rgb = np.array(_hex_to_rgb(canvas_hex), dtype=np.float32)
    dst = np.broadcast_to(canvas_rgb[None, None, :], arr.shape).copy()
    composited = np.rint((dst * arr) / 255.0)
    comp_border = np.concatenate(
        [
            composited[:2, :, :].reshape(-1, 3),
            composited[-2:, :, :].reshape(-1, 3),
            composited[:, :2, :].reshape(-1, 3),
            composited[:, -2:, :].reshape(-1, 3),
        ],
        axis=0,
    )
    seam_delta = float(np.max(np.abs(comp_border - canvas_rgb[None, :])))
    assert seam_delta == 0.0

    # Crisp dark ink stroke (line at y = cy - 46 = 54) stays dark & well-preserved
    ink_rgb = np.array(_hex_to_rgb(ink_hex), dtype=np.float32)
    stroke_strip = arr[53:56, 100:220, :]
    stroke_mean = stroke_strip.mean(axis=(0, 1))
    assert float(np.linalg.norm(stroke_mean - ink_rgb)) <= 12.0
    assert float(_rec709_luma_u8(stroke_strip).mean()) < 0.20


def test_three_theme_presets_and_diverse_six_pose_cast_prompts() -> None:
    """All 3 theme presets use canonical PLATE_ORDER and diverse human 6-pose cast locks."""
    assert vb.PLATE_ORDER == (
        "ref_world_campus",
        "ref_metaphor_object",
        "ref_human_cast",
        "ref_backdrop_texture",
    )
    assert set(vb.STYLE_PRESETS.keys()) == set(ALL_THEMES)

    for tid in ALL_THEMES:
        manifest = schemas.load_theme_manifest(tid)
        preset = vb.STYLE_PRESETS[tid]
        assert preset.theme_id == tid
        assert set(preset.plate_prompts.keys()) == set(vb.PLATE_ORDER)

        # Affirmative human rule & pose gesture specs must have zero cyborg/mannequin terms
        human_rule_low = manifest.prompt_dna.human_rule.lower()
        for forbidden in ("cyborg", "mannequin", "robotic", "armored"):
            assert forbidden not in human_rule_low

        poses = vb.build_cast_pose_specs(tid)
        assert tuple(poses.keys()) == vb.SILHOUETTE_POSE_ORDER
        assert len(poses) == 6
        for pose_name, spec in poses.items():
            assert spec.pose == pose_name
            gesture_low = spec.gesture.lower()
            for forbidden in ("cyborg", "mannequin", "robot", "armor"):
                assert forbidden not in gesture_low

        # Cast sheet prompt enforces explicit anti-scifi bans while describing 6 diverse humans
        cast_prompt = vb.build_cast_sheet_prompt(tid)
        assert cast_prompt == vb.CAST_SHEET_PROMPTS[tid]
        assert "STRICT ZERO-TEXT RULE" in cast_prompt
        assert "NO armored cyborgs" in cast_prompt
        assert "NO faceless dark robotic mannequins" in cast_prompt
        assert "curious" in cast_prompt.lower()
        assert "aligned" in cast_prompt.lower()

        # Light themes request transparent cutouts for object/cast plates, chalk uses chalk_key
        plate_specs = vb.build_master_plate_specs(tid)
        if manifest.polarity == "light_paper":
            assert plate_specs["ref_metaphor_object"].background == "transparent"
            assert plate_specs["ref_human_cast"].background == "transparent"
        else:
            assert plate_specs["ref_metaphor_object"].background == "opaque"
            assert plate_specs["ref_human_cast"].background == "opaque"


@pytest.mark.parametrize(("theme_id", "canvas_hex", "_ink_hex"), LIGHT_THEMES)
def test_light_paper_deterministic_backdrops_reproducible_and_distinct(
    tmp_path: Path,
    theme_id: str,
    canvas_hex: str,
    _ink_hex: str,
) -> None:
    """Deterministic light-paper backdrops are bit-identical and match each substrate's finish."""
    p1 = tmp_path / f"{theme_id}_a.png"
    p2 = tmp_path / f"{theme_id}_b.png"
    vb.build_deterministic_backdrop_plate(p1, theme=theme_id, width=640, height=360)
    vb.build_deterministic_backdrop_plate(p2, theme=theme_id, width=640, height=360)

    assert p1.read_bytes() == p2.read_bytes()

    with Image.open(p1) as im:
        assert im.size == (640, 360)
        assert im.mode == "RGB"
        arr = np.asarray(im, dtype=np.float32)

    canvas_rgb = np.array(_hex_to_rgb(canvas_hex), dtype=np.float32)
    mean_rgb = arr.mean(axis=(0, 1))
    assert float(np.linalg.norm(mean_rgb - canvas_rgb)) <= 10.0

    luma = _rec709_luma_u8(arr)
    assert 0.88 <= float(luma.mean()) <= 0.98
    # Upper-left lamp highlight is brighter than lower-right outer corner
    ul_luma = float(luma[:80, :120].mean())
    lr_luma = float(luma[-60:, -90:].mean())
    assert ul_luma > lr_luma

    # Caption zone at bottom stays calm (low spatial variance, grid masked out on vellum)
    caption_luma = luma[int(360 * 0.88) :, :]
    assert float(np.std(caption_luma)) < 0.03


@pytest.mark.parametrize(("theme_id", "_canvas_hex", "ink_hex"), LIGHT_THEMES)
def test_light_paper_border_key_preserves_enclosed_white_interior(
    theme_id: str,
    _canvas_hex: str,
    ink_hex: str,
) -> None:
    """Border-connected light-paper BFS keying removes white border but keeps white shirt inside."""
    cell = np.full((128, 128, 4), 255, dtype=np.uint8)
    ink = _hex_to_rgb(ink_hex)
    # Closed dark ink outline enclosing a pure-white shirt region (x: 44..84, y: 44..84)
    cell[34:94, 34:94, :3] = ink
    cell[44:84, 44:84, :3] = (255, 255, 255)

    keyed = vb._key_uniform_border_background(cell, theme=theme_id)
    assert keyed is True
    # Exterior border is fully transparent
    assert int(cell[0, 0, 3]) == 0
    assert int(cell[127, 127, 3]) == 0
    # Enclosed white shirt interior stays 100% opaque
    assert int(cell[64, 64, 3]) == 255
    assert tuple(int(v) for v in cell[64, 64, :3]) == (255, 255, 255)


# ===========================================================================
# 2. genmedia_assets.py — Dual-Polarity Baker & Gate B.5 Stage 1
# ===========================================================================


@pytest.mark.parametrize(("theme_id", "_canvas_hex", "_ink_hex"), LIGHT_THEMES)
def test_postprocess_and_gate_b5_stage1_pass_light_paper(
    theme_id: str,
    _canvas_hex: str,
    _ink_hex: str,
) -> None:
    """Dual-polarity baker & Gate B.5 Stage 1 pass clean light-paper plates with zero dark vignette."""
    src_img = _make_light_paper_illustration(theme_id, width=384, height=216)
    baked_img, telemetry = gm.postprocess_genmedia_plate(
        src_img,
        transparent_rgba=False,
        theme=theme_id,
    )

    assert baked_img.mode == "RGBA"
    assert 0.62 <= telemetry.post_mean_luma <= 0.96
    assert telemetry.black_floor_p05 >= 0.04
    assert telemetry.saturation_precomp_applied == pytest.approx(1.0 / 1.02, abs=1e-4)

    # Zero dark vignette & near-white multiply border (>= 252 across outer perimeter)
    arr = np.asarray(baked_img, dtype=np.uint8)
    border_rgb = np.concatenate(
        [
            arr[:4, :, :3].reshape(-1, 3),
            arr[-4:, :, :3].reshape(-1, 3),
            arr[:, :4, :3].reshape(-1, 3),
            arr[:, -4:, :3].reshape(-1, 3),
        ],
        axis=0,
    )
    assert int(border_rgb.min()) >= 252
    assert int(arr[0, 0, 3]) == 255

    passed, failed, fix_msg = gm.evaluate_baker_telemetry(
        telemetry,
        transparent_rgba=False,
        theme=theme_id,
    )
    assert passed is True, f"Expected Gate B.5 Stage 1 PASS on {theme_id}, got {failed}: {fix_msg}"
    assert failed == []


@pytest.mark.parametrize(("theme_id", "_canvas_hex", "_ink_hex"), LIGHT_THEMES)
def test_gate_b5_stage1_rejects_dark_plate_and_crushed_black_ink(
    theme_id: str,
    _canvas_hex: str,
    _ink_hex: str,
) -> None:
    """Gate B.5 Stage 1 fails overly dark plates (< 0.62) and crushed pure-black ink (p05 < 0.04)."""
    # 1. Overly dark plate fails post_mean_luma_low (mean_luma < 0.62)
    dark_plate = Image.new("RGB", (256, 144), (48, 52, 58))
    _, dark_telem = gm.postprocess_genmedia_plate(
        dark_plate,
        transparent_rgba=False,
        theme=theme_id,
    )
    assert dark_telem.post_mean_luma < 0.62
    dark_ok, dark_failed, _ = gm.evaluate_baker_telemetry(
        dark_telem,
        transparent_rgba=False,
        theme=theme_id,
    )
    assert dark_ok is False
    assert "post_mean_luma_low" in dark_failed

    # 2. Crushed pure-black ink telemetry (black_floor_p05 < 0.04) triggers ink_floor_crushed
    crushed_telem = gm.BakerTelemetry(
        pre_gamut_share=0.90,
        post_gamut_share=0.94,
        pre_mean_luma=0.82,
        post_mean_luma=0.84,
        post_peak_luma=0.99,
        black_floor_p05=0.015,
        opaque_fraction=1.0,
        min_alpha=255,
        saturation_precomp_applied=0.980392,
        subject_bounds={"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8},
    )
    crushed_ok, crushed_failed, _ = gm.evaluate_baker_telemetry(
        crushed_telem,
        transparent_rgba=False,
        theme=theme_id,
    )
    assert crushed_ok is False
    assert "ink_floor_crushed" in crushed_failed

    # 3. Nearly blank plate (post_mean_luma > 0.96) fails post_mean_luma_high
    blank_telem = dataclasses.replace(crushed_telem, post_mean_luma=0.985, black_floor_p05=0.95)
    blank_ok, blank_failed, _ = gm.evaluate_baker_telemetry(
        blank_telem,
        transparent_rgba=False,
        theme=theme_id,
    )
    assert blank_ok is False
    assert "post_mean_luma_high" in blank_failed

    # 4. Baker Stage 2 itself lifts crushed (0, 0, 0) pixels up to velvety ink floor (>= 0.04 luma)
    crushed_src = _make_light_paper_illustration(theme_id, width=256, height=144)
    draw = ImageDraw.Draw(crushed_src)
    draw.rectangle([90, 50, 166, 94], fill=(0, 0, 0))
    lifted_img, lifted_telem = gm.postprocess_genmedia_plate(
        crushed_src,
        transparent_rgba=False,
        theme=theme_id,
    )
    lifted_arr = np.asarray(lifted_img, dtype=np.uint8)
    center_px = lifted_arr[72, 128, :3]
    assert int(center_px.min()) >= 20
    assert lifted_telem.black_floor_p05 >= 0.04


# ===========================================================================
# 3. Playwright Code Polarity (`code_card.html` & `terminal_notebook_replay.html`)
# ===========================================================================


def test_code_card_polarity_dark_inset_vs_light_paper_and_transparent_corner(
    tmp_path: Path,
    pw_renderer: ra.PlaywrightCardRenderer,
) -> None:
    """Verify dark_inset (#1C2126/#EFECE4) on vellum vs match_theme (#EFEBE1/#1B1917) on broadsheet."""
    vellum = schemas.load_theme_manifest("engineering_vellum")
    broadsheet = schemas.load_theme_manifest("editorial_broadsheet")
    assert vellum.sub_engines.code_polarity == "dark_inset"
    assert vellum.surfaces.surface_code == "#1C2126"
    assert vellum.surfaces.code_ink == "#EFECE4"
    assert broadsheet.sub_engines.code_polarity == "match_theme"
    assert broadsheet.surfaces.surface_code == "#EFEBE1"
    assert broadsheet.surfaces.code_ink == "#1B1917"

    card_spec = {
        "title": "Calibration Metric Kernel",
        "subtitle": "Deterministic chance-corrected evaluator",
        "language": "python",
        "code": (
            "def cohens_kappa(po: float, pe: float) -> float:\n"
            "    return (po - pe) / max(1e-9, 1.0 - pe)\n"
            "score = cohens_kappa(0.905, 0.873)\n"
        ),
        "diff_lines": {"added": [2], "removed": []},
    }

    t_dir = ra.resolve_templates_dir()
    f_dir = ra.resolve_fonts_dir()

    vellum_png = tmp_path / "code_card_vellum.png"
    vellum_meta = ra._render_html_card_asset(
        template_name="code_card.html",
        spec=card_spec,
        width_px=760,
        dpr=2,
        out_png=vellum_png,
        expected_anchors=["line-1", "line-2"],
        renderer=pw_renderer,
        templates_dir=t_dir,
        fonts_dir=f_dir,
        theme="engineering_vellum",
    )

    broadsheet_png = tmp_path / "code_card_broadsheet.png"
    broadsheet_meta = ra._render_html_card_asset(
        template_name="code_card.html",
        spec=card_spec,
        width_px=760,
        dpr=2,
        out_png=broadsheet_png,
        expected_anchors=["line-1", "line-2"],
        renderer=pw_renderer,
        templates_dir=t_dir,
        fonts_dir=f_dir,
        theme="editorial_broadsheet",
    )

    # Check both rendered PNGs pixel-by-pixel
    for png_path, meta, is_dark_inset, expected_code_bg in (
        (vellum_png, vellum_meta, True, _hex_to_rgb("#1C2126")),
        (broadsheet_png, broadsheet_meta, False, _hex_to_rgb("#EFEBE1")),
    ):
        with Image.open(png_path) as im:
            rgba = np.asarray(im.convert("RGBA"), dtype=np.uint8)
        h, w = rgba.shape[:2]

        # F10 invariant: (0, 0) corner alpha == 0 under omit_background=True
        assert int(rgba[0, 0, 3]) == 0
        assert int(rgba[0, w - 1, 3]) == 0
        assert int(rgba[h - 1, 0, 3]) == 0

        # Outer card header surface (top-middle padding area) is light archival paper on BOTH themes
        header_patch = rgba[18:36, w // 2 - 40 : w // 2 + 40, :3]
        assert float(_rec709_luma_u8(header_patch).mean()) > 0.85

        # Inside line-1 anchor: sample right empty code-frame background & full line ink contrast
        box = meta["anchors"]["line-1"]
        x0, y0 = round(box["x"] * w), round(box["y"] * h)
        x1, y1 = round((box["x"] + box["w"]) * w), round((box["y"] + box["h"]) * h)
        bg_strip = rgba[y0 + 4 : max(y0 + 5, y1 - 4), int(x0 + (x1 - x0) * 0.78) : x1 - 8, :3]
        bg_med = np.median(bg_strip.reshape(-1, 3), axis=0)
        assert float(np.linalg.norm(bg_med - np.array(expected_code_bg, dtype=np.float32))) <= 10.0

        line_luma = _rec709_luma_u8(rgba[y0:y1, x0:x1, :3])
        if is_dark_inset:
            assert float(np.median(line_luma)) < 0.20
            # Light ink glyphs (#EFECE4 / pastel syntax) present inside dark inset
            assert float(np.percentile(line_luma, 98)) > 0.65
        else:
            assert float(np.median(line_luma)) > 0.85
            # Dark ink glyphs (#1B1917 / editorial syntax) present inside light paper frame
            assert float(np.percentile(line_luma, 2)) < 0.40


def test_terminal_notebook_replay_dark_inset_vellum_vs_light_broadsheet(
    tmp_path: Path,
    pw_renderer: ra.PlaywrightCardRenderer,
) -> None:
    """terminal_notebook_replay renders #1C2126 dark inset on vellum & #EFEBE1 paper on broadsheet."""
    spec = {
        "title": "Judge Calibration Replay",
        "kicker": "EXECUTION AUDIT",
        "language": "python",
        "duration_s": 0.5,
        "diff_lines": [
            {"kind": "context", "text": "def score(trace, rubric):"},
            {"kind": "removed", "text": "    return rubric.fuzzy(trace)"},
            {"kind": "added", "text": "    return rubric.strict(trace)"},
        ],
        "terminal_lines": [
            {"at_ratio": 0.1, "text": "$ pytest -q eval_suite.py"},
            {"at_ratio": 0.4, "text": "PASS calibrated metrics"},
        ],
        "confusion_matrix": [[42, 3], [4, 51]],
        "kpis": [{"label": "Kappa", "value": "0.86"}],
    }

    for theme_id, expected_code_bg, is_dark_inset in (
        ("engineering_vellum", _hex_to_rgb("#1C2126"), True),
        ("editorial_broadsheet", _hex_to_rgb("#EFEBE1"), False),
    ):
        html = ra.compile_web_scene_template(
            "terminal_notebook_replay",
            spec,
            width_px=1280,
            height_px=720,
            theme=theme_id,
        )
        theme_dict = ctl_tokens.load_theme_dict(theme_id)
        tokens_dict = ctl_tokens.compile_tokens_dict(theme_dict)
        out_mp4 = tmp_path / f"tnr_{theme_id}.mp4"
        out_kf = tmp_path / f"tnr_{theme_id}_kf.png"
        dom_styles: dict[str, Any] = {}

        def _capture_dom(page: Any, _sink: dict[str, Any] = dom_styles) -> dict[str, Any]:
            info = page.evaluate(
                """() => {
                    const diffEl = document.getElementById('tnr-diff-list');
                    const termEl = document.getElementById('xterm-container');
                    const csDiff = getComputedStyle(diffEl);
                    const csTerm = getComputedStyle(termEl);
                    return {
                        theme: document.documentElement.dataset.theme,
                        polarity: document.documentElement.dataset.polarity,
                        diffBg: csDiff.backgroundColor,
                        diffColor: csDiff.color,
                        termBg: csTerm.backgroundColor,
                    };
                }"""
            )
            _sink.update(info)
            return info

        res = pw_renderer.render_web_scene(
            html,
            out_mp4=out_mp4,
            duration_s=0.5,
            width_px=1280,
            height_px=720,
            fps=2,
            tokens=tokens_dict,
            data=spec,
            out_keyframe_png=out_kf,
            keyframe_t_s=0.4,
            gate_c_fn=_capture_dom,
        )
        assert out_mp4.is_file() and out_mp4.stat().st_size > 0
        assert out_kf.is_file()
        assert dom_styles["theme"] == theme_id
        assert dom_styles["polarity"] == "light_paper"

        exp_rgb_css = f"rgb({expected_code_bg[0]}, {expected_code_bg[1]}, {expected_code_bg[2]})"
        assert dom_styles["diffBg"] == exp_rgb_css
        assert dom_styles["termBg"] == exp_rgb_css

        # Verify actual rendered pixels in terminal_pane & outer margin
        with Image.open(out_kf) as im:
            rgb = np.asarray(im.convert("RGB"), dtype=np.uint8)
        h, w = rgb.shape[:2]
        # Outer light-paper stage border
        outer_luma = float(_rec709_luma_u8(rgb[:20, :120]).mean())
        assert outer_luma > 0.84

        # Sample inside terminal_pane anchor (lower empty terminal rows)
        tbox = res["anchors"]["terminal_pane"]
        tx0 = round((tbox["x"] + tbox["w"] * 0.55) * w)
        tx1 = round((tbox["x"] + tbox["w"] * 0.90) * w)
        ty0 = round((tbox["y"] + tbox["h"] * 0.55) * h)
        ty1 = round((tbox["y"] + tbox["h"] * 0.85) * h)
        term_med = np.median(rgb[ty0:ty1, tx0:tx1].reshape(-1, 3), axis=0)
        assert (
            float(np.linalg.norm(term_med - np.array(expected_code_bg, dtype=np.float32))) <= 12.0
        )
        term_luma = float(_rec709_luma_u8(rgb[ty0:ty1, tx0:tx1]).mean())
        if is_dark_inset:
            assert term_luma < 0.25
        else:
            assert term_luma > 0.82


# ===========================================================================
# 4. world_3d_orbit.html — GLSL `uIsLight` Shader Rendering via Playwright
# ===========================================================================


@pytest.mark.parametrize(("theme_id", "canvas_hex", "_ink_hex"), LIGHT_THEMES)
def test_world_3d_orbit_light_paper_glsl_shader_renders_cleanly(
    tmp_path: Path,
    pw_renderer: ra.PlaywrightCardRenderer,
    theme_id: str,
    canvas_hex: str,
    _ink_hex: str,
) -> None:
    """world_3d_orbit.html uses uIsLight mix() shader with 0 JS/console errors & light ground."""
    spec = {
        "title": "Evaluation Campus Topology",
        "kicker": "3D ARCHITECTURAL VIEW",
        "scene_mode": "district",
        "duration_s": 1.0,
    }
    html = ra.compile_web_scene_template(
        "world_3d_orbit",
        spec,
        width_px=1280,
        height_px=720,
        theme=theme_id,
    )
    assert "uniform float uIsLight;" in html
    assert "mix(slateCol, paperCol, uIsLight)" in html

    theme_dict = ctl_tokens.load_theme_dict(theme_id)
    tokens_dict = ctl_tokens.compile_tokens_dict(theme_dict)
    anchors = ra._resolve_web_scene_anchors(None, duration_s=1.0, fps=10, spec=spec)

    browser = pw_renderer._ensure_browser()
    context = browser.new_context(viewport={"width": 1280, "height": 720}, device_scale_factor=1)
    page = context.new_page()
    page_errors: list[str] = []
    console_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    page.on(
        "console",
        lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
    )
    page.add_init_script(
        ra._build_seam_b_init_script(
            mode="render",
            tokens=tokens_dict,
            data=spec,
            anchors=anchors,
        )
    )
    pw_renderer._install_ctl_virtual_route(
        page,
        html=html,
        tokens_dict=tokens_dict,
    )

    shot_path = tmp_path / f"world_3d_orbit_{theme_id}.png"
    try:
        page.goto(f"{ra.CTL_VIRTUAL_ORIGIN}/index.html", wait_until="load")
        page.evaluate("() => document.fonts.ready")
        page.evaluate(
            "async () => { if (window.__ctlReady) await Promise.resolve(window.__ctlReady); }"
        )
        page.evaluate("async () => { await Promise.resolve(window.__ctlSetTime(0.55)); }")

        runtime_state = page.evaluate(
            """() => ({
                theme: document.documentElement.dataset.theme,
                polarity: document.documentElement.dataset.polarity,
                isLight: window.__ctlTheme ? window.__ctlTheme.isLight() : null,
                hasWebGL: !!document.getElementById('world-canvas'),
            })"""
        )
        page.screenshot(path=str(shot_path), type="png", animations="disabled")
    finally:
        page.close()
        context.close()

    assert page_errors == [], f"JS pageerror(s) in world_3d_orbit ({theme_id}): {page_errors}"
    assert console_errors == [], (
        f"Console error(s) in world_3d_orbit ({theme_id}): {console_errors}"
    )
    assert runtime_state["theme"] == theme_id
    assert runtime_state["polarity"] == "light_paper"
    assert runtime_state["isLight"] is True

    with Image.open(shot_path) as im:
        rgb = np.asarray(im.convert("RGB"), dtype=np.uint8)

    luma = _rec709_luma_u8(rgb)
    # Non-blank 3D scene rendered onto bright warm light-paper ground with zero dark blowout
    assert float(np.std(rgb.astype(np.float32))) > 5.0
    assert float(luma.mean()) >= 0.72
    dark_pixel_frac = float((luma < 0.15).mean())
    assert dark_pixel_frac < 0.05

    # Ground horizon strip matches light-paper canvas/fog hue (warm archival paper, not dark/blue)
    canvas_rgb = np.array(_hex_to_rgb(canvas_hex), dtype=np.float32)
    edge_rgb = np.array(_hex_to_rgb(theme_dict["surfaces"]["canvas_edge"]), dtype=np.float32)
    horizon_med = np.median(rgb[240:320, 40:180].reshape(-1, 3), axis=0)
    dist_to_paper = min(
        float(np.linalg.norm(horizon_med - canvas_rgb)),
        float(np.linalg.norm(horizon_med - edge_rgb)),
    )
    assert dist_to_paper <= 20.0


# ===========================================================================
# 5. Light-Paper 33^3 .cube LUT + FFmpeg lut3d, Omni Fallbacks & Matte Relight
# ===========================================================================


@pytest.mark.parametrize(("theme_id", "canvas_hex", "ink_hex"), LIGHT_THEMES)
def test_light_paper_cube_lut_and_ffmpeg_lut3d_preserves_whites_and_ink(
    tmp_path: Path,
    theme_id: str,
    canvas_hex: str,
    ink_hex: str,
) -> None:
    """33^3 light-paper .cube LUT + real FFmpeg lut3d preserves paper whites & velvety ink floor."""
    cube_a = tmp_path / f"{theme_id}_a.cube"
    cube_b = tmp_path / f"{theme_id}_b.cube"
    meta_a = gm.compile_book_unifier_cube(cube_a, theme=theme_id)
    meta_b = gm.compile_book_unifier_cube(cube_b, theme=theme_id)

    theme = schemas.load_theme_manifest(theme_id)
    assert meta_a["sha256"] == meta_b["sha256"]
    assert meta_a["lut_size"] == 33
    assert meta_a["entry_count"] == 33**3
    assert meta_a["polarity"] == "light_paper"
    assert tuple(meta_a["lut_floor_rgb"]) == theme.baker.lut_floor_rgb
    assert tuple(meta_a["lut_ceil_rgb"]) == theme.baker.lut_ceil_rgb

    ffmpeg_bin = shutil.which("ffmpeg")
    assert ffmpeg_bin is not None
    assert rs.ffmpeg_has_filter("lut3d", ffmpeg_bin=ffmpeg_bin), "FFmpeg lut3d filter required"

    # Build 4-column test swatch PNG: pure black | theme ink | theme paper | pure white
    ink_rgb = _hex_to_rgb(ink_hex)
    paper_rgb = _hex_to_rgb(canvas_hex)
    swatch = np.zeros((64, 256, 3), dtype=np.uint8)
    swatch[:, 0:64] = (0, 0, 0)
    swatch[:, 64:128] = ink_rgb
    swatch[:, 128:192] = paper_rgb
    swatch[:, 192:256] = (255, 255, 255)
    in_png = tmp_path / f"{theme_id}_swatch_in.png"
    out_png = tmp_path / f"{theme_id}_swatch_out.png"
    Image.fromarray(swatch, mode="RGB").save(in_png, format="PNG")

    escaped = rs._escape_ffmpeg_filter_path(cube_a)
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(in_png),
            "-vf",
            f"lut3d=file='{escaped}':interp=tetrahedral",
            "-frames:v",
            "1",
            str(out_png),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"FFmpeg lut3d failed: {proc.stderr}"

    with Image.open(out_png) as im:
        graded = np.asarray(im.convert("RGB"), dtype=np.float32)

    black_out = graded[32, 32]
    ink_out = graded[32, 96]
    paper_out = graded[32, 160]
    white_out = graded[32, 224]

    # Pure black lifts to theme velvety ink floor (zero crush below 0.04 luma)
    assert float(np.linalg.norm(black_out - np.array(ink_rgb, dtype=np.float32))) <= 4.0
    assert float(_rec709_luma_u8(black_out[None, None, :]).mean()) >= 0.04

    # Theme ink stays crisp & faithful
    assert float(np.linalg.norm(ink_out - np.array(ink_rgb, dtype=np.float32))) <= 5.0

    # Paper whites (#F3EFE6 / #F6F3EC) are NOT crushed and stay warm & bright
    assert float(np.linalg.norm(paper_out - np.array(paper_rgb, dtype=np.float32))) <= 6.0
    assert float(_rec709_luma_u8(paper_out[None, None, :]).mean()) >= 0.90

    # Pure #FFFFFF softens cleanly into warm paper ceiling
    assert float(np.linalg.norm(white_out - np.array(paper_rgb, dtype=np.float32))) <= 4.0


@pytest.mark.parametrize(
    ("theme_id", "expected_transition"),
    (
        ("engineering_vellum", "ink_wipe"),
        ("editorial_broadsheet", "paper_dissolve"),
    ),
)
def test_omni_fallback_ink_wipe_and_paper_dissolve_exact_endpoints(
    tmp_path: Path,
    theme_id: str,
    expected_transition: str,
) -> None:
    """ink_wipe & paper_dissolve Omni fallback MP4s emit exact MAE==0.0 endpoints & real H.264."""
    theme = schemas.load_theme_manifest(theme_id)
    assert theme.postprod.omni_fallback_transition == expected_transition

    paper_rgb = _hex_to_rgb(theme.surfaces.canvas_bg)
    primary_rgb = _hex_to_rgb(theme.accents.primary)
    positive_rgb = _hex_to_rgb(theme.accents.positive)

    first_img = Image.new("RGB", (1280, 720), paper_rgb)
    ImageDraw.Draw(first_img).rectangle([160, 160, 560, 560], fill=primary_rgb)

    last_img = Image.new("RGB", (1280, 720), paper_rgb)
    ImageDraw.Draw(last_img).rectangle([720, 160, 1120, 560], fill=positive_rgb)

    # Spy on raw RGB24 frames piped into real FFmpeg to prove exact MAE == 0.0 on first & last frame
    captured_raw_frames: list[bytes] = []
    real_popen = subprocess.Popen

    class _SpyStdin:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def write(self, data: bytes) -> int:
            captured_raw_frames.append(data)
            return int(self._inner.write(data))

        def close(self) -> None:
            self._inner.close()

    def _spy_popen(*args: Any, **kwargs: Any) -> Any:
        proc = real_popen(*args, **kwargs)
        if proc.stdin is not None:
            proc.stdin = _SpyStdin(proc.stdin)
        return proc

    out_mp4 = tmp_path / f"omni_{theme_id}_{expected_transition}.mp4"
    with patch.object(gm.subprocess, "Popen", side_effect=_spy_popen):
        frame_count, mid_keyframe = gm._render_omni_fallback_mp4(
            out_mp4,
            first_img=first_img,
            last_img=last_img,
            mode="first_last_interp",
            duration_s=0.6,
            resolution="720p",
            fps=10,
            theme=theme_id,
        )
    assert frame_count == 6
    assert len(captured_raw_frames) == 6
    assert out_mp4.is_file() and out_mp4.stat().st_size > 0

    # Exact raw RGB endpoint verification: MAE == 0.0 on frame 0 & final frame
    raw_f0 = np.frombuffer(captured_raw_frames[0], dtype=np.uint8).reshape(720, 1280, 3)
    raw_fl = np.frombuffer(captured_raw_frames[-1], dtype=np.uint8).reshape(720, 1280, 3)
    raw_f0_mae = float(
        np.mean(np.abs(raw_f0.astype(np.float32) - np.asarray(first_img, dtype=np.float32))) / 255.0
    )
    raw_fl_mae = float(
        np.mean(np.abs(raw_fl.astype(np.float32) - np.asarray(last_img, dtype=np.float32))) / 255.0
    )
    assert raw_f0_mae == 0.0
    assert raw_fl_mae == 0.0

    # Verify decoded H.264 MP4 endpoints stay tightly within Omni Gate B.5 MAE budget
    f0_mae, fl_mae = gm.compute_video_endpoint_mae(
        out_mp4,
        first_img,
        last_img,
        theme=theme_id,
    )
    assert fl_mae is not None
    assert f0_mae <= 0.015
    assert fl_mae <= 0.015

    f0_dec = _extract_mp4_frame(out_mp4, frame_index=0)
    fl_dec = _extract_mp4_frame(out_mp4, frame_index=frame_count - 1)
    assert (
        float(np.mean(np.abs(f0_dec[300:400, 300:400].astype(np.float32) - np.array(primary_rgb))))
        <= 10.0
    )
    assert (
        float(np.mean(np.abs(fl_dec[300:400, 850:950].astype(np.float32) - np.array(positive_rgb))))
        <= 10.0
    )

    # Midframe genuinely transitions between first & last (not stuck on either endpoint)
    mid_arr = np.asarray(mid_keyframe, dtype=np.float32)
    diff_f0 = float(np.mean(np.abs(mid_arr - np.asarray(first_img, dtype=np.float32))))
    diff_fl = float(np.mean(np.abs(mid_arr - np.asarray(last_img, dtype=np.float32))))
    assert diff_f0 > 1.0
    assert diff_fl > 1.0


@pytest.mark.parametrize(("theme_id", "canvas_hex", "_ink_hex"), LIGHT_THEMES)
def test_normal_relight_matte_studio_defaults_light_paper(
    theme_id: str,
    canvas_hex: str,
    _ink_hex: str,
) -> None:
    """Light-paper normal_relight enforces matte studio defaults (ambient=0.90, specular=0.04)."""
    theme = schemas.load_theme_manifest(theme_id)
    assert theme.sub_engines.relight_ambient_floor == pytest.approx(0.90)
    assert theme.sub_engines.relight_specular == pytest.approx(0.04)
    assert theme.sub_engines.relight_light_hex == "#FFF8EC"
    assert gm.NORMAL_RELIGHT_DEFAULTS["light_paper"]["ambient"] == pytest.approx(0.90)
    assert gm.NORMAL_RELIGHT_DEFAULTS["light_paper"]["specular_strength"] == pytest.approx(0.04)

    base = _make_light_paper_illustration(
        theme_id,
        width=288,
        height=180,
        paper_rgb=_hex_to_rgb(canvas_hex),
    )
    # Flat camera-facing normal map (R=128, G=128, B=255 -> N=(0, 0, 1))
    normal_map = Image.new("RGB", (288, 180), (128, 128, 255))

    relit_default = gm.render_normal_relight_frame(base, normal_map, theme=theme_id)
    relit_low_req = gm.render_normal_relight_frame(base, normal_map, theme=theme_id, ambient=0.25)

    arr_def = np.asarray(relit_default, dtype=np.uint8)
    arr_low = np.asarray(relit_low_req, dtype=np.uint8)
    # 0.90 ambient floor clamps ambient=0.25 to exact 0.90 output
    assert np.array_equal(arr_def, arr_low)
    # Matte paper outer margin stays bright & un-crushed
    assert float(_rec709_luma_u8(arr_def[:14, :14]).mean()) >= 0.85

    with pytest.raises(ValueError, match="depth_parallax_px"):
        gm.render_normal_relight_frame(base, normal_map, theme=theme_id, depth_parallax_px=8.0)


# ===========================================================================
# 6. Dynamic Matplotlib rcParams + Colormaps + PNG Render & D2 Preamble / Fonts
# ===========================================================================


@pytest.mark.parametrize(("theme_id", "_canvas_hex", "ink_hex"), LIGHT_THEMES)
def test_mpl_rcparams_colormap_and_real_png_render_light_paper(
    tmp_path: Path,
    theme_id: str,
    _canvas_hex: str,
    ink_hex: str,
) -> None:
    """build_mpl_rcparams + _register_theme_colormap + real Matplotlib PNG render on light paper."""
    import matplotlib

    theme = schemas.load_theme_manifest(theme_id)
    rc = ra.build_mpl_rcparams(theme_id)
    assert rc["axes.facecolor"] == theme.surfaces.surface
    assert rc["text.color"] == ink_hex
    assert rc["axes.labelcolor"] == ink_hex
    assert rc["xtick.color"] == theme.surfaces.text_muted
    assert rc["font.sans-serif"][0] == "IBM Plex Sans"
    assert rc["font.monospace"][0] == "IBM Plex Mono"
    assert rc["savefig.transparent"] is True

    active_cmap_name = ra._register_theme_colormap(theme_id)
    assert active_cmap_name == f"ctl_{theme_id}_seq"
    for expected_name in (
        "ctl_engineering_vellum_seq",
        "ctl_editorial_broadsheet_seq",
        "ctl_warm_chalkboard_seq",
        "ctl_theme_seq",
    ):
        assert expected_name in matplotlib.colormaps

    cmap = matplotlib.colormaps["ctl_theme_seq"]
    low_rgba = np.array(cmap(0.0)[:3]) * 255.0
    hi_rgba = np.array(cmap(1.0)[:3]) * 255.0
    exp_low = np.array(_hex_to_rgb(theme.sub_engines.mpl_colormap_stops[0]), dtype=np.float32)
    exp_hi = np.array(_hex_to_rgb(theme.sub_engines.mpl_colormap_stops[-1]), dtype=np.float32)
    assert float(np.linalg.norm(low_rgba - exp_low)) <= 2.0
    assert float(np.linalg.norm(hi_rgba - exp_hi)) <= 2.0

    # 1. Render transparent-overlay line chart on light paper (dark ink strokes + primary curve)
    out_line_png = tmp_path / f"mpl_line_{theme_id}.png"
    meta_line = ra._render_mpl_chart_asset(
        spec={
            "chart_type": "multi_panel_bar_line",
            "title": "Agreement Under Class Skew",
            "height_px": 420,
            "panels": [
                {
                    "kind": "line",
                    "title": "Cohen's Kappa",
                    "xlabel": "Positive Rate",
                    "ylabel": "Kappa",
                    "anchor_id": "kappa_panel",
                    "x": [0.5, 0.7, 0.9, 0.98],
                    "y": [0.81, 0.74, 0.56, 0.25],
                }
            ],
        },
        width_px=720,
        dpr=2,
        out_png=out_line_png,
        templates_dir=ra.resolve_templates_dir(),
        fonts_dir=ra.resolve_fonts_dir(),
        theme=theme_id,
    )
    assert out_line_png.is_file()
    assert "kappa_panel" in meta_line["anchors"]

    with Image.open(out_line_png) as im:
        rgba = np.asarray(im.convert("RGBA"), dtype=np.uint8)
    # Transparent figure outer corner so chart composites seamlessly over light paper canvas
    assert int(rgba[0, 0, 3]) == 0
    # Opaque ink / primary line pixels are dark (light-paper polarity, NOT white chalk text!)
    opaque_rgb = rgba[rgba[..., 3] >= 220][..., :3]
    assert opaque_rgb.size > 0
    assert float(_rec709_luma_u8(opaque_rgb).mean()) < 0.45

    # 2. Render heatmap using active ctl_{theme_id}_seq colormap and verify low/high stops in pixels
    out_hm_png = tmp_path / f"mpl_heatmap_{theme_id}.png"
    meta_hm = ra._render_mpl_chart_asset(
        spec={
            "chart_type": "heatmap",
            "title": "Calibration Grid",
            "height_px": 420,
            "values": [[0.0, 0.5], [0.5, 1.0]],
            "annot": False,
            "cbar": False,
            "vmin": 0.0,
            "vmax": 1.0,
        },
        width_px=560,
        dpr=2,
        out_png=out_hm_png,
        templates_dir=ra.resolve_templates_dir(),
        fonts_dir=ra.resolve_fonts_dir(),
        theme=theme_id,
    )
    assert out_hm_png.is_file()
    with Image.open(out_hm_png) as im:
        hm_rgba = np.asarray(im.convert("RGBA"), dtype=np.uint8)
    hh, hw = hm_rgba.shape[:2]
    pbox = meta_hm["anchors"]["plot_area"]
    # Top-left cell (value=0.0) renders in light-paper low stop; bottom-right (1.0) in dark ink stop
    tl_px = hm_rgba[
        round((pbox["y"] + pbox["h"] * 0.25) * hh),
        round((pbox["x"] + pbox["w"] * 0.25) * hw),
        :3,
    ].astype(np.float32)
    br_px = hm_rgba[
        round((pbox["y"] + pbox["h"] * 0.75) * hh),
        round((pbox["x"] + pbox["w"] * 0.75) * hw),
        :3,
    ].astype(np.float32)
    assert float(np.linalg.norm(tl_px - exp_low)) <= 6.0
    assert float(np.linalg.norm(br_px - exp_hi)) <= 6.0


@pytest.mark.parametrize(
    ("theme_id", "expected_d2_id", "expected_sketch"),
    (
        ("engineering_vellum", 0, "true"),
        ("editorial_broadsheet", 103, "false"),
    ),
)
def test_d2_preamble_and_ibm_plex_mono_font_flags_light_paper(
    theme_id: str,
    expected_d2_id: int,
    expected_sketch: str,
) -> None:
    """build_d2_preamble & _resolve_d2_font_flags bind light theme styling + IBMPlexMono."""
    theme_dict = ctl_tokens.load_theme_dict(theme_id)
    preamble = ra.build_d2_preamble(theme_dict)

    assert f"theme-id: {expected_d2_id}" in preamble
    assert f"sketch: {expected_sketch}" in preamble
    assert theme_dict["surfaces"]["surface_elevated"] in preamble
    assert theme_dict["surfaces"]["text_primary"] in preamble
    assert theme_dict["accents"]["primary"] in preamble
    assert theme_dict["accents"]["negative"] in preamble

    fonts_dir = ra.resolve_fonts_dir()
    flags = ra._resolve_d2_font_flags(fonts_dir, theme_dict)
    joined = " ".join(flags)
    assert any(
        f.startswith("--font-regular=") and f.endswith("IBMPlexSans-Regular.ttf") for f in flags
    )
    assert any(f.startswith("--font-bold=") and f.endswith("IBMPlexSans-Bold.ttf") for f in flags)
    assert any(
        f.startswith("--font-semibold=") and f.endswith("IBMPlexSans-SemiBold.ttf") for f in flags
    )
    assert any(
        f.startswith("--font-mono=") and f.endswith("IBMPlexMono-Regular.ttf") for f in flags
    )
    assert "JetBrainsMonoNL" not in joined


# ===========================================================================
# 7. compile_shorts.py — 4x4 Box-Blur SHORT_ART_COVERAGE
# ===========================================================================


@pytest.mark.parametrize("theme_id", ALL_THEMES)
def test_short_art_coverage_rejects_blank_canvas_with_4lsb_grain_all_themes(
    theme_id: str,
) -> None:
    """4x4 box-blur SHORT_ART_COVERAGE rejects 100% blank canvas with +-4 LSB procedural grain."""
    theme = ctl_tokens.load_theme_dict(theme_id)
    bg_rgb = np.array(_hex_to_rgb(theme["surfaces"]["canvas_bg"]), dtype=np.int16)

    rng = np.random.default_rng(2027)
    noise = rng.integers(-4, 5, size=(640, 360, 3), dtype=np.int16)
    blank_grain = np.clip(bg_rgb[None, None, :] + noise, 0, 255).astype(np.uint8)

    for kwargs in ({"polarity": theme["polarity"]}, {"theme": theme_id}):
        res = compile_shorts.analyze_short_art_coverage_array(blank_grain, **kwargs)
        assert res["gate"] == "SHORT_ART_COVERAGE"
        assert res["passed"] is False, (
            f"Blank +-4 LSB grained {theme_id} canvas must be REJECTED by 4x4 box-blur "
            f"SHORT_ART_COVERAGE ({kwargs}), got {res}"
        )
        assert res["blank_void_ratio"] > 0.90
        assert res["outside_luma_std"] < 1.5


@pytest.mark.parametrize("theme_id", ALL_THEMES)
def test_short_art_coverage_passes_real_foreground_artwork_all_themes(
    theme_id: str,
) -> None:
    """Real theme-native foreground artwork in outer bleed zones passes SHORT_ART_COVERAGE."""
    theme = ctl_tokens.load_theme_dict(theme_id)
    bg_rgb = _hex_to_rgb(theme["surfaces"]["canvas_bg"])
    ink_rgb = _hex_to_rgb(theme["surfaces"]["text_primary"])
    primary_rgb = _hex_to_rgb(theme["accents"]["primary"])
    positive_rgb = _hex_to_rgb(theme["accents"]["positive"])
    negative_rgb = _hex_to_rgb(theme["accents"]["negative"])

    w, h = 360, 640
    img = Image.new("RGB", (w, h), bg_rgb)
    draw = ImageDraw.Draw(img)

    # Rich structural artwork across top, right, and bottom outer bleed zones
    for y in range(12, 92, 16):
        draw.line([(16, y), (w - 16, y + 8)], fill=primary_rgb, width=4)
    for y in range(424, h - 16, 20):
        draw.rectangle([20, y, w - 20, y + 9], fill=positive_rgb, outline=ink_rgb, width=2)
    for y in range(100, 420, 28):
        draw.ellipse([w - 58, y, w - 12, y + 20], fill=negative_rgb, outline=ink_rgb, width=2)

    arr = np.asarray(img, dtype=np.uint8)
    res = compile_shorts.analyze_short_art_coverage_array(
        arr,
        polarity=theme["polarity"],
    )
    assert res["gate"] == "SHORT_ART_COVERAGE"
    assert res["passed"] is True, f"Real foreground artwork on {theme_id} should PASS: {res}"
    assert res["blank_void_ratio"] <= 0.50
    assert res["outside_luma_std"] >= 1.5


# ===========================================================================
# 8. export_explorable.py — 3-Theme Self-Contained HTML <= 2.5 MB & Zero CDN
# ===========================================================================


@pytest.mark.parametrize("theme_id", ALL_THEMES)
def test_export_explorable_single_file_size_zero_cdn_and_playwright_qa(
    tmp_path: Path,
    pw_renderer: ra.PlaywrightCardRenderer,
    theme_id: str,
) -> None:
    """Single-file explorable HTML is <= 2.5 MB, zero-CDN, embeds all 3 themes & passes QA."""
    ws = _build_explorable_workspace(tmp_path, theme_id)
    summary = ee.export_explorable(
        ws,
        theme=theme_id,
        renderer=pw_renderer,
    )

    out_html = Path(summary["out_path"])
    assert out_html.is_file()
    assert summary["theme_id"] == theme_id
    assert summary["within_2_5mb_cap"] is True
    assert summary["size_bytes"] <= ee.MAX_SINGLE_FILE_BYTES  # <= 2.5 MB (2,621,440 B)
    assert set(summary["available_themes"]) == set(ALL_THEMES)

    html_text = out_html.read_text(encoding="utf-8")
    assert f'data-theme="{theme_id}"' in html_text
    # Zero external CDN scripts or stylesheets
    assert not re.search(r'<script[^>]+src=["\']https?://', html_text, flags=re.IGNORECASE)
    assert not re.search(r'<link[^>]+href=["\']https?://', html_text, flags=re.IGNORECASE)

    # Embedded 3-theme switcher presets cover all 3 canonical themes
    for tid in ALL_THEMES:
        assert f'data-theme-choice="{tid}"' in html_text
        t_bg = ctl_tokens.load_theme_dict(tid)["surfaces"]["canvas_bg"]
        assert t_bg in html_text

    # Dual-viewport Playwright QA passed with zero JS/console errors & zero external requests
    qa = summary["qa_report"]
    assert qa is not None and qa["passed"] is True
    for vp_name, vp_rep in qa["viewports"].items():
        assert vp_rep["passed"] is True, f"Viewport {vp_name} failed on {theme_id}: {vp_rep}"
        assert vp_rep["console_errors"] == []
        assert vp_rep["page_errors"] == []
        assert vp_rep["external_requests"] == []


def test_export_explorable_client_theme_switcher_toggles_all_three_themes_live(
    tmp_path: Path,
    pw_renderer: ra.PlaywrightCardRenderer,
) -> None:
    """Clicking the embedded 3-theme switcher toggles DOM theme, polarity & --ctl-bg-canvas live."""
    ws = _build_explorable_workspace(tmp_path, "engineering_vellum")
    summary = ee.export_explorable(ws, theme="engineering_vellum", skip_qa=True)
    html_path = Path(summary["out_path"])

    browser = pw_renderer._ensure_browser()
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
    page = ctx.new_page()
    page_errors: list[str] = []
    console_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    page.on(
        "console",
        lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
    )

    try:
        page.goto(html_path.as_uri(), wait_until="load")
        for target_tid, expected_pol, expected_bg in (
            ("editorial_broadsheet", "light_paper", "#F6F3EC"),
            ("warm_chalkboard", "dark_matte", "#19231F"),
            ("engineering_vellum", "light_paper", "#F3EFE6"),
        ):
            page.locator(f'button.exp-theme-btn[data-theme-choice="{target_tid}"]').click()
            state = page.evaluate(
                """() => ({
                    theme: document.documentElement.dataset.theme,
                    polarity: document.documentElement.dataset.polarity,
                    bg: getComputedStyle(document.documentElement)
                        .getPropertyValue('--ctl-bg-canvas').trim().toUpperCase(),
                })"""
            )
            assert state["theme"] == target_tid
            assert state["polarity"] == expected_pol
            assert state["bg"] == expected_bg
    finally:
        page.close()
        ctx.close()

    assert page_errors == []
    assert console_errors == []


# ===========================================================================
# 9. Step-4 FFmpeg Postprod (`render_scene.py`) & Themed Codas (`assemble.py`)
# ===========================================================================


@pytest.mark.parametrize(("theme_id", "canvas_hex", "_ink_hex"), LIGHT_THEMES)
def test_step4_filtergraph_bloom_hard_disabled_and_light_paper_parameters(
    tmp_path: Path,
    theme_id: str,
    canvas_hex: str,
    _ink_hex: str,
) -> None:
    """Step-4 filtergraph hard-disables bloom even if requested, uses sat=1.02 & paper fades."""
    theme = schemas.load_theme_manifest(theme_id)
    expected_0x = "0x" + canvas_hex.lstrip("#").upper()
    assert rs.theme_edge_fade_hex(theme_id) == expected_0x
    assert theme.postprod.saturation_boost == pytest.approx(1.02)
    assert theme.postprod.enable_bloom is False

    lutrgb = rs.build_book_lut_fallback_lutrgb(theme_id)
    r0, g0, b0 = theme.baker.lut_floor_rgb
    r1, g1, b1 = theme.baker.lut_ceil_rgb
    assert f"clip(val,{r0},{r1})" in lutrgb
    assert f"clip(val,{g0},{g1})" in lutrgb
    assert f"clip(val,{b0},{b1})" in lutrgb

    raw_spec = rs.StreamSpec(
        codec="h264",
        profile="High",
        level=41,
        width=1920,
        height=1080,
        fps=30.0,
        pix_fmt="yuv420p",
        video_track_timescale=30000,
        color_space="bt709",
        has_audio=False,
        duration_s=4.0,
        frame_count=120,
    )
    _, fc = rs.build_step4_filtergraph(
        raw_spec=raw_spec,
        profile=rs.QUALITY_PROFILES["final"],
        saturation=1.02,
        enable_bloom=True,  # Must be hard-ignored and forced OFF
        edge_fade_in_s=0.25,
        edge_fade_out_s=0.25,
        theme=theme_id,
    )
    assert "gblur" not in fc
    assert "blend=all_mode=screen" not in fc
    assert "eq=saturation=1.02" in fc
    assert f"fade=t=in:st=0:d=0.250000:color={expected_0x}" in fc
    assert f"color={expected_0x}" in fc

    # Even if project.json sets enable_bloom=True, _resolve_project_render_defaults forces False
    ws = tmp_path / f"ws_{theme_id}"
    ws.mkdir(parents=True, exist_ok=True)
    now = datetime(2027, 1, 1, 12, 0, 0, tzinfo=UTC)
    proj = schemas.ProjectManifest(
        book_id="test_book",
        chapter_id="ch01",
        chapter_title="Test Chapter",
        created_at=now,
        updated_at=now,
        config=schemas.ProjectConfig(theme_id=theme_id, enable_bloom=True),
    )
    schemas.save_json_atomic(ws / "project.json", proj)
    defaults = rs._resolve_project_render_defaults(ws)
    assert defaults["theme_id"] == theme_id
    assert defaults["enable_bloom"] is False
    assert defaults["saturation_boost"] == pytest.approx(1.02)


@pytest.mark.parametrize(("theme_id", "canvas_hex", "_ink_hex"), LIGHT_THEMES)
def test_step4_real_ffmpeg_render_light_paper_zero_black_flash(
    tmp_path: Path,
    theme_id: str,
    canvas_hex: str,
    _ink_hex: str,
) -> None:
    """Real Step-4 FFmpeg render fades from/to warm light paper with zero black flash on frame 0."""
    ffmpeg_bin = shutil.which("ffmpeg")
    assert ffmpeg_bin is not None

    theme = schemas.load_theme_manifest(theme_id)
    paper_0x = "0x" + canvas_hex.lstrip("#").upper()
    accent_0x = "0x" + theme.accents.primary.lstrip("#").upper()

    raw_mp4 = tmp_path / f"raw_{theme_id}.mp4"
    out_mp4 = tmp_path / f"step4_{theme_id}.mp4"

    # Synthesize 1.0s 320x180 15fps light-paper scene with centered primary accent bar
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c={paper_0x}:s=320x180:r=15:d=1.0",
            "-vf",
            f"drawbox=x=100:y=50:w=120:h=80:color={accent_0x}:t=fill,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            str(raw_mp4),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"raw MP4 synthesis failed: {proc.stderr}"

    profile = dict(rs.QUALITY_PROFILES["draft"])
    spec_out = rs._normalize_video_with_ffmpeg(
        raw_mp4,
        out_mp4,
        profile=profile,
        saturation=1.02,
        enable_bloom=True,  # Hard-enforced OFF
        edge_fade_in_s=0.25,
        edge_fade_out_s=0.25,
        theme=theme_id,
    )
    assert out_mp4.is_file()
    assert spec_out.frame_count >= 12

    # Frame 0 MUST dip to warm paper (#F3EFE6 / #F6F3EC), NEVER black!
    paper_rgb = np.array(_hex_to_rgb(canvas_hex), dtype=np.float32)
    f0 = _extract_mp4_frame(out_mp4, frame_index=0)
    f0_mean = f0.astype(np.float32).mean(axis=(0, 1))
    assert float(_rec709_luma_u8(f0).mean()) >= 0.90
    assert int(f0.min()) >= 215
    assert float(np.linalg.norm(f0_mean - paper_rgb)) <= 6.0

    # Mid-frame preserves both light paper margin and primary accent bar
    f_mid = _extract_mp4_frame(out_mp4, frame_index=7)
    assert float(_rec709_luma_u8(f_mid[:20, :40]).mean()) >= 0.90
    accent_rgb = np.array(_hex_to_rgb(theme.accents.primary), dtype=np.float32)
    bar_mean = f_mid[75:105, 130:190].astype(np.float32).mean(axis=(0, 1))
    assert float(np.linalg.norm(bar_mean - accent_rgb)) <= 16.0


@pytest.mark.parametrize(("theme_id", "canvas_hex", "_ink_hex"), LIGHT_THEMES)
def test_assemble_themed_coda_and_fallback_saturation_light_paper(
    tmp_path: Path,
    theme_id: str,
    canvas_hex: str,
    _ink_hex: str,
) -> None:
    """assemble.py pure-FFmpeg coda renders warm paper (zero black flash) & sat=1.02 fallback."""
    coda_mp4 = tmp_path / f"coda_{theme_id}.mp4"
    assemble._generate_pure_ffmpeg_themed_coda(
        coda_mp4,
        quality="draft",
        coda_frames=15,
        theme=theme_id,
    )
    assert coda_mp4.is_file() and coda_mp4.stat().st_size > 0

    paper_rgb = np.array(_hex_to_rgb(canvas_hex), dtype=np.float32)
    f0 = _extract_mp4_frame(coda_mp4, frame_index=0)
    f_mid = _extract_mp4_frame(coda_mp4, frame_index=7)
    for frame in (f0, f_mid):
        assert float(_rec709_luma_u8(frame).mean()) >= 0.90
        assert float(np.linalg.norm(frame.astype(np.float32).mean(axis=(0, 1)) - paper_rgb)) <= 8.0

    # Verify fallback video filtergraph applies light-paper saturation_boost=1.02 for ungraded scene
    probe = assemble.probe_video_clip(coda_mp4, expected_fps=15)
    sb_scene = schemas.StoryboardScene(
        scene_id="scene_01_light",
        scene_index=1,
        act="act1_hook",
        title="Light Paper Scene",
        chapter_marker_label="1. Light Paper Scene",
        visual_modality="manim",
        estimated_duration_sec=1.0,
        active_palette_keys=["kappa"],
        source_grounding=schemas.SourceGrounding(source_pages=[1]),
        canvas_entry_state="Light paper canvas",
        canvas_exit_state="Light paper canvas",
        audio_manifest_ref="03_audio/scene_01_light_audio_manifest.json",
        beats=[
            schemas.StoryboardBeat(
                beat_id="s01_b01",
                tts_chunk_id="s01_chunk_01",
                pedagogical_intent="Test beat",
                audio_track=schemas.BeatAudioTrack(
                    spoken_text="Verify light paper grading.",
                    caption_text="Verify light paper grading.",
                    style_cue="exposition",
                    estimated_speech_sec=1.0,
                ),
                visual_track=schemas.BeatVisualTrack(
                    on_screen_text_max_words=6,
                    visual_events=[schemas.VisualEvent(trigger="beat_start", action="Show")],
                ),
            )
        ],
    )
    ungraded_meta = schemas.RenderMeta(
        scene_id="scene_01_light",
        quality="draft_480p15",
        artifact_path=str(coda_mp4),
        code_hash="sha256:" + ("a" * 64),
        render_input_hash="sha256:" + ("1" * 64),
        mp4_sha256="sha256:" + ("b" * 64),
        color_graded=False,
        saturation=1.0,
        stream_spec=schemas.StreamSpec(
            codec="h264",
            profile="High",
            level=31,
            width=probe.width,
            height=probe.height,
            fps=15.0,
            pix_fmt="yuv420p",
            video_track_timescale=15360,
            color_space="bt709",
            has_audio=False,
            duration_s=probe.duration_s,
            frame_count=probe.nb_frames,
        ),
        geometry_passed=True,
        geometry_error_count=0,
        has_timing_overrun=False,
        max_overrun_s=0.0,
        render_wall_s=0.5,
    )
    timeline = assemble.ReconciledTimeline(
        quality="draft",
        fps=15,
        samples_per_frame=3200,
        total_frames=probe.nb_frames,
        scenes=[
            assemble.ReconciledScene(
                scene=sb_scene,
                audio_manifest=None,  # type: ignore[arg-type]
                video_probe=probe,
                render_meta=ungraded_meta,
                has_overrun=False,
                total_overrun_s=0.0,
                max_overrun_s=0.0,
                scene_frames=probe.nb_frames,
                global_start_frame=0,
                global_end_frame=probe.nb_frames,
                fps=15,
                beats=[],
            )
        ],
    )
    fc_fallback = assemble.build_fallback_video_filtergraph(timeline, theme=theme_id)
    assert "eq=saturation=1.02," in fc_fallback
