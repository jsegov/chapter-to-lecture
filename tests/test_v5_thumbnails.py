"""Offline test suite for V6 4-Layout Dynamic Thumbnail Studio & render_assets helpers.

Covers core thumbnail packaging invariants plus render_assets.py static viewport & motion hooks:
  1. PlaywrightCardRenderer.render_static_viewport() blocks external URLs and serves ctl.local/**.
  2. PlaywrightCardRenderer.render_motion() supports optional level/gop/timescale (draft & final parity).
  3. Template craft guards across all 4 V6 layouts (big_number_poster, full_bleed_paradox,
     magnified_anomaly, split_reality), _thumb_base.html, and Dual-Mode youtube_feed_sheet.html:
     zero CMU Serif, zero italics, zero sub-48px text, duration-badge clearance, 1920x1080 default
     (dpr=1.5) & 3840x2160 --uhd (dpr=3.0) strictly < 10 MB.
  4. RGBA reuse guard rejects opaque RGB or non-zero corner alpha plates while accepting clean RGBA plates.
  5. Mandatory beat-cited ground truth extraction from director_storyboard.json + Spec 2 ExperimentArtifact.
  6. Refined short-copy title/thumbnail lexical complementarity check (<= 1 anchor bridge token).
  7. Zero-text 16:9 1K/2K NB3 hero generation (Standard + stateless generateContent JSONL --batch,
     NEVER flex), V6 warm_chalkboard BookVisualBible (PLATE_ORDER + cast_poses_rgba.png) + BookMemory
     conditioning, BICUBIC 1920x1080/3840x2160 resize, and SHA-256 caching.
  8. $0.00 localized compositing (es-419, ja-JP) preserving exact hero SHA-256 + 0-word pass-through
     + CJK glyph-tofu check.
  9. Dual VLM Math-Consistency + Watch-Time-Share Gate regression lock on exp1 (s04_b07 kappa=0.48 vs
     "Worse Than a Coin Flip" -> factual_math_check=="FAIL" hard block vs valid s03_b06/s04_b07 pass),
     Gate 1/2 >= 3.4 cohesion calibration, Gate 2 Hook 7.8 --video-uri 0s..35s slice, bounded max-1 retry.
 10. Idempotent youtube_publish_pack.md update preserving Spec 3 explorable/shorts markers & CLI --json.
"""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import gemini_qa
import genmedia_assets
import render_assets as ra
import schemas
import thumbnails as th


@pytest.fixture(autouse=True)
def _offline_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee 100% offline, TeX-free, GEMINI_API_KEY-free test execution."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("CTL_PLUGIN_ROOT", str(REPO_ROOT))
    clean_path = os.pathsep.join(
        p
        for p in os.environ.get("PATH", "").split(os.pathsep)
        if p and not (Path(p) / "latex").exists() and not (Path(p) / "pdflatex").exists()
    )
    monkeypatch.setenv("PATH", clean_path)


@pytest.fixture(scope="module")
def shared_renderer() -> ra.PlaywrightCardRenderer:
    renderer = ra.PlaywrightCardRenderer()
    try:
        yield renderer
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# Fixtures & Helpers
# ---------------------------------------------------------------------------


def _make_png_bytes(
    size: tuple[int, int],
    *,
    mode: str = "RGB",
    color: tuple[int, ...] = (25, 35, 31),
) -> bytes:
    im = Image.new(mode, size, color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_luminous_chalk_hero_bytes(size: tuple[int, int] = (1344, 756)) -> bytes:
    """Synthesize a luminous warm_chalkboard 16:9 NB3 hero passing V6 feed photometry."""
    w, h = size
    im = Image.new("RGB", (w, h), (25, 35, 31))
    draw = ImageDraw.Draw(im)
    # Keep outer 6px dark slate edge & calm top/left bands while drawing generous pastel chalk mass (>=38%)
    draw.rounded_rectangle(
        [round(w * 0.08), round(h * 0.30), round(w * 0.46), round(h * 0.90)],
        radius=max(8, round(w * 0.015)),
        fill=(242, 237, 226),  # #F2EDE2 chalk ivory
        outline=(141, 212, 160),  # #8DD4A0 sage chalk
        width=max(2, round(w * 0.005)),
    )
    draw.rounded_rectangle(
        [round(w * 0.54), round(h * 0.30), round(w * 0.92), round(h * 0.90)],
        radius=max(8, round(w * 0.015)),
        fill=(242, 207, 109),  # #F2CF6D butter ochre chalk
        outline=(250, 169, 155),  # #FAA99B soft coral chalk
        width=max(2, round(w * 0.005)),
    )
    draw.ellipse(
        [round(w * 0.58), round(h * 0.36), round(w * 0.88), round(h * 0.82)],
        fill=(147, 210, 236),  # #93D2EC chalk sky blue
    )
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _write_clean_rgba_plate(path: Path, size: tuple[int, int] = (512, 512)) -> Path:
    """Write a valid luminous chalk RGBA plate with all 4 corners alpha == 0."""
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.zeros((size[1], size[0], 4), dtype=np.uint8)
    pad_y = max(12, size[1] // 16)
    pad_x = max(12, size[0] // 16)
    y0, y1 = pad_y, size[1] - pad_y
    x0, x1 = pad_x, size[0] - pad_x
    arr[y0:y1, x0:x1, :3] = (242, 237, 226)  # #F2EDE2 high-key chalk ivory
    arr[y0:y1, x0:x1, 3] = 255
    mid_y0, mid_y1 = size[1] // 4, (3 * size[1]) // 4
    mid_x0, mid_x1 = size[0] // 4, (3 * size[0]) // 4
    arr[mid_y0:mid_y1, mid_x0:mid_x1, :3] = (242, 207, 109)  # #F2CF6D butter ochre
    Image.fromarray(arr, mode="RGBA").save(path, format="PNG")
    return path


def _build_ch4_storyboard_dict() -> dict[str, Any]:
    """Minimal valid DirectorStoryboard modeling Chapter 4's exact exp1 beats."""

    def _beat(
        beat_id: str,
        chunk_id: str,
        spoken: str,
        caption: str,
        latex_list: list[str] | None = None,
        exp_ref: str | None = None,
    ) -> dict[str, Any]:
        return {
            "beat_id": beat_id,
            "tts_chunk_id": chunk_id,
            "pedagogical_intent": "demonstrate_metric",
            "audio_track": {
                "spoken_text": spoken,
                "caption_text": caption,
                "style_cue": "exposition",
                "visual_hold_s": 0.5,
                "pause_and_ponder": False,
                "estimated_speech_sec": 6.0,
            },
            "visual_track": {
                "on_screen_text_max_words": 12,
                "active_equation_lines": len(latex_list or []),
                "display_latex": [{"latex": lx} for lx in (latex_list or [])],
                "asset_refs": [],
                "visual_events": [{"trigger": "beat_start", "action": "reveal_stage"}],
                "experiment_ref": exp_ref,
            },
        }

    def _scene(
        scene_id: str,
        idx: int,
        act: str,
        title: str,
        beats: list[dict[str, Any]],
        est_sec: float = 351.5,
    ) -> dict[str, Any]:
        return {
            "scene_id": scene_id,
            "scene_index": idx,
            "act": act,
            "title": title,
            "chapter_marker_label": title,
            "music_mood": "curiosity",
            "visual_modality": "manim",
            "estimated_duration_sec": est_sec,
            "active_palette_keys": ["BLUE", "GREEN", "RED", "YELLOW"],
            "source_grounding": {"source_pages": [idx]},
            "canvas_entry_state": "clean_chalkboard",
            "canvas_exit_state": "clean_chalkboard",
            "audio_manifest_ref": f"03_audio/{scene_id}_audio_manifest.json",
            "beats": beats,
        }

    return {
        "schema_version": "1.0",
        "book_id": "evals_for_ai_engineers",
        "chapter_id": "ch04_alignment_kappa",
        "lesson_id": "cohens_kappa_alignment",
        "title": "Why Raw Agreement Lies in AI Evals",
        "running_example": "Three engineers grade a single-family duplex email trace.",
        "target_duration_sec": 1406,
        "scenes": [
            _scene(
                "scene_01_duplex_conflict",
                1,
                "act1_hook",
                "The Duplex Disagreement",
                [
                    _beat(
                        "s01_b05",
                        "s01_chunk_01",
                        "Two engineers mark the duplex listing PASS while one marks FAIL.",
                        "Two engineers mark PASS while one marks FAIL.",
                        latex_list=[r"P_o = \frac{2}{3} \approx 66.7\%"],
                    )
                ],
            ),
            _scene(
                "scene_03_skew_paradox",
                2,
                "act3_visual_discovery",
                "The 95/5 Skew Trap",
                [
                    _beat(
                        "s03_b06",
                        "s03_chunk_01",
                        "With 95/5 class skew, expected chance agreement hits 90.5%, so 85% raw agreement collapses to kappa = -0.58, strictly worse than a coin flip.",
                        "95/5 skew: Pe = 0.905, 85% raw -> kappa = -0.58 (worse than chance).",
                        latex_list=[r"P_e = 0.905,\quad \kappa = -0.58"],
                        exp_ref="ch4_eval_experiment",
                    )
                ],
            ),
            _scene(
                "scene_04_kappa_formula",
                3,
                "act4_formalism_reveal",
                "Cohen's Kappa Under 85%/80% Marginals",
                [
                    _beat(
                        "s04_b07",
                        "s04_chunk_01",
                        "With 85% and 80% positive marginals, chance agreement is 0.710, so 85% raw agreement gives Cohen's kappa = 0.48, moderate positive agreement above chance.",
                        "85%/80% marginals: Pe = 0.710, 85% raw -> kappa = 0.48.",
                        latex_list=[
                            r"P_e = 0.710,\quad \kappa = \frac{0.85 - 0.71}{1 - 0.71} = 0.48"
                        ],
                        exp_ref="ch4_eval_experiment",
                    )
                ],
            ),
            _scene(
                "scene_08_synthetic_collusion",
                4,
                "act6_caveats_misconceptions",
                "The Synthetic Collusion Trap",
                [
                    _beat(
                        "s08_b04",
                        "s08_chunk_01",
                        "Two correlated LLM judges reach a fake kappa of 0.89 while real precision drops to 58%.",
                        "Correlated LLM judges hit fake kappa = 0.89 at only 58% precision.",
                        latex_list=[r"\kappa_{\text{fake}} = 0.89,\quad \text{Prec} = 58\%"],
                    )
                ],
            ),
        ],
    }


def _create_workspace_fixture(
    tmp_path: Path,
    *,
    with_visual_bible: bool = True,
    with_world_bible: bool = True,
    with_experiment: bool = True,
    with_publish_pack: bool = True,
    with_assembly_report: bool = True,
) -> tuple[Path, Path]:
    book_dir = tmp_path / "evals_for_ai_engineers"
    chapter_dir = book_dir / "ch04_alignment_kappa"
    (chapter_dir / "02_pedagogy").mkdir(parents=True, exist_ok=True)
    (chapter_dir / "05_output").mkdir(parents=True, exist_ok=True)

    sb_dict = _build_ch4_storyboard_dict()
    schemas.save_json_atomic(chapter_dir / "02_pedagogy" / "director_storyboard.json", sb_dict)

    if with_assembly_report:
        schemas.save_json_atomic(
            chapter_dir / "05_output" / "assembly_report.json",
            {
                "schema_version": "1.0",
                "quality": "final",
                "total_duration_s": 1406.0,  # Exact 23:26
                "fps": 30,
            },
        )

    if with_publish_pack:
        pack_md = """# YouTube Publish Pack — Why Raw Agreement Lies in AI Evals

> **Render Quality:** `final`
> **Total Duration:** `23:26` (1406.00s)

## 1. Title Candidates

1. Initial Draft Title One
2. Initial Draft Title Two

## 2. Copy-Paste YouTube Description

```text
Chapters:
00:00 The Duplex Disagreement

<!-- CTL_SPEC3_EXPLORABLE_LINK -->
<!-- CTL_SPEC3_SHORTS_LINKS -->
```

## 3. Pinned Comment Draft

```text
Pause & Ponder: What is kappa here?
```
"""
        (chapter_dir / "05_output" / "youtube_publish_pack.md").write_text(
            pack_md, encoding="utf-8"
        )

    if with_experiment:
        exp_dir = chapter_dir / "02_pedagogy" / "experiments"
        exp_dir.mkdir(parents=True, exist_ok=True)
        script_path = exp_dir / "ch4_eval_experiment.py"
        script_path.write_text("# deterministic test fixture\n", encoding="utf-8")
        base_artifact: dict[str, Any] = {
            "schema_version": "1.0",
            "exp_id": "ch4_eval_experiment",
            "title": "Chapter 4 Skew & Marginal Kappa Lab",
            "hypothesis": "85% raw agreement maps to positive 0.48 or negative -0.58 depending on base rates.",
            "domain": "cs_ml_engineering",
            "source_type": "deterministic_python_sim",
            "epistemic_disclosure_required": False,
            "disclosure_note": None,
            "script_path": "02_pedagogy/experiments/ch4_eval_experiment.py",
            "script_sha256": schemas.file_sha256(script_path),
            "seed": 42,
            "prompts_sha256": None,
            "parameters": {"raw_agreement": 0.85},
            "metrics": {
                "skew_95_5_pe": 0.905,
                "skew_95_5_kappa": -0.58,
                "email_85_80_pe": 0.71,
                "email_85_80_kappa": 0.48,
            },
            "traces": [],
            "series": {},
            "summary_tables": [
                {"case": "95/5 skew", "po": 0.85, "pe": 0.905, "kappa": -0.58},
                {"case": "85%/80% email", "po": 0.85, "pe": 0.710, "kappa": 0.48},
            ],
            "sanity_assertions": [
                {
                    "name": "email_kappa_048",
                    "passed": True,
                    "expected": "0.48",
                    "actual": "0.48",
                }
            ],
            "cost_ledger": {},
            "created_at": datetime.now(UTC).isoformat(),
        }
        base_artifact["artifact_sha256"] = schemas.compute_experiment_artifact_sha256(base_artifact)
        schemas.save_json_atomic(exp_dir / "ch4_eval_experiment.json", base_artifact)

    if with_visual_bible:
        vb_dir = book_dir / "visual_bible"
        vb_dir.mkdir(parents=True, exist_ok=True)
        plates_dict: dict[str, Any] = {}
        rgba_plate_ids = {"ref_metaphor_object", "ref_human_cast"}
        for pid in schemas.PLATE_ORDER:
            fname = f"{pid}.png"
            is_rgba = pid in rgba_plate_ids
            p = vb_dir / fname
            if is_rgba:
                _write_clean_rgba_plate(p, (256, 256))
            else:
                p.write_bytes(_make_png_bytes((256, 144), mode="RGB", color=(25, 35, 31)))
            plates_dict[pid] = {
                "plate_id": pid,
                "path": f"visual_bible/{fname}",
                "sha256": schemas.file_sha256(p),
                "role": f"Master {pid}",
                "transparent_rgba": is_rgba,
                "width_px": 256,
                "height_px": 256 if is_rgba else 144,
            }
        sheet_path = vb_dir / "style_contact_sheet.png"
        sheet_path.write_bytes(_make_png_bytes((640, 360), mode="RGB", color=(25, 35, 31)))

        world_kit: dict[str, Any] | None = None
        if with_world_bible:
            cast_sheet = vb_dir / "cast_poses_rgba.png"
            _write_clean_rgba_plate(cast_sheet, (384, 256))
            world_kit = {
                "world_archetype": "cyclic_lifecycle_campus",
                "scope_mode": "full_book",
                "silhouette_sheet_path": "visual_bible/cast_poses_rgba.png",
                "silhouette_sheet_sha256": schemas.file_sha256(cast_sheet),
                "approved": True,
            }

        bible_payload: dict[str, Any] = {
            "schema_version": "1.0",
            "book_id": "evals_for_ai_engineers",
            "aesthetic_preset": "warm_chalkboard",
            "reference_plates": plates_dict,
            "style_contact_sheet_path": "visual_bible/style_contact_sheet.png",
            "approved": True,
            "created_at": datetime.now(UTC).isoformat(),
            "visual_bible_sha256": schemas.canonical_sha256({"plates": list(plates_dict.keys())}),
            "world_kit": world_kit,
        }
        schemas.save_json_atomic(book_dir / "visual_bible.json", bible_payload)

    if with_world_bible:
        poses_dir = book_dir / "visual_bible" / "poses"
        poses_dir.mkdir(parents=True, exist_ok=True)
        _write_clean_rgba_plate(poses_dir / "pose_1_curious.png", (128, 128))
        _write_clean_rgba_plate(poses_dir / "pose_3_conflicted.png", (128, 128))

        props_dir = book_dir / "visual_bible" / "props"
        props_dir.mkdir(parents=True, exist_ok=True)
        duplex_prop = props_dir / "investor_duplex.png"
        _write_clean_rgba_plate(duplex_prop, (256, 256))

        bm_payload = {
            "schema_version": "1.0",
            "book_id": "evals_for_ai_engineers",
            "book_title": "Evals for AI Engineers",
            "visual_bible_ref": "visual_bible.json",
            "world_bible": {
                "silhouette_pose_dir": "visual_bible/poses",
                "recurring_case_props": {
                    "investor_duplex": {
                        "prop_id": "investor_duplex",
                        "domain_role": "Split single-family duplex property listing case",
                        "canonical_plate": "visual_bible/props/investor_duplex.png",
                        "canonical_sha256": schemas.file_sha256(duplex_prop),
                    }
                },
            },
        }
        schemas.save_json_atomic(book_dir / "book_memory.json", bm_payload)

    return book_dir, chapter_dir


def _build_valid_ch4_plan() -> th.ThumbnailPlan:
    return th.ThumbnailPlan(
        theme_id="warm_chalkboard",
        book_id="evals_for_ai_engineers",
        chapter_id="ch04_alignment_kappa",
        lesson_title="Why Raw Agreement Lies in AI Evals",
        candidates=[
            th.ThumbnailConceptSpec(
                concept_id="A",
                slug="skew_coin_flip",
                layout_archetype="big_number_poster",
                hook_archetype="paradox_metric",
                paired_title="When 85% AI Agreement Is Worse Than Guessing",
                headline_primary="85%",
                headline_secondary="= COIN FLIP",
                accent_role="highlight",
                secondary_accent_role="alert",
                cited_beat_id="s03_b06",
                experiment_ref="ch4_eval_experiment",
                nb3_prompt=(
                    "Oversized hand-drawn chalk balance scale tipping under a skewed 10x10 "
                    "calibration matrix in warm ivory, butter ochre, and soft coral on the right."
                ),
                localized_copy={
                    "es-419": {
                        "primary": "85%",
                        "secondary": "= AZAR",
                        "title": "Cuando el 85% de acuerdo en IA es peor que adivinar",
                    },
                    "ja-JP": {
                        "primary": "85%",
                        "secondary": "= コイントス",
                        "title": "なぜ85%一致でも当て推量未満になるのか",
                    },
                },
            ),
            th.ThumbnailConceptSpec(
                concept_id="B",
                slug="duplex_team_split",
                layout_archetype="full_bleed_paradox",
                hook_archetype="visual_riddle",
                paired_title="Why Senior Engineers Can't Agree If AI Works",
                headline_primary=None,
                headline_secondary=None,
                accent_role="pass",
                secondary_accent_role="alert",
                cited_beat_id="s01_b05",
                nb3_prompt=(
                    "Full-bleed hand-drawn chalk visual riddle of diverse engineers colliding "
                    "bold sage check and coral cross cards over the investor_duplex listing."
                ),
                localized_copy={
                    "es-419": {
                        "title": "Por qué ingenieros senior no coinciden si la IA funciona",
                    },
                    "ja-JP": {
                        "title": "なぜシニアエンジニアはAI評価で意見が割れるのか",
                    },
                },
            ),
            th.ThumbnailConceptSpec(
                concept_id="C",
                slug="collusion_prism",
                layout_archetype="magnified_anomaly",
                hook_archetype="mechanism_anomaly",
                paired_title="The Hidden Trap Faking 95% Judge Agreement",
                headline_primary="SAME AI.",
                headline_secondary=None,
                text_pocket="upper_left",
                accent_role="highlight",
                secondary_accent_role="alert",
                annotation=th.AnnotationOverlaySpec(
                    kind="focal_circle_arrow",
                    target_cx_pct=64.0,
                    target_cy_pct=54.0,
                    target_rx_pct=16.0,
                    target_ry_pct=20.0,
                    accent_role="alert",
                    arrow_accent_role="highlight",
                ),
                cited_beat_id="s08_b04",
                nb3_prompt=(
                    "Extreme macro chalk close-up of two twin evaluation scorecards linked to "
                    "the exact same underlying model cable centered in the right-center focal area."
                ),
                localized_copy={
                    "es-419": {
                        "primary": "MISMA IA.",
                        "title": "La trampa oculta que finge 95% de acuerdo en jueces",
                    },
                    "ja-JP": {
                        "primary": "同じAI。",
                        "title": "95%一致を偽装するAI評価の隠れた罠",
                    },
                },
            ),
        ],
    )


# ---------------------------------------------------------------------------
# 1. render_assets.py Extensions: render_static_viewport & render_motion kwargs
# ---------------------------------------------------------------------------


def test_render_static_viewport_blocks_external_and_serves_ctl_local(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    custom_dir = tmp_path / "mounted_assets"
    custom_dir.mkdir()
    sample_png = custom_dir / "hero_patch.png"
    sample_png.write_bytes(_make_png_bytes((200, 120), mode="RGB", color=(147, 210, 236)))

    html = """<!DOCTYPE html>
<html>
<head>
  <link rel="stylesheet" href="https://ctl.local/tokens.css" />
  <style>
    @font-face {
      font-family: 'Inter';
      src: url('https://ctl.local/fonts/Inter-Bold.ttf') format('truetype');
      font-weight: 700;
      font-style: normal;
    }
    html, body { margin: 0; width: 640px; height: 360px; background: var(--ctl-bg-canvas, #19231F); }
    #title { font-family: 'Inter', sans-serif; font-weight: 700; font-size: 48px; color: #F2EDE2; }
  </style>
</head>
<body>
  <div id="title">STATIC OK</div>
  <img id="local-img" src="https://ctl.local/custom/hero_patch.png" width="200" height="120" />
  <img id="ext-img" src="https://example.com/blocked-cdn-pixel.png" width="10" height="10" />
  <script>
    window.__ctlReady = (async () => {
      try {
        await fetch('https://fonts.googleapis.com/css2?family=Inter');
        window.__extFetchBlocked = false;
      } catch (e) {
        window.__extFetchBlocked = true;
      }
      const res = await fetch('https://ctl.local/custom/../../etc/passwd');
      window.__traversalStatus = res.status;
    })();
  </script>
</body>
</html>"""

    blocked: list[str] = []
    checks: dict[str, Any] = {}
    out_png = tmp_path / "static_out.png"

    def _inspect(page: Any) -> None:
        checks["local_ok"] = page.evaluate(
            "() => document.querySelector('#local-img').naturalWidth === 200"
        )
        checks["ext_img_blocked"] = page.evaluate(
            "() => document.querySelector('#ext-img').naturalWidth === 0"
        )
        checks["ext_fetch_blocked"] = page.evaluate("() => window.__extFetchBlocked")
        checks["traversal_status"] = page.evaluate("() => window.__traversalStatus")

    returned = shared_renderer.render_static_viewport(
        html,
        width_px=640,
        height_px=360,
        out_png=out_png,
        extra_roots={"custom": custom_dir},
        inspect_fn=_inspect,
        blocked_urls_out=blocked,
    )

    assert returned == out_png
    assert out_png.is_file()
    with Image.open(out_png) as im:
        assert im.size == (640, 360)
    assert checks["local_ok"] is True
    assert checks["ext_img_blocked"] is True
    assert checks["ext_fetch_blocked"] is True
    assert checks["traversal_status"] in (403, 404)
    assert any("example.com" in u for u in blocked)
    assert any("fonts.googleapis.com" in u for u in blocked)


def test_render_motion_supports_level_gop_timescale_for_draft_and_final(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg/ffprobe not installed")

    motion_html = """<!DOCTYPE html>
<html>
<head><style>
  html, body { margin: 0; background: #19231F; width: 100%; height: 100%; }
  #motion-root { width: 100%; height: 100%; background: #19231F; }
</style></head>
<body>
  <div id="motion-root"></div>
  <script>
    window.__ctlSetTime = (t) => {
      document.querySelector('#motion-root').dataset.t = String(t);
    };
  </script>
</body>
</html>"""

    def _probe_video(mp4: Path) -> dict[str, Any]:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name,profile,level,width,height,r_frame_rate,time_base,color_space",
                "-of",
                "json",
                str(mp4),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return json.loads(proc.stdout)["streams"][0]

    # Draft profile parity (854x480 @ 15fps, level 3.1, gop 30, timescale 15000)
    draft_mp4 = tmp_path / "coda_draft.mp4"
    shared_renderer.render_motion(
        motion_html,
        width_px=854,
        height_px=480,
        fps=15,
        duration_s=0.4,
        keyframe_t_s=0.2,
        out_mp4=draft_mp4,
        out_keyframe_png=None,
        expected_anchors=[],
        ffmpeg_crf=23,
        ffmpeg_preset="veryfast",
        level="3.1",
        gop=30,
        timescale=15000,
    )
    draft_stream = _probe_video(draft_mp4)
    assert draft_stream["codec_name"] == "h264"
    assert draft_stream["level"] == 31
    assert draft_stream["width"] == 854
    assert draft_stream["height"] == 480
    assert draft_stream["r_frame_rate"] == "15/1"
    assert draft_stream["time_base"] == "1/15000"
    assert draft_stream["color_space"] == "bt709"

    # Default backward-compatible final profile (level 4.1, gop 60, timescale 30000)
    final_mp4 = tmp_path / "coda_final.mp4"
    shared_renderer.render_motion(
        motion_html,
        width_px=640,
        height_px=360,
        fps=30,
        duration_s=0.2,
        keyframe_t_s=0.1,
        out_mp4=final_mp4,
        out_keyframe_png=None,
        expected_anchors=[],
        ffmpeg_preset="ultrafast",
    )
    final_stream = _probe_video(final_mp4)
    assert final_stream["codec_name"] == "h264"
    assert final_stream["level"] == 41
    assert final_stream["time_base"] == "1/30000"
    assert final_stream["color_space"] == "bt709"


# ---------------------------------------------------------------------------
# 2. Templates, Typography Craft & DOM QA Guards
# ---------------------------------------------------------------------------


def test_thumbnail_templates_enforce_banned_font_italic_and_cjk_stack() -> None:
    tpl_dir = ra.resolve_templates_dir() / "thumbnails"
    base_src = (tpl_dir / "_thumb_base.html").read_text(encoding="utf-8")
    feed_src = (tpl_dir / "youtube_feed_sheet.html").read_text(encoding="utf-8")

    # Verify exact 4-layout V6 archetype template suite extending _thumb_base.html
    expected_archetypes = {
        "big_number_poster": "thumb_big_number_poster.html",
        "full_bleed_paradox": "thumb_full_bleed_paradox.html",
        "magnified_anomaly": "thumb_magnified_anomaly.html",
        "split_reality": "thumb_split_reality.html",
    }
    assert th.ARCHETYPE_TEMPLATE_MAP == expected_archetypes
    all_srcs = [base_src, feed_src]
    for tpl_name in expected_archetypes.values():
        arch_src = (tpl_dir / tpl_name).read_text(encoding="utf-8")
        assert "_thumb_base.html" in arch_src
        all_srcs.append(arch_src)

    # Hard bans on _thumb_base.html and all 4 layouts
    for src in all_srcs:
        assert "CMU Serif" not in src
        assert "cmun" not in src.lower()
        assert "font-style: italic" not in src.lower()
        assert "Inter-Italic" not in src
        for url in {
            tok
            for tok in src.split()
            if (
                ("http://" in tok and "http://www.w3.org/2000/svg" not in tok)
                or ("https://" in tok and "https://ctl.local" not in tok)
            )
        }:
            raise AssertionError(f"Unexpected external URL in thumbnail template: {url}")

    # Offline font, rough.js, and CJK fallback stack contracts on _thumb_base.html
    assert '"Noto Sans CJK JP"' in base_src
    assert '"Noto Sans CJK SC"' in base_src
    assert '"Hiragino Sans"' in base_src
    assert '"Yu Gothic"' in base_src
    assert "https://ctl.local/tokens.css" in base_src
    assert "https://ctl.local/vendor/roughjs/rough.js" in base_src
    assert "https://ctl.local/fonts/Inter-Bold.ttf" in base_src
    assert "https://ctl.local/fonts/Inter-Black.ttf" in base_src

    # Dual-Mode YouTube Feed Simulator (#0F0F0F Dark + #FFFFFF Light)
    assert "#0F0F0F" in feed_src and "#FFFFFF" in feed_src
    assert "380px" in feed_src and "214px" in feed_src
    assert "320px" in feed_src and "180px" in feed_src
    assert "168px" in feed_src and "94px" in feed_src


def test_dom_qa_catches_cmu_serif_italic_sub48_pill_and_duration_badge_overlap(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    bad_html = """<!DOCTYPE html>
<html>
<head><style>
  html, body { margin: 0; width: 1280px; height: 720px; background: #19231F; }
  #thumb-root { position: relative; width: 1280px; height: 720px; }
  .pill { position: absolute; left: 60px; top: 40px; font-size: 20px; border-radius: 999px; font-family: 'Inter', sans-serif; color: #F2EDE2; }
  .h1 { position: absolute; left: 60px; top: 180px; font-size: 80px; font-family: 'CMU Serif', serif; font-style: italic; color: #F2EDE2; }
  .badge-hit { position: absolute; left: 1130px; top: 660px; font-size: 60px; font-family: 'Inter', sans-serif; color: #F2EDE2; }
</style></head>
<body>
  <div id="thumb-root">
    <div class="pill">MICRO KICKER</div>
    <div class="h1" data-thumb-text="primary">85% RAW</div>
    <div class="badge-hit" data-thumb-text="secondary">OVERLAP</div>
  </div>
</body>
</html>"""

    captured: dict[str, Any] = {}

    def _inspect(page: Any) -> None:
        captured.update(th.inspect_thumbnail_dom_and_glyphs(page, check_glyph_tofu=False))

    shared_renderer.render_static_viewport(
        bad_html,
        width_px=1280,
        height_px=720,
        out_png=tmp_path / "bad_thumb.png",
        inspect_fn=_inspect,
    )

    assert captured["passed"] is False
    issues_joined = " | ".join(captured["issues"])
    assert "too_many_text_elements" in issues_joined
    assert "banned_cmu_serif_font" in issues_joined
    assert "banned_italic_font_style" in issues_joined
    assert "banned_sub_48px_text" in issues_joined
    assert "banned_pill_badge" in issues_joined
    assert "text_overlaps_youtube_duration_badge" in issues_joined


# ---------------------------------------------------------------------------
# 3. RGBA Reuse Guard (Opaque 4:3 Rejection vs Clean RGBA Pass)
# ---------------------------------------------------------------------------


def test_rgba_reuse_guard_rejects_opaque_and_accepts_transparent_rgba(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    _, chapter_dir = _create_workspace_fixture(tmp_path)

    # 1. Opaque 4:3 RGB plate MUST raise ValueError
    opaque_rgb = chapter_dir / "opaque_4x3.png"
    opaque_rgb.write_bytes(_make_png_bytes((800, 600), mode="RGB", color=(25, 35, 31)))
    with pytest.raises(ValueError, match="mode='RGBA'"):
        th.validate_reusable_rgba_plate(opaque_rgb)

    # 2. RGBA plate with non-zero corner alpha MUST raise ValueError
    bad_corner_rgba = chapter_dir / "bad_corner_rgba.png"
    arr = np.zeros((256, 256, 4), dtype=np.uint8)
    arr[40:200, 40:200] = (147, 210, 236, 255)
    arr[0, 255, 3] = 255  # top-right corner opaque!
    Image.fromarray(arr, mode="RGBA").save(bad_corner_rgba, format="PNG")
    with pytest.raises(ValueError, match="all 4 corners must have alpha == 0"):
        th.validate_reusable_rgba_plate(bad_corner_rgba)

    # End-to-end generate_thumbnails rejects opaque reuse_transparent_plate
    bad_plan = th.ThumbnailPlan(
        theme_id="warm_chalkboard",
        candidates=[
            th.ThumbnailConceptSpec(
                concept_id="A",
                slug="opaque_reject",
                layout_archetype="big_number_poster",
                hook_archetype="mechanism_anomaly",
                paired_title="Why Opaque Video Plates Break Thumbnail Craft",
                headline_primary="NO SEAMS",
                headline_secondary="RGBA",
                cited_beat_id="s01_b05",
                nb3_prompt="Hand-drawn chalk balance prism floating cleanly on warm chalkboard right.",
                reuse_transparent_plate=str(opaque_rgb),
            )
        ],
    )
    with pytest.raises(ValueError, match="mode='RGBA'"):
        th.generate_thumbnails(
            chapter_dir,
            plan=bad_plan,
            skip_vlm_qa=True,
            dry_run=True,
            renderer=shared_renderer,
        )

    # 3. Clean RGBA plate (all 4 corners alpha == 0) PASSES cleanly at 1920x1080 default!
    clean_rgba = _write_clean_rgba_plate(chapter_dir / "clean_prism_rgba.png", (512, 512))
    assert th.validate_reusable_rgba_plate(clean_rgba) == (512, 512)

    good_plan = th.ThumbnailPlan(
        theme_id="warm_chalkboard",
        candidates=[
            th.ThumbnailConceptSpec(
                concept_id="A",
                slug="rgba_prism_pass",
                layout_archetype="big_number_poster",
                hook_archetype="mechanism_anomaly",
                paired_title="How Clean Alpha Plates Float Seamlessly on Chalkboard",
                headline_primary="CLEAN",
                headline_secondary="RGBA PLATE",
                cited_beat_id="s01_b05",
                nb3_prompt="Isolated hand-drawn chalk balance prism floating on right chalkboard canvas.",
                reuse_transparent_plate=str(clean_rgba),
            )
        ],
    )
    report = th.generate_thumbnails(
        chapter_dir,
        plan=good_plan,
        skip_vlm_qa=True,
        dry_run=True,
        renderer=shared_renderer,
    )
    assert report.passed is True, report.candidates[0].failure_reasons
    assert report.dpr == th.THUMB_DEFAULT_DPR
    assert report.candidates[0].hero_source == "reused_rgba_plate"
    out_file = chapter_dir / report.candidates[0].output_path
    assert out_file.is_file()
    with Image.open(out_file) as im:
        assert im.size == (1920, 1080)


# ---------------------------------------------------------------------------
# 4. Beat-Cited Ground Truth, ExperimentArtifact & Lexical Complementarity
# ---------------------------------------------------------------------------


def test_beat_ground_truth_extraction_and_lexical_complementarity(tmp_path: Path) -> None:
    _, chapter_dir = _create_workspace_fixture(tmp_path)
    sb_path = chapter_dir / "02_pedagogy" / "director_storyboard.json"
    sb = schemas.DirectorStoryboard.model_validate_json(sb_path.read_text(encoding="utf-8"))

    gt_s04 = th.extract_ground_truth_claim(
        sb, "s04_b07", workspace_dir=chapter_dir, experiment_ref="ch4_eval_experiment"
    )
    assert gt_s04.cited_beat_id == "s04_b07"
    assert "0.48" in gt_s04.spoken_text
    assert any("0.48" in lx for lx in gt_s04.display_latex)
    assert gt_s04.experiment_metrics["email_85_80_kappa"] == 0.48
    assert gt_s04.experiment_artifact_sha256 is not None

    # Unknown beat ID raises ValueError
    with pytest.raises(ValueError, match="s99_b99"):
        th.extract_ground_truth_claim(sb, "s99_b99", workspace_dir=chapter_dir)

    # Tampered Spec 2 ExperimentArtifact fails SHA-256 verification loudly
    exp_path = chapter_dir / "02_pedagogy" / "experiments" / "ch4_eval_experiment.json"
    tampered = json.loads(exp_path.read_text(encoding="utf-8"))
    tampered["metrics"]["email_85_80_kappa"] = 0.99
    exp_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError):
        th.extract_ground_truth_claim(
            sb, "s04_b07", workspace_dir=chapter_dir, experiment_ref="ch4_eval_experiment"
        )

    # Refined <= 1 bridge-token title/thumbnail lexical complementarity check
    ratio_ok, redundant_ok, matched_ok = th.compute_title_thumb_overlap(
        "When 85% AI Agreement Is Worse Than Guessing",
        "85%",
        "= COIN FLIP",
    )
    assert ratio_ok < 0.50
    assert redundant_ok is False
    assert matched_ok == ["85%"]

    ratio_bad, redundant_bad, matched = th.compute_title_thumb_overlap(
        "The Synthetic Collusion Trap in LLM Evals",
        "SYNTHETIC COLLUSION",
        "EVALS TRAP",
    )
    assert ratio_bad >= 0.50
    assert redundant_bad is True
    assert "synthetic" in matched and "collusion" in matched

    # Schema enforces <= 3 display words on big_number_poster
    with pytest.raises(ValueError, match="exceeds max 3 display words"):
        th.ThumbnailConceptSpec(
            concept_id="A",
            slug="too_wordy",
            layout_archetype="big_number_poster",
            hook_archetype="paradox_metric",
            paired_title="Why Raw Agreement Misleads AI Eval Teams Today",
            headline_primary="ONE TWO",
            headline_secondary="THREE FOUR",
            cited_beat_id="s03_b06",
            nb3_prompt="Detailed hand-drawn chalk grid on right side of frame with coral highlight.",
        )


# ---------------------------------------------------------------------------
# 5. Zero-Text 16:9 1K NB3 Hero Generation (Standard & Batch) + Cache
# ---------------------------------------------------------------------------


def test_nb3_standard_and_batch_generation_caching_and_world_bible_conditioning(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    _book_dir, chapter_dir = _create_workspace_fixture(tmp_path)
    plan = th.ThumbnailPlan(
        theme_id="warm_chalkboard",
        candidates=[_build_valid_ch4_plan().candidates[1]],
    )  # Variant B (full_bleed_paradox with engineers + investor_duplex prop)

    # Mock NB3 returning 1344x756 (16:9 1K native) so BICUBIC resize to 1920x1080 is exercised
    fake_nb3_png = _make_luminous_chalk_hero_bytes((1344, 756))
    fake_b64 = base64.b64encode(fake_nb3_png).decode("ascii")

    std_calls: list[dict[str, Any]] = []

    class _FakeInteractions:
        def create(self, **kwargs: Any) -> dict[str, Any]:
            std_calls.append(kwargs)
            return {
                "id": "ix_thumb_01",
                "outputs": [{"type": "image", "mime_type": "image/png", "data": fake_b64}],
                "usage": {
                    "total_input_tokens": 1200,
                    "total_output_tokens": 1120,
                    "total_thought_tokens": 1500,
                    "output_tokens_by_modality": [{"modality": "IMAGE", "tokens": 1120}],
                },
            }

    fake_std_client = SimpleNamespace(interactions=_FakeInteractions())

    rep1 = th.generate_thumbnails(
        chapter_dir,
        plan=plan,
        batch=False,
        skip_vlm_qa=True,
        dry_run=False,
        client=fake_std_client,
        renderer=shared_renderer,
    )
    assert rep1.passed is True, rep1.candidates[0].failure_reasons
    assert len(std_calls) == 1
    call_kw = std_calls[0]
    assert "service_tier" not in call_kw
    assert call_kw["response_format"]["aspect_ratio"] == "16:9"
    assert call_kw["response_format"]["image_size"] == "1K"
    assert call_kw["generation_config"]["thinking_level"] == "medium"

    prompt_text = call_kw["input"][0]["text"]
    assert genmedia_assets.STRICT_ZERO_TEXT_CLAUSE in prompt_text
    assert "COMPOSITION LOCK (full_bleed_paradox)" in prompt_text
    assert "CONCEPT-LEGIBLE METAPHOR LAW" in prompt_text
    # Visual Bible PLATE_ORDER (4) + cast_poses_rgba.png (1) + recurring prop (1) + poses (2) -> <= 14 refs
    img_parts = [p for p in call_kw["input"] if p.get("type") == "image"]
    assert 4 <= len(img_parts) <= genmedia_assets.MAX_NB3_REFERENCE_IMAGES
    assert "world_prop_investor_duplex" in prompt_text
    assert "world_kit_cast_poses_sheet" in prompt_text

    assert rep1.candidates[0].hero_source == "nb3_standard"
    hero_path = chapter_dir / rep1.candidates[0].hero_image_path
    with Image.open(hero_path) as him:
        assert him.size == (1920, 1080)
    assert rep1.telemetry_summary["total_thought_tokens"] == 1500

    # Re-run MUST hit SHA-256 hero cache ($0 NB3 calls!)
    rep2 = th.generate_thumbnails(
        chapter_dir,
        plan=plan,
        batch=False,
        skip_vlm_qa=True,
        dry_run=False,
        client=fake_std_client,
        renderer=shared_renderer,
    )
    assert len(std_calls) == 1
    assert rep2.candidates[0].hero_source == "nb3_cached"
    assert rep2.candidates[0].hero_image_sha256 == rep1.candidates[0].hero_image_sha256

    # Now test --batch stateless generateContent JSONL Batch (with --force to bypass cache)
    uploaded_jsonl_lines: list[dict[str, Any]] = []

    class _FakeFiles:
        def upload(self, *, file: str, config: dict[str, Any]) -> Any:
            assert config["mime_type"] == "application/jsonl"
            for line in Path(file).read_text(encoding="utf-8").splitlines():
                if line.strip():
                    uploaded_jsonl_lines.append(json.loads(line))
            return SimpleNamespace(name="files/batch_thumbs_input")

        def download(self, *, file: str) -> bytes:
            assert file == "files/batch_thumbs_output"
            rec = {
                "key": uploaded_jsonl_lines[0]["key"],
                "response": {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"inlineData": {"mimeType": "image/png", "data": fake_b64}}
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 1100,
                        "candidatesTokenCount": 1120,
                        "thoughtsTokenCount": 1400,
                        "candidatesTokensDetails": [{"modality": "IMAGE", "tokens": 1120}],
                    },
                },
            }
            return (json.dumps(rec) + "\n").encode("utf-8")

    class _FakeBatches:
        def create(self, *, model: str, src: str, config: dict[str, Any]) -> Any:
            assert model == genmedia_assets.GENMEDIA_MODEL
            assert src == "files/batch_thumbs_input"
            return SimpleNamespace(
                name="batches/thumbs_job_1",
                state="JOB_STATE_SUCCEEDED",
                dest=SimpleNamespace(file_name="files/batch_thumbs_output", inlined_responses=None),
            )

    fake_batch_client = SimpleNamespace(files=_FakeFiles(), batches=_FakeBatches())
    rep_batch = th.generate_thumbnails(
        chapter_dir,
        plan=plan,
        batch=True,
        skip_vlm_qa=True,
        dry_run=False,
        force=True,
        client=fake_batch_client,
        renderer=shared_renderer,
        sleep_fn=lambda _: None,
    )
    assert rep_batch.passed is True, rep_batch.candidates[0].failure_reasons
    assert rep_batch.batch_mode is True
    assert rep_batch.candidates[0].hero_source == "nb3_batch"
    assert len(uploaded_jsonl_lines) == 1
    req_body = uploaded_jsonl_lines[0]["request"]
    assert "service_tier" not in req_body
    assert req_body["generationConfig"]["imageConfig"]["aspectRatio"] == "16:9"
    assert req_body["generationConfig"]["imageConfig"]["imageSize"] == "1K"
    assert req_body["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "MEDIUM"
    # 50%-off Batch cost strictly lower than Standard cost
    assert rep_batch.telemetry_summary["total_cost_usd"] < rep1.telemetry_summary["total_cost_usd"]


# ---------------------------------------------------------------------------
# 6. Full Offline E2E: 1920x1080 + UHD 3840x2160, Feed Sheet, $0 Locales, Tofu & Publish Pack
# ---------------------------------------------------------------------------


def test_e2e_thumbnails_feed_sheet_localized_cjk_tofu_and_publish_pack(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    _, chapter_dir = _create_workspace_fixture(tmp_path)
    plan = _build_valid_ch4_plan()

    report = th.generate_thumbnails(
        chapter_dir,
        plan=plan,
        locales=["es-419", "ja-JP"],
        skip_vlm_qa=True,
        dry_run=True,
        renderer=shared_renderer,
    )

    assert report.passed is True, [c.failure_reasons for c in report.candidates]
    assert report.theme_id == "warm_chalkboard"
    assert report.dpr == th.THUMB_DEFAULT_DPR
    assert report.duration_label == "23:26"
    assert report.publish_pack_updated is True
    assert len(report.candidates) == 3

    # Verify all 3 base thumbnails: 1920x1080, < 10 MB, DOM QA + photometry clean
    for cand in report.candidates:
        assert cand.dom_qa_passed is True
        assert cand.dom_qa_issues == []
        assert cand.photometry.get("passed") is True
        assert cand.width_px == 1920
        assert cand.height_px == 1080
        assert 0 < cand.file_size_bytes < th.THUMB_MAX_FILE_BYTES
        assert cand.display_word_count <= 3
        out_path = chapter_dir / cand.output_path
        assert out_path.is_file()
        with Image.open(out_path) as im:
            assert im.size == (1920, 1080)

        # Verify $0 localized es-419 and ja-JP variants preserve EXACT base hero SHA-256!
        for lang in ("es-419", "ja-JP"):
            loc = cand.localized_outputs[lang]
            assert loc["hero_image_sha256"] == cand.hero_image_sha256
            assert loc["dom_qa_passed"] is True
            assert loc["missing_glyph_ratio"] == 0.0
            if cand.headline_primary is None:
                assert loc.get("zero_word_passthrough") is True
                assert loc["checked_chars"] == 0
            else:
                assert loc["checked_chars"] > 0
            loc_path = chapter_dir / loc["output_path"]
            assert loc_path.is_file()
            with Image.open(loc_path) as lim:
                assert lim.size == (1920, 1080)
            assert loc["file_size_bytes"] < th.THUMB_MAX_FILE_BYTES

    # Verify Dual-Mode youtube_feed_mockup.png + saved JSON manifests
    feed_path = chapter_dir / report.feed_mockup_path
    assert feed_path.is_file()
    with Image.open(feed_path) as fim:
        assert fim.size == (
            1640,
            1240,
        )  # Dual-Mode #0F0F0F/#FFFFFF + style_contact_sheet.png Band 4
    assert (chapter_dir / "05_output" / "thumbnails" / "thumbnail_plan.json").is_file()
    assert (chapter_dir / "05_output" / "thumbnails" / "packaging_qa_report.json").is_file()

    # Verify youtube_publish_pack.md cleanly updated & idempotent while preserving Spec 3 markers
    pack_path = chapter_dir / "05_output" / "youtube_publish_pack.md"
    pack_v1 = pack_path.read_text(encoding="utf-8")
    assert th.PUBLISH_PACK_THUMBS_START in pack_v1
    assert th.PUBLISH_PACK_THUMBS_END in pack_v1
    assert "When 85% AI Agreement Is Worse Than Guessing" in pack_v1
    assert "thumb_A_skew_coin_flip.png" in pack_v1
    assert "<!-- CTL_SPEC3_EXPLORABLE_LINK -->" in pack_v1
    assert "<!-- CTL_SPEC3_SHORTS_LINKS -->" in pack_v1

    # Re-applying publish pack update is 100% idempotent
    assert th.update_youtube_publish_pack_thumbnails(pack_path, report) is True
    assert pack_path.read_text(encoding="utf-8") == pack_v1

    # Verify --uhd (dpr=3.0 -> 3840x2160 4K UHD strictly < 10 MB)
    uhd_plan = th.ThumbnailPlan(
        theme_id="warm_chalkboard",
        candidates=[plan.candidates[0]],
    )
    uhd_report = th.generate_thumbnails(
        chapter_dir,
        plan=uhd_plan,
        uhd=True,
        skip_vlm_qa=True,
        dry_run=True,
        renderer=shared_renderer,
    )
    assert uhd_report.passed is True, uhd_report.candidates[0].failure_reasons
    assert uhd_report.dpr == th.THUMB_UHD_DPR
    assert uhd_report.candidates[0].width_px == 3840
    assert uhd_report.candidates[0].height_px == 2160
    assert 0 < uhd_report.candidates[0].file_size_bytes < th.THUMB_MAX_FILE_BYTES
    with Image.open(chapter_dir / uhd_report.candidates[0].output_path) as uhd_im:
        assert uhd_im.size == (3840, 2160)

    # Verify synthetic glyph-tofu detector catches unassigned codepoints accurately
    tofu_holder: dict[str, Any] = {}
    shared_renderer.render_static_viewport(
        "<!DOCTYPE html><html><body><div data-thumb-text='primary'>OK</div></body></html>",
        width_px=320,
        height_px=120,
        out_png=tmp_path / "tofu_probe.png",
        inspect_fn=lambda page: tofu_holder.update(
            th.run_playwright_glyph_tofu_check(page, "AB\u0378\u0530")
        ),
    )
    assert tofu_holder["checked_chars"] == 4
    assert tofu_holder["missing_glyph_ratio"] >= 0.5
    assert "\u0378" in tofu_holder["missing_chars"]
    assert "fonts-noto-cjk" in th.CJK_FONT_INSTALL_ADVISORY

    # Verify JPEG quality-95 fallback triggers ONLY when PNG exceeds max_bytes cap (preserving 1920x1080)
    noisy = Image.fromarray(
        np.random.default_rng(7).integers(0, 255, size=(1080, 1920, 3), dtype=np.uint8),
        mode="RGB",
    )
    big_png = tmp_path / "dense_texture.png"
    noisy.save(big_png, format="PNG")
    out_capped, fmt, size_b, dims = th.enforce_youtube_size_cap(big_png, max_bytes=1_000_000)
    assert fmt == "JPEG"
    assert out_capped.suffix == ".jpg"
    assert dims == (1920, 1080)
    assert size_b > 0


# ---------------------------------------------------------------------------
# 7. Dual VLM Math-Consistency Gate (exp1 Regression Lock + Valid Pass + Hook 7.8 + Retry)
# ---------------------------------------------------------------------------


def test_vlm_math_consistency_exp1_regression_lock_and_valid_pairings(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, chapter_dir = _create_workspace_fixture(tmp_path)

    # --- CASE 1: exp1 Math Blind Spot Regression Lock ---
    # s04_b07 ground truth has kappa = 0.48 (positive!), paired with false title "Worse Than a Coin Flip"!
    bad_math_plan = th.ThumbnailPlan(
        theme_id="warm_chalkboard",
        candidates=[
            th.ThumbnailConceptSpec(
                concept_id="A",
                slug="bad_coin_flip_kappa_048",
                layout_archetype="big_number_poster",
                hook_archetype="paradox_metric",
                paired_title="When 85% AI Agreement Is Worse Than a Coin Flip",
                headline_primary="85%",
                headline_secondary="= COIN FLIP",
                accent_role="highlight",
                secondary_accent_role="alert",
                cited_beat_id="s04_b07",
                experiment_ref="ch4_eval_experiment",
                nb3_prompt=(
                    "Right-weighted hand-drawn chalk 10x10 calibration grid illustrating 85% raw "
                    "agreement over matte heritage green-slate with ochre and coral accents."
                ),
            )
        ],
    )

    seen_decision_inputs: list[Any] = []
    seen_helium_calls: list[dict[str, Any]] = []

    def _mock_decision_fail(
        client: Any,
        shared_input: Any,
        questions: Any,
        **kwargs: Any,
    ) -> tuple[dict[str, dict[str, Any]], gemini_qa.CallTelemetry]:
        seen_decision_inputs.append((shared_input, questions))
        answers = {
            "A_mobile_168px_legible": {"noul": 0.95, "confidence": 0.92},
            "A_visual_bible_cohesive": {"noul": 0.91, "confidence": 0.88},
            "A_concept_metaphor_clear": {"noul": 0.89, "confidence": 0.86},
            "A_title_thumb_non_redundant": {"noul": 0.85, "confidence": 0.84},
            "A_math_consistent_with_beat": {"noul": 0.05, "confidence": 0.96},
            "A_duration_badge_unobstructed": {"noul": 0.97, "confidence": 0.95},
            "A_no_clickbait_tropes": {"noul": 0.94, "confidence": 0.92},
            "A_cold_viewer_curiosity_pull": {"noul": 0.88, "confidence": 0.90},
            "A_educational_trust_prestige": {"noul": 0.82, "confidence": 0.89},
        }
        tel = gemini_qa.CallTelemetry(
            model_id="gemini-decision-2",
            endpoint="decisions",
            input_tokens=800,
            cached_input_tokens=0,
            output_tokens=0,
            thought_tokens=0,
            media_output_tokens=0,
            cost_usd=0.00008,
            cost_source="usage_metadata",
        )
        return answers, tel

    def _mock_helium_fail(
        client: Any,
        contents: Any,
        response_schema: Any,
        **kwargs: Any,
    ) -> tuple[Any, gemini_qa.CallTelemetry]:
        seen_helium_calls.append({"contents": contents, "kwargs": kwargs})
        audit = th.HeliumPackagingBatchAudit(
            candidates=[
                th.HeliumCandidatePackagingAudit(
                    concept_id="A",
                    factual_math_check="FAIL",
                    factual_math_rationale=(
                        "Beat s04_b07 establishes kappa = 0.48 (moderate positive agreement above "
                        "chance), directly contradicting the title claim 'Worse Than a Coin Flip'."
                    ),
                    visual_cohesion_score=4.8,
                    cold_viewer_curiosity_score=0.86,
                    educational_trust_prestige_score=0.82,
                    mobile_168px_legible=True,
                    visual_bible_cohesive=True,
                    concept_metaphor_clear=True,
                    title_thumb_non_redundant=True,
                    duration_badge_unobstructed=True,
                    no_clickbait_tropes=True,
                    failure_category="factual_math",
                    critique="Either cite s03_b06 (kappa = -0.58) or remove 'Worse Than a Coin Flip'.",
                )
            ],
            recommended_upload_order=["A"],
            overall_summary="Hard math contradiction detected on Variant A.",
        )
        tel = gemini_qa.CallTelemetry(
            model_id="gemini-helium",
            endpoint="generate_content",
            input_tokens=2200,
            cached_input_tokens=0,
            output_tokens=180,
            thought_tokens=400,
            media_output_tokens=0,
            cost_usd=0.00765,
            cost_source="usage_metadata",
        )
        return audit, tel

    monkeypatch.setattr(gemini_qa, "run_decision_triage", _mock_decision_fail)
    monkeypatch.setattr(gemini_qa, "run_helium_structured_audit", _mock_helium_fail)

    # Pre-seed clean RGBA plate so dry_run=False exercises full VLM QA offline without NB3 calls
    clean_plate = _write_clean_rgba_plate(chapter_dir / "hero_rgba_vlm.png", (512, 512))
    bad_math_plan_rgba = bad_math_plan.model_copy(
        update={
            "candidates": [
                bad_math_plan.candidates[0].model_copy(
                    update={"reuse_transparent_plate": str(clean_plate)}
                )
            ]
        }
    )

    fail_report = th.generate_thumbnails(
        chapter_dir,
        plan=bad_math_plan_rgba,
        skip_vlm_qa=False,
        dry_run=False,
        client=SimpleNamespace(),
        renderer=shared_renderer,
    )

    assert fail_report.passed is False
    assert fail_report.candidates[0].factual_math_check == "FAIL"
    assert fail_report.candidates[0].passed is False
    assert any("factual_math_check=FAIL" in r for r in fail_report.candidates[0].failure_reasons)
    # Verify all 9 Stage 1 V6 decision checks were requested
    asked_keys = set(seen_decision_inputs[0][1].keys())
    for chk in th.DECISION_TRIAGE_CHECKS:
        assert f"A_{chk}" in asked_keys
    # Verify ground_truth_claim JSON for s04_b07 was passed to Stage 2 Helium with thinking_level="low"
    assert seen_helium_calls[0]["kwargs"]["thinking_level"] == "low"
    prompt_str = str(seen_helium_calls[0]["contents"][0])
    assert "s04_b07" in prompt_str
    assert "email_85_80_kappa" in prompt_str

    # --- CASE 2: Valid s03_b06 (skew=-0.58) & s04_b07 (marginal=0.48) Pass + >= 3.4 Calibration ---
    valid_pairings_plan = th.ThumbnailPlan(
        theme_id="warm_chalkboard",
        candidates=[
            th.ThumbnailConceptSpec(
                concept_id="A",
                slug="valid_s03_neg_kappa",
                layout_archetype="big_number_poster",
                hook_archetype="paradox_metric",
                paired_title="When 85% AI Agreement Is Worse Than Guessing",
                headline_primary="85%",
                headline_secondary="= COIN FLIP",
                cited_beat_id="s03_b06",
                experiment_ref="ch4_eval_experiment",
                nb3_prompt="Right-weighted 95/5 skew chance matrix sketched on warm chalkboard canvas.",
                reuse_transparent_plate=str(clean_plate),
            ),
            th.ThumbnailConceptSpec(
                concept_id="B",
                slug="valid_s04_pos_kappa",
                layout_archetype="magnified_anomaly",
                hook_archetype="mechanism_anomaly",
                paired_title="When 85% Raw Score Hides 71% Pure Chance",
                headline_primary="85% RAW",
                headline_secondary=None,
                text_pocket="upper_left",
                cited_beat_id="s04_b07",
                experiment_ref="ch4_eval_experiment",
                nb3_prompt="Macro 85%/80% marginal grid prism sketched cleanly on warm chalkboard.",
                reuse_transparent_plate=str(clean_plate),
            ),
        ],
    )

    def _mock_decision_pass(
        client: Any,
        shared_input: Any,
        questions: Any,
        **kwargs: Any,
    ) -> tuple[dict[str, dict[str, Any]], gemini_qa.CallTelemetry]:
        answers = {k: {"noul": 0.92, "confidence": 0.90} for k in questions}
        tel = gemini_qa.CallTelemetry(
            model_id="gemini-decision-2",
            endpoint="decisions",
            input_tokens=900,
            cached_input_tokens=0,
            output_tokens=0,
            thought_tokens=0,
            media_output_tokens=0,
            cost_usd=0.00009,
            cost_source="usage_metadata",
        )
        return answers, tel

    def _mock_helium_pass(
        client: Any,
        contents: Any,
        response_schema: Any,
        **kwargs: Any,
    ) -> tuple[Any, gemini_qa.CallTelemetry]:
        audit = th.HeliumPackagingBatchAudit(
            candidates=[
                th.HeliumCandidatePackagingAudit(
                    concept_id="A",
                    factual_math_check="PASS",
                    factual_math_rationale="s03_b06 proves 95/5 skew yields Pe=0.905, kappa=-0.58.",
                    visual_cohesion_score=3.5,  # Gate 1/2 calibration: >= 3.4 with all flags True PASSES!
                    cold_viewer_curiosity_score=0.84,
                    educational_trust_prestige_score=0.78,
                ),
                th.HeliumCandidatePackagingAudit(
                    concept_id="B",
                    factual_math_check="PASS",
                    factual_math_rationale="s04_b07 proves 85%/80% marginals yield Pe=0.710, kappa=0.48.",
                    visual_cohesion_score=3.6,
                    cold_viewer_curiosity_score=0.81,
                    educational_trust_prestige_score=0.79,
                ),
            ],
            recommended_upload_order=["A", "B"],
            overall_summary="Both pairings mathematically verified.",
        )
        tel = gemini_qa.CallTelemetry(
            model_id="gemini-helium",
            endpoint="generate_content",
            input_tokens=2400,
            cached_input_tokens=0,
            output_tokens=210,
            thought_tokens=300,
            media_output_tokens=0,
            cost_usd=0.0074,
            cost_source="usage_metadata",
        )
        return audit, tel

    monkeypatch.setattr(gemini_qa, "run_decision_triage", _mock_decision_pass)
    monkeypatch.setattr(gemini_qa, "run_helium_structured_audit", _mock_helium_pass)

    pass_report = th.generate_thumbnails(
        chapter_dir,
        plan=valid_pairings_plan,
        skip_vlm_qa=False,
        dry_run=False,
        client=SimpleNamespace(),
        renderer=shared_renderer,
    )
    assert pass_report.passed is True, [c.failure_reasons for c in pass_report.candidates]
    assert all(c.factual_math_check == "PASS" for c in pass_report.candidates)
    assert pass_report.candidates[0].visual_cohesion_score == 3.5

    # --- CASE 3: Gate 2 Hook 7.8 --video-uri 0s..35s Slice + Bounded Max-1 Free Copy Retry ---
    retry_helium_calls: list[dict[str, Any]] = []

    def _mock_helium_retry_then_pass(
        client: Any,
        contents: Any,
        response_schema: Any,
        **kwargs: Any,
    ) -> tuple[Any, gemini_qa.CallTelemetry]:
        retry_helium_calls.append({"contents": contents, "kwargs": kwargs})
        call_num = len(retry_helium_calls)
        if call_num == 1:
            audit = th.HeliumPackagingBatchAudit(
                candidates=[
                    th.HeliumCandidatePackagingAudit(
                        concept_id="A",
                        factual_math_check="PASS",
                        visual_cohesion_score=4.2,
                        cold_viewer_curiosity_score=0.84,
                        educational_trust_prestige_score=0.80,
                        title_thumb_non_redundant=False,
                        failure_category="typography_or_copy_only",
                        suggested_headline_primary="85%",
                        suggested_headline_secondary="= COIN FLIP",
                        suggested_paired_title="Why Raw Agreement Misleads AI Eval Engineers",
                        critique="Reduce title/thumb repetition.",
                    ),
                    th.HeliumCandidatePackagingAudit(
                        concept_id="B",
                        factual_math_check="PASS",
                        visual_cohesion_score=4.3,
                        cold_viewer_curiosity_score=0.83,
                        educational_trust_prestige_score=0.81,
                    ),
                ],
                recommended_upload_order=["A", "B"],
            )
        else:
            audit = th.HeliumPackagingBatchAudit(
                candidates=[
                    th.HeliumCandidatePackagingAudit(
                        concept_id="A",
                        factual_math_check="PASS",
                        visual_cohesion_score=4.3,
                        cold_viewer_curiosity_score=0.87,
                        educational_trust_prestige_score=0.84,
                        title_thumb_non_redundant=True,
                        first_30s_promise_aligned=True,
                        inline_preview_0_8s_aligned=True,
                        no_black_fade_or_logo_bumper=True,
                    ),
                    th.HeliumCandidatePackagingAudit(
                        concept_id="B",
                        factual_math_check="PASS",
                        visual_cohesion_score=4.3,
                        cold_viewer_curiosity_score=0.83,
                        educational_trust_prestige_score=0.81,
                        first_30s_promise_aligned=True,
                        inline_preview_0_8s_aligned=True,
                        no_black_fade_or_logo_bumper=True,
                    ),
                ],
                recommended_upload_order=["A", "B"],
            )
        tel = gemini_qa.CallTelemetry(
            model_id="gemini-helium",
            endpoint="generate_content",
            input_tokens=3700,
            cached_input_tokens=0,
            output_tokens=200,
            thought_tokens=250,
            media_output_tokens=0,
            cost_usd=0.0089,
            cost_source="usage_metadata",
        )
        return audit, tel

    monkeypatch.setattr(gemini_qa, "run_helium_structured_audit", _mock_helium_retry_then_pass)

    retry_report = th.generate_thumbnails(
        chapter_dir,
        plan=valid_pairings_plan,
        video_uri="https://generativelanguage.googleapis.com/v1beta/files/ch04_draft",
        skip_vlm_qa=False,
        dry_run=False,
        client=SimpleNamespace(),
        renderer=shared_renderer,
    )
    assert retry_report.passed is True, [c.failure_reasons for c in retry_report.candidates]
    assert len(retry_helium_calls) == 2
    # Gate 2 Hook 7.8: strictly sliced to 0s..35s!
    assert retry_helium_calls[0]["kwargs"]["start_offset"] == "0s"
    assert retry_helium_calls[0]["kwargs"]["end_offset"] == "35s"
    assert retry_report.candidates[0].retry_count == 1
    assert retry_report.candidates[0].paired_title == "Why Raw Agreement Misleads AI Eval Engineers"
    assert retry_report.candidates[1].retry_count == 0


# ---------------------------------------------------------------------------
# 8. CLI Entrypoint (`--dry-run --locales ... --json`)
# ---------------------------------------------------------------------------


def test_cli_entrypoint_auto_drafts_plan_and_emits_valid_json(
    tmp_path: Path,
) -> None:
    _, chapter_dir = _create_workspace_fixture(tmp_path)
    env = dict(os.environ)
    env.pop("GEMINI_API_KEY", None)
    env["CTL_PLUGIN_ROOT"] = str(REPO_ROOT)

    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "thumbnails.py"),
            "--workspace",
            str(chapter_dir),
            "--dry-run",
            "--locales",
            "es-419,ja-JP",
            "--json",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0, f"CLI failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    parsed = th.ThumbnailPackagingReport.model_validate_json(proc.stdout)
    assert parsed.passed is True
    assert parsed.theme_id == "warm_chalkboard"
    assert parsed.dpr == th.THUMB_DEFAULT_DPR
    assert parsed.dry_run is True
    assert len(parsed.candidates) == 3
    assert len({c.layout_archetype for c in parsed.candidates}) == 3
    assert all(c.width_px == 1920 and c.height_px == 1080 for c in parsed.candidates)
    assert parsed.duration_label == "23:26"
    assert parsed.publish_pack_updated is True
