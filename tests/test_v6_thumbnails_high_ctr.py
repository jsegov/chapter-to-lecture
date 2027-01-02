"""Comprehensive offline test suite for the V6 3-Theme 4-Layout High-CTR Thumbnail Studio.

100% offline, TeX-free, GEMINI_API_KEY-free suite covering:
  1. All 4 orthogonal layouts (big_number_poster, full_bleed_paradox [0 words unlocked],
     magnified_anomaly, split_reality) x all 3 V6 themes (warm_chalkboard, engineering_vellum,
     editorial_broadsheet) at 1920x1080 (dpr=1.5) and --uhd 3840x2160 (dpr=3.0) < 10 MB.
  2. Float dpr scale parity, vendored offline rough.js overlays (outline_black_stroke=False,
     zero #000000 strokes on warm_chalkboard), zero <48px text, zero duration-badge overlaps,
     zero external URLs, and zero JS errors.
  3. enforce_youtube_size_cap(): preserves 1920x1080 & 3840x2160 PNGs < 10 MB without
     downscaling to 1280x720, --legacy-2mb JPEG fallback, rejects < 1280x720.
  4. audit_thumbnail_feed_photometry(): PASS on luminous warm_chalkboard and keylined
     engineering_vellum / editorial_broadsheet; FAIL on dim chalkboard, Split-Mat sidebar,
     4-sided yellow frame on chalk, and unbordered light paper dissolving into #FFFFFF.
  5. lint_thumbnail_jargon(): hard-blocks Greek symbols, formula pills, insider jargon,
     kicker pills, and dense fragments; accepts crisp zero-jargon winners.
  6. validate_orthogonal_trio(): enforces unique layouts, <= 1 zero-word cover, and
     text-anchored Slot A in a 3-slot Test & Compare trio.
  7. Refined <= 1 bridge-token compute_title_thumb_overlap() & lint_paired_title() prestige guard.
  8. Dual VLM Gate (cold_viewer_curiosity >= 0.70 AND educational_trust_prestige >= 0.65 +
     factual_math_check == "PASS") & bounded max-1 free Playwright copy retry on low-prestige titles.
  9. $0 localization (es-419, ja-JP) with cached hero reuse, 0-word pass-through, non-destructive
     locale addition, and Dual-Mode (#0F0F0F Dark + #FFFFFF Light) youtube_feed_sheet.html.
 10. t=0:00-0:08 muted inline feed-preview continuity (check_inline_preview_0_8s_frames &
     inline_preview_0_8s_clean) across thumbnails.py and critic_audit.py.
"""

from __future__ import annotations

import base64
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
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import critic_audit
import ctl_tokens
import gemini_qa
import render_assets as ra
import schemas
import thumbnails as th

ALL_V6_THEMES: tuple[schemas.ThemeId, ...] = (
    "warm_chalkboard",
    "engineering_vellum",
    "editorial_broadsheet",
)
ALL_V6_LAYOUTS: tuple[th.LayoutArchetype, ...] = (
    "big_number_poster",
    "full_bleed_paradox",
    "magnified_anomaly",
    "split_reality",
)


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
# Offline Fixture & Media Builders
# ---------------------------------------------------------------------------


def _concept_for_layout(
    layout: th.LayoutArchetype,
    *,
    concept_id: th.ConceptId = "A",
) -> th.ThumbnailConceptSpec:
    """Build a canonical zero-jargon V6 ThumbnailConceptSpec for a given layout archetype."""
    if layout == "big_number_poster":
        return th.ThumbnailConceptSpec(
            concept_id=concept_id,
            slug="stat_coin_flip",
            layout_archetype="big_number_poster",
            hook_archetype="paradox_metric",
            paired_title="When 85% AI Agreement Is Worse Than Guessing",
            headline_primary="85%",
            headline_secondary="= COIN FLIP",
            text_pocket="left",
            accent_role="highlight",
            secondary_accent_role="alert",
            annotation=th.AnnotationOverlaySpec(kind="underline_accent", accent_role="alert"),
            cited_beat_id="s03_b06",
            nb3_prompt=(
                "Oversized balance scale tipping dramatically under skewed calibration blocks "
                "positioned on the right half and bleeding boldly off frame edges."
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
        )
    if layout == "full_bleed_paradox":
        return th.ThumbnailConceptSpec(
            concept_id=concept_id,
            slug="zero_word_verdict_clash",
            layout_archetype="full_bleed_paradox",
            hook_archetype="visual_riddle",
            paired_title="Why Senior Engineers Can't Agree If AI Works",
            headline_primary=None,
            headline_secondary=None,
            text_pocket="upper_left",
            accent_role="pass",
            secondary_accent_role="alert",
            annotation=th.AnnotationOverlaySpec(kind="none"),
            cited_beat_id="s01_b05",
            nb3_prompt=(
                "Full-bleed visual riddle of two oversized verdict cards colliding over one "
                "technical specimen, one boldly stamped green check and one slashed coral cross."
            ),
            localized_copy={
                "es-419": {
                    "title": "Por qué ingenieros senior no coinciden si la IA funciona",
                },
                "ja-JP": {
                    "title": "なぜシニアエンジニアはAIの品質で意見が割れるのか",
                },
            },
        )
    if layout == "magnified_anomaly":
        return th.ThumbnailConceptSpec(
            concept_id=concept_id,
            slug="same_ai_loop",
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
                rough_seed=77,
            ),
            cited_beat_id="s08_b04",
            nb3_prompt=(
                "Extreme macro close-up of twin automated evaluation scorecards wired back into "
                "one hidden shared model cable centered at the right-center focal coordinate."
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
        )
    return th.ThumbnailConceptSpec(
        concept_id=concept_id,
        slug="tuesday_vs_friday_drift",
        layout_archetype="split_reality",
        hook_archetype="contrast_split",
        paired_title="Why the Exact Same Rubric Flips Scores Over Time",
        headline_primary="TUESDAY",
        headline_secondary="FRIDAY",
        text_pocket="top_split",
        accent_role="pass",
        secondary_accent_role="alert",
        annotation=th.AnnotationOverlaySpec(kind="split_divider", accent_role="ink"),
        cited_beat_id="s01_b05",
        nb3_prompt=(
            "Symmetric diptych comparing identical engineering review artifacts graded cleanly "
            "on Tuesday versus drifting silently by Friday with top band clear for twin labels."
        ),
        localized_copy={
            "es-419": {
                "primary": "MARTES",
                "secondary": "VIERNES",
                "title": "Por qué la misma evaluación cambia resultados con los días",
            },
            "ja-JP": {
                "primary": "火曜日",
                "secondary": "金曜日",
                "title": "同じ基準なのに数日で評価が反転する理由",
            },
        },
    )


def _create_v6_workspace(
    tmp_path: Path,
    *,
    theme_id: schemas.ThemeId = "warm_chalkboard",
    with_style_sheet: bool = True,
) -> tuple[Path, Path]:
    """Create a minimal V6 chapter workspace + Visual Bible with canonical PLATE_ORDER."""
    book_dir = tmp_path / f"book_{theme_id}"
    ws = book_dir / "ch04_eval_alignment"
    (ws / "02_pedagogy").mkdir(parents=True, exist_ok=True)
    (ws / "05_output").mkdir(parents=True, exist_ok=True)

    def _beat(bid: str, cid: str, spoken: str, caption: str) -> dict[str, Any]:
        return {
            "beat_id": bid,
            "tts_chunk_id": cid,
            "pedagogical_intent": "demonstrate_paradox",
            "audio_track": {
                "spoken_text": spoken,
                "caption_text": caption,
                "style_cue": "exposition",
                "visual_hold_s": 0.5,
                "pause_and_ponder": False,
                "estimated_speech_sec": 6.0,
            },
            "visual_track": {
                "on_screen_text_max_words": 10,
                "active_equation_lines": 0,
                "display_latex": [],
                "asset_refs": [],
                "visual_events": [{"trigger": "beat_start", "action": "reveal_stage"}],
            },
        }

    def _scene(
        sid: str, idx: int, act: str, title: str, beats: list[dict[str, Any]]
    ) -> dict[str, Any]:
        return {
            "scene_id": sid,
            "scene_index": idx,
            "act": act,
            "title": title,
            "chapter_marker_label": title,
            "music_mood": "curiosity",
            "visual_modality": "manim",
            "estimated_duration_sec": 300.0,
            "active_palette_keys": ["BLUE", "GREEN", "RED", "YELLOW"],
            "source_grounding": {"source_pages": [idx]},
            "canvas_entry_state": "clean_stage",
            "canvas_exit_state": "clean_stage",
            "audio_manifest_ref": f"03_audio/{sid}_audio_manifest.json",
            "beats": beats,
        }

    storyboard = {
        "schema_version": "1.0",
        "book_id": "evals_for_ai_engineers",
        "chapter_id": "ch04_eval_alignment",
        "lesson_id": "cohens_kappa_alignment",
        "title": "Why Raw Agreement Lies in AI Evals",
        "running_example": "Three engineers grade a single-family duplex listing trace.",
        "target_duration_sec": 900,
        "scenes": [
            _scene(
                "scene_01_duplex",
                1,
                "act1_hook",
                "The Duplex Split",
                [
                    _beat(
                        "s01_b05",
                        "s01_chunk_01",
                        "Two senior engineers mark PASS while one marks FAIL on the exact same AI trace.",
                        "Two engineers mark PASS while one marks FAIL.",
                    )
                ],
            ),
            _scene(
                "scene_03_skew",
                2,
                "act3_visual_discovery",
                "The 95/5 Skew Trap",
                [
                    _beat(
                        "s03_b06",
                        "s03_chunk_01",
                        "Under 95/5 class skew, 85% raw agreement drops below chance to kappa = -0.58.",
                        "95/5 skew: 85% raw -> kappa = -0.58 (worse than chance).",
                    )
                ],
            ),
            _scene(
                "scene_08_collusion",
                3,
                "act6_caveats_misconceptions",
                "Correlated Judge Collusion",
                [
                    _beat(
                        "s08_b04",
                        "s08_chunk_01",
                        "Two correlated AI judges share the same bias, faking 95% agreement at 58% precision.",
                        "Correlated AI judges fake 95% agreement at 58% precision.",
                    )
                ],
            ),
        ],
    }
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", storyboard)

    # Set theme on project.json and Visual Bible
    now = datetime.now(UTC)
    proj = schemas.ProjectManifest(
        schema_version="1.0",
        book_id="evals_for_ai_engineers",
        chapter_id="ch04_eval_alignment",
        chapter_title="Why Raw Agreement Lies in AI Evals",
        created_at=now,
        updated_at=now,
        config=schemas.ProjectConfig(theme_id=theme_id),
    )
    schemas.save_project_manifest(proj, ws / "project.json")

    theme_manifest = schemas.load_theme_manifest(theme_id)
    bg_rgb = ctl_tokens.hex_to_rgb(theme_manifest.surfaces.canvas_bg)
    vb_dir = book_dir / "visual_bible"
    vb_dir.mkdir(parents=True, exist_ok=True)
    plates: dict[str, Any] = {}
    for pid in schemas.PLATE_ORDER:
        p = vb_dir / f"{pid}.png"
        if pid in ("ref_metaphor_object", "ref_human_cast"):
            arr = np.zeros((128, 128, 4), dtype=np.uint8)
            arr[16:112, 16:112, :3] = (242, 237, 226)
            arr[16:112, 16:112, 3] = 255
            Image.fromarray(arr, mode="RGBA").save(p, format="PNG")
            is_rgba = True
        else:
            Image.new("RGB", (160, 90), bg_rgb).save(p, format="PNG")
            is_rgba = False
        plates[pid] = {
            "plate_id": pid,
            "path": f"visual_bible/{pid}.png",
            "sha256": schemas.file_sha256(p),
            "role": f"Master {pid}",
            "transparent_rgba": is_rgba,
            "width_px": 128 if is_rgba else 160,
            "height_px": 128 if is_rgba else 90,
        }

    sheet_path = vb_dir / "style_contact_sheet.png"
    if with_style_sheet:
        Image.new("RGB", (640, 360), bg_rgb).save(sheet_path, format="PNG")

    cast_sheet = vb_dir / "cast_poses_rgba.png"
    arr = np.zeros((128, 192, 4), dtype=np.uint8)
    arr[16:112, 16:176, :3] = (242, 207, 109)
    arr[16:112, 16:176, 3] = 255
    Image.fromarray(arr, mode="RGBA").save(cast_sheet, format="PNG")

    vb_payload = {
        "schema_version": "1.0",
        "book_id": "evals_for_ai_engineers",
        "aesthetic_preset": theme_id,
        "reference_plates": plates,
        "style_contact_sheet_path": "visual_bible/style_contact_sheet.png",
        "approved": True,
        "created_at": now.isoformat(),
        "visual_bible_sha256": schemas.canonical_sha256(
            {"theme": theme_id, "plates": list(plates)}
        ),
        "world_kit": {
            "world_archetype": "cyclic_lifecycle_campus",
            "scope_mode": "full_book",
            "silhouette_sheet_path": "visual_bible/cast_poses_rgba.png",
            "silhouette_sheet_sha256": schemas.file_sha256(cast_sheet),
            "approved": True,
        },
    }
    schemas.save_json_atomic(book_dir / "visual_bible.json", vb_payload)
    return book_dir, ws


def _encode_rgb_frames_to_mp4(
    out_mp4: Path,
    frames: list[np.ndarray],
    *,
    fps: int = 5,
) -> Path:
    """Fast deterministic pure-NumPy -> FFmpeg H.264 encoder for 0..8s continuity tests."""
    h, w, c = frames[0].shape
    assert c == 3
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    raw_bytes = b"".join(np.ascontiguousarray(fr, dtype=np.uint8).tobytes() for fr in frames)
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{w}x{h}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, input=raw_bytes, capture_output=True, check=False)
    assert proc.returncode == 0, f"FFmpeg encoding failed: {proc.stderr.decode('utf-8', 'ignore')}"
    return out_mp4


def _build_animated_hook_mp4(
    out_mp4: Path,
    *,
    theme_id: schemas.ThemeId,
    duration_s: float = 8.4,
    fps: int = 5,
) -> Path:
    """Create a real 8.4s animated MP4 with moving theme-native visual hook from t=0s."""
    theme = schemas.load_theme_manifest(theme_id)
    bg = np.array(ctl_tokens.hex_to_rgb(theme.surfaces.canvas_bg), dtype=np.uint8)
    fg1 = np.array(ctl_tokens.hex_to_rgb(theme.surfaces.text_primary), dtype=np.uint8)
    fg2 = np.array(ctl_tokens.hex_to_rgb(theme.accents.primary), dtype=np.uint8)
    fg3 = np.array(ctl_tokens.hex_to_rgb(theme.accents.negative), dtype=np.uint8)

    w, h = 320, 180
    n_frames = round(duration_s * fps)
    frames: list[np.ndarray] = []
    for idx in range(n_frames):
        frac = idx / float(max(1, n_frames - 1))
        fr = np.broadcast_to(bg, (h, w, 3)).copy()
        # Moving horizontal/vertical visual subject so foreground_fraction >= 0.25 & MAE >= 0.08
        x0 = round(16 + frac * 150)
        fr[24:152, x0 : x0 + 120] = fg1
        x1 = round(190 - frac * 140)
        fr[46:138, x1 : x1 + 96] = fg2
        y2 = round(16 + frac * 80)
        fr[y2 : y2 + 52, 110:210] = fg3
        frames.append(fr)
    return _encode_rgb_frames_to_mp4(out_mp4, frames, fps=fps)


# ---------------------------------------------------------------------------
# 1. All 4 Orthogonal Layouts x All 3 Themes (1920x1080 FHD + 3840x2160 UHD)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("theme_id", ALL_V6_THEMES)
def test_render_all_4_layouts_across_all_3_themes_fhd_1920x1080(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
    theme_id: schemas.ThemeId,
) -> None:
    """Render every V6 layout on every V6 theme at 1920x1080 (dpr=1.5) offline with 0 errors."""
    theme_manifest = schemas.load_theme_manifest(theme_id)
    tokens = ctl_tokens.compile_tokens_dict(theme_manifest.model_dump(mode="python"))

    for layout in ALL_V6_LAYOUTS:
        concept = _concept_for_layout(layout)
        hero_png = tmp_path / f"hero_{theme_id}_{layout}.png"
        th._generate_dry_run_hero_png(
            concept,
            hero_png,
            theme_manifest=theme_manifest,
            target_size=(1920, 1080),
            tokens=tokens,
        )
        out_png = tmp_path / f"out_{theme_id}_{layout}.png"
        res = th.render_single_thumbnail(
            concept,
            hero_path=hero_png,
            hero_is_transparent_rgba=False,
            out_png=out_png,
            renderer=shared_renderer,
            theme_manifest=theme_manifest,
            tokens=tokens,
            dpr=th.THUMB_DEFAULT_DPR,
        )

        assert res["width_px"] == 1920
        assert res["height_px"] == 1080
        assert res["output_format"] == "PNG"
        assert 0 < res["file_size_bytes"] < th.THUMB_MAX_FILE_BYTES
        assert res["blocked_urls"] == []
        assert res["js_errors"] == []

        dom = res["dom_qa"]
        assert dom["passed"] is True, f"{theme_id}/{layout} DOM issues: {dom['issues']}"
        assert dom["issues"] == []
        for elem in dom["text_elements"]:
            assert float(elem["fontSizePx"]) >= th.THUMB_MIN_ANY_TEXT_FONT_PX

        if layout == "full_bleed_paradox":
            assert dom["display_word_count"] == 0
        else:
            assert dom["rough_path_count"] > 0
        if theme_id == "warm_chalkboard":
            assert dom["black_stroke_paths"] == 0

        photo = res["photometry"]
        assert photo["passed"] is True, f"{theme_id}/{layout} photometry issues: {photo['issues']}"
        with Image.open(res["output_path"]) as im:
            assert im.size == (1920, 1080)


def test_render_uhd_4k_3840x2160_and_float_dpr_scale_parity(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    """Verify float dpr=1.5 -> 1920x1080, --uhd dpr=3.0 -> 3840x2160 < 10 MB, and NB3 2K upgrade."""
    # Direct regression lock for float dpr support in render_static_viewport (no int(dpr) truncation!)
    html = (
        "<!DOCTYPE html><html><body style='margin:0;width:1280px;height:720px;"
        "background:#19231F;'></body></html>"
    )
    p_fhd = tmp_path / "float_dpr_1_5.png"
    p_uhd = tmp_path / "float_dpr_3_0.png"
    shared_renderer.render_static_viewport(
        html, width_px=1280, height_px=720, dpr=1.5, out_png=p_fhd
    )
    shared_renderer.render_static_viewport(
        html, width_px=1280, height_px=720, dpr=3.0, out_png=p_uhd
    )
    with Image.open(p_fhd) as im_fhd:
        assert im_fhd.size == (1920, 1080)
    with Image.open(p_uhd) as im_uhd:
        assert im_uhd.size == (3840, 2160)

    # 1. End-to-end --uhd on light-paper engineering_vellum (0-word full_bleed_paradox + 6px keyline)
    _, ws_vellum = _create_v6_workspace(tmp_path / "uhd_vellum", theme_id="engineering_vellum")
    vellum_plan = th.ThumbnailPlan(
        theme_id="engineering_vellum",
        candidates=[_concept_for_layout("full_bleed_paradox", concept_id="A")],
    )
    vellum_rep = th.generate_thumbnails(
        ws_vellum,
        plan=vellum_plan,
        theme_id="engineering_vellum",
        uhd=True,
        skip_vlm_qa=True,
        dry_run=True,
        renderer=shared_renderer,
    )
    assert vellum_rep.passed is True, vellum_rep.candidates[0].failure_reasons
    assert vellum_rep.dpr == th.THUMB_UHD_DPR
    assert vellum_rep.candidates[0].width_px == 3840
    assert vellum_rep.candidates[0].height_px == 2160
    assert 0 < vellum_rep.candidates[0].file_size_bytes < th.THUMB_MAX_FILE_BYTES
    with Image.open(ws_vellum / vellum_rep.candidates[0].output_path) as im_v:
        assert im_v.size == (3840, 2160)

    # 2. End-to-end --uhd on warm_chalkboard verifying NB3 image_size=="2K" upgrade & 3840x2160 < 10 MB
    _, ws_nb3 = _create_v6_workspace(tmp_path / "uhd_nb3", theme_id="warm_chalkboard")
    theme_manifest = schemas.load_theme_manifest("warm_chalkboard")
    tokens = ctl_tokens.compile_tokens_dict(theme_manifest.model_dump(mode="python"))
    concept = _concept_for_layout("big_number_poster", concept_id="A")
    hero_buf_path = tmp_path / "uhd_mock_hero.png"
    th._generate_dry_run_hero_png(
        concept,
        hero_buf_path,
        theme_manifest=theme_manifest,
        target_size=(2688, 1512),
        tokens=tokens,
    )
    fake_b64 = base64.b64encode(hero_buf_path.read_bytes()).decode("ascii")
    nb3_calls: list[dict[str, Any]] = []

    class _FakeInteractions:
        def create(self, **kwargs: Any) -> dict[str, Any]:
            nb3_calls.append(kwargs)
            return {
                "id": "ix_uhd_01",
                "outputs": [{"type": "image", "mime_type": "image/png", "data": fake_b64}],
                "usage": {
                    "total_input_tokens": 900,
                    "total_output_tokens": 1680,
                    "total_thought_tokens": 1200,
                    "output_tokens_by_modality": [{"modality": "IMAGE", "tokens": 1680}],
                },
            }

    uhd_nb3_rep = th.generate_thumbnails(
        ws_nb3,
        plan=th.ThumbnailPlan(theme_id="warm_chalkboard", candidates=[concept]),
        uhd=True,
        skip_vlm_qa=True,
        dry_run=False,
        client=SimpleNamespace(interactions=_FakeInteractions()),
        renderer=shared_renderer,
    )
    assert uhd_nb3_rep.passed is True, uhd_nb3_rep.candidates[0].failure_reasons
    assert uhd_nb3_rep.dpr == th.THUMB_UHD_DPR
    assert uhd_nb3_rep.candidates[0].width_px == 3840
    assert uhd_nb3_rep.candidates[0].height_px == 2160
    assert 0 < uhd_nb3_rep.candidates[0].file_size_bytes < th.THUMB_MAX_FILE_BYTES
    assert len(nb3_calls) == 1
    assert nb3_calls[0]["response_format"]["image_size"] == "2K"
    with Image.open(ws_nb3 / uhd_nb3_rep.candidates[0].hero_image_path) as him:
        assert him.size == (3840, 2160)


def test_vendored_roughjs_offline_overlays_and_no_black_chalk_stroke(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    """Verify vendored rough.js loads offline, draws non-empty paths, and bans #000000 on chalk."""
    # Structural Pydantic ban: outline_black_stroke MUST be False
    with pytest.raises(ValidationError):
        th.AnnotationOverlaySpec(kind="focal_circle_arrow", outline_black_stroke=True)  # type: ignore[arg-type]

    theme_manifest = schemas.load_theme_manifest("warm_chalkboard")
    tokens = ctl_tokens.compile_tokens_dict(theme_manifest.model_dump(mode="python"))

    for kind in ("focal_circle_arrow", "split_divider", "underline_accent", "verdict_stamps"):
        base_layout: th.LayoutArchetype = (
            "split_reality" if kind == "split_divider" else "magnified_anomaly"
        )
        concept = _concept_for_layout(base_layout).model_copy(
            update={
                "annotation": th.AnnotationOverlaySpec(
                    kind=kind,
                    target_cx_pct=64.0,
                    target_cy_pct=54.0,
                    target_rx_pct=16.0,
                    target_ry_pct=20.0,
                    accent_role="alert",
                    arrow_accent_role="highlight",
                    rough_seed=99,
                )
            }
        )
        hero_png = tmp_path / f"rough_hero_{kind}.png"
        th._generate_dry_run_hero_png(
            concept,
            hero_png,
            theme_manifest=theme_manifest,
            target_size=(1920, 1080),
            tokens=tokens,
        )
        res = th.render_single_thumbnail(
            concept,
            hero_path=hero_png,
            hero_is_transparent_rgba=False,
            out_png=tmp_path / f"rough_out_{kind}.png",
            renderer=shared_renderer,
            theme_manifest=theme_manifest,
            tokens=tokens,
        )
        assert res["blocked_urls"] == []
        assert res["dom_qa"]["passed"] is True, res["dom_qa"]["issues"]
        assert res["dom_qa"]["rough_path_count"] >= 2
        assert res["dom_qa"]["black_stroke_paths"] == 0

    # Verify DOM QA actively catches injected #000000 cartoon stroke on warm_chalkboard!
    bad_stroke_html = """<!DOCTYPE html>
<html>
<head><style>
  html, body { margin: 0; width: 1280px; height: 720px; background: #19231F; }
  #thumb-root { position: relative; width: 1280px; height: 720px; }
  .h1 { position: absolute; left: 48px; top: 48px; font-size: 96px; font-family: 'Inter', sans-serif; color: #F2EDE2; }
</style></head>
<body>
  <div id="thumb-root">
    <div class="h1" data-thumb-text="primary">SAME AI.</div>
    <svg id="thumb-rough-svg" viewBox="0 0 1280 720" width="1280" height="720">
      <path d="M 500 300 L 700 400" stroke="#000000" stroke-width="8" fill="none" />
    </svg>
  </div>
</body>
</html>"""
    captured: dict[str, Any] = {}
    page_errors: list[str] = []

    def _inspect_black(page: Any) -> None:
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        captured.update(
            th.inspect_thumbnail_dom_and_glyphs(
                page,
                layout_archetype="magnified_anomaly",
                theme_id="warm_chalkboard",
            )
        )

    shared_renderer.render_static_viewport(
        bad_stroke_html,
        width_px=1280,
        height_px=720,
        out_png=tmp_path / "bad_black_stroke.png",
        inspect_fn=_inspect_black,
    )
    assert page_errors == []
    assert captured["passed"] is False
    assert captured["black_stroke_paths"] == 1
    assert any("banned_black_outline_stroke_on_chalk" in i for i in captured["issues"])


# ---------------------------------------------------------------------------
# 2. Zero-Word Unlock & Per-Archetype Word Caps
# ---------------------------------------------------------------------------


def test_zero_word_unlock_exclusive_to_full_bleed_paradox_and_layout_caps(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    """0 words is unlocked ONLY on full_bleed_paradox across Pydantic AND DOM QA."""
    fbp = _concept_for_layout("full_bleed_paradox")
    assert fbp.headline_primary is None and fbp.headline_secondary is None

    for non_zero_layout in ("big_number_poster", "magnified_anomaly", "split_reality"):
        with pytest.raises(ValidationError, match="0-word thumbnails are unlocked ONLY"):
            th.ThumbnailConceptSpec(
                concept_id="A",
                slug="illegal_zero_word",
                layout_archetype=non_zero_layout,
                hook_archetype="paradox_metric",
                paired_title="Why Raw Agreement Misleads AI Engineering Teams",
                headline_primary=None,
                headline_secondary=None,
                cited_beat_id="s03_b06",
                nb3_prompt="Hand-drawn chalk balance diagram filling right half of warm chalkboard.",
            )

    # split_reality requires both left & right labels and allows up to 4 words
    with pytest.raises(ValidationError, match="requires both left"):
        th.ThumbnailConceptSpec(
            concept_id="A",
            slug="missing_right_split",
            layout_archetype="split_reality",
            hook_archetype="contrast_split",
            paired_title="Why the Same Evaluation Flips Between Days",
            headline_primary="TUESDAY",
            headline_secondary=None,
            cited_beat_id="s01_b05",
            nb3_prompt="Diptych split comparing two matching evaluation cards on warm chalkboard.",
        )

    valid_4w_split = th.ThumbnailConceptSpec(
        concept_id="A",
        slug="four_word_split",
        layout_archetype="split_reality",
        hook_archetype="contrast_split",
        paired_title="Why Raw Accuracy Hides Base Rate Luck",
        headline_primary="90.5% RAW",
        headline_secondary="87% LUCK",
        cited_beat_id="s03_b06",
        nb3_prompt="Diptych split comparing raw score bars against base-rate chance overlap.",
    )
    assert (
        th.count_display_words(valid_4w_split.headline_primary, valid_4w_split.headline_secondary)
        == 4
    )

    # magnified_anomaly caps strictly at 2 words
    with pytest.raises(ValidationError, match="exceeds max 2 display words"):
        th.ThumbnailConceptSpec(
            concept_id="A",
            slug="three_word_anomaly",
            layout_archetype="magnified_anomaly",
            hook_archetype="mechanism_anomaly",
            paired_title="Why Automated Judges Agree for the Wrong Reason",
            headline_primary="THREE WORD TEXT",
            headline_secondary=None,
            cited_beat_id="s08_b04",
            nb3_prompt="Macro close-up of twin evaluation scorecards linked to one shared cable.",
        )

    # DOM QA zero-word check: passes for full_bleed_paradox, fails for big_number_poster
    blank_text_html = (
        "<!DOCTYPE html><html><body style='margin:0;width:1280px;height:720px;'>"
        "<div id='thumb-root' style='width:1280px;height:720px;background:#19231F;'></div>"
        "</body></html>"
    )
    dom_fbp: dict[str, Any] = {}
    dom_bnp: dict[str, Any] = {}

    def _inspect_both(page: Any) -> None:
        dom_fbp.update(
            th.inspect_thumbnail_dom_and_glyphs(page, layout_archetype="full_bleed_paradox")
        )
        dom_bnp.update(
            th.inspect_thumbnail_dom_and_glyphs(page, layout_archetype="big_number_poster")
        )

    shared_renderer.render_static_viewport(
        blank_text_html,
        width_px=1280,
        height_px=720,
        out_png=tmp_path / "zero_word_dom.png",
        inspect_fn=_inspect_both,
    )
    assert dom_fbp["passed"] is True
    assert dom_bnp["passed"] is False
    assert "missing_headline_text" in dom_bnp["issues"]


# ---------------------------------------------------------------------------
# 3. enforce_youtube_size_cap(): 10 MB Ceiling, --legacy-2mb & >= 1280x720 Floor
# ---------------------------------------------------------------------------


def test_enforce_youtube_size_cap_preserves_fhd_uhd_legacy_2mb_and_rejects_sub_720p(
    tmp_path: Path,
) -> None:
    """Preserve 1920x1080 & 3840x2160 PNGs < 10 MB, JPEG fallback on --legacy-2mb, reject < 720p."""
    rng = np.random.default_rng(11)

    # 1. 1920x1080 noisy PNG (~6.2 MB: between 2.5 MB and 9.5 MB) MUST stay PNG at 1920x1080!
    fhd_arr = rng.integers(0, 255, size=(1080, 1920, 3), dtype=np.uint8)
    fhd_png = tmp_path / "fhd_6mb.png"
    Image.fromarray(fhd_arr, mode="RGB").save(fhd_png, format="PNG")
    out_fhd, fmt_fhd, size_fhd, dims_fhd = th.enforce_youtube_size_cap(fhd_png)
    assert fmt_fhd == "PNG"
    assert out_fhd.suffix == ".png"
    assert dims_fhd == (1920, 1080)
    assert 2_500_000 <= size_fhd < th.THUMB_MAX_FILE_BYTES
    with Image.open(out_fhd) as im:
        assert im.size == (1920, 1080)

    # 2. 3840x2160 UHD PNG (> 2 MB and < 10 MB) MUST stay PNG at 3840x2160 without downscaling!
    uhd_arr = np.full((2160, 3840, 3), (25, 35, 31), dtype=np.uint8)
    uhd_arr[0:1080, 0:1920] = fhd_arr  # ~6.3 MB optimized PNG in a 4K frame
    uhd_png = tmp_path / "uhd_6mb.png"
    Image.fromarray(uhd_arr, mode="RGB").save(uhd_png, format="PNG")
    out_uhd, fmt_uhd, size_uhd, dims_uhd = th.enforce_youtube_size_cap(uhd_png)
    assert fmt_uhd == "PNG"
    assert out_uhd.suffix == ".png"
    assert dims_uhd == (3840, 2160)
    assert 2_500_000 <= size_uhd < th.THUMB_MAX_FILE_BYTES
    with Image.open(out_uhd) as im:
        assert im.size == (3840, 2160)

    # 3. --legacy-2mb ceiling falls back cleanly to quality-95 JPEG while preserving 1920x1080!
    legacy_png = tmp_path / "legacy_2mb_test.png"
    Image.fromarray(fhd_arr, mode="RGB").save(legacy_png, format="PNG")
    out_jpg, fmt_jpg, size_jpg, dims_jpg = th.enforce_youtube_size_cap(
        legacy_png, max_bytes=th.THUMB_LEGACY_2MB_BYTES
    )
    assert fmt_jpg == "JPEG"
    assert out_jpg.suffix == ".jpg"
    assert dims_jpg == (1920, 1080)
    assert size_jpg > 0
    assert not legacy_png.exists()

    # 4. < 1280x720 MUST raise ThumbnailValidationError (YouTube Test & Compare 480p downscale floor)
    tiny_png = tmp_path / "too_small_960x540.png"
    Image.new("RGB", (960, 540), (25, 35, 31)).save(tiny_png, format="PNG")
    with pytest.raises(th.ThumbnailValidationError, match="1280x720"):
        th.enforce_youtube_size_cap(tiny_png)


# ---------------------------------------------------------------------------
# 4. audit_thumbnail_feed_photometry(): Chalkboard & Light-Paper Rules
# ---------------------------------------------------------------------------


def test_photometry_warm_chalkboard_pass_and_adversarial_failures(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    """PASS on luminous warm_chalkboard; FAIL on dim board, Split-Mat sidebar, and 4-sided frame."""
    theme = schemas.load_theme_manifest("warm_chalkboard")
    tokens = ctl_tokens.compile_tokens_dict(theme.model_dump(mode="python"))
    concept = _concept_for_layout("big_number_poster")
    hero = tmp_path / "chalk_good_hero.png"
    th._generate_dry_run_hero_png(
        concept, hero, theme_manifest=theme, target_size=(1920, 1080), tokens=tokens
    )
    rendered = th.render_single_thumbnail(
        concept,
        hero_path=hero,
        hero_is_transparent_rgba=False,
        out_png=tmp_path / "chalk_good.png",
        renderer=shared_renderer,
        theme_manifest=theme,
        tokens=tokens,
    )
    good = rendered["photometry"]
    assert good["passed"] is True, good["issues"]
    assert good["mean_contrast_vs_0f0f0f"] >= th.CHALK_MIN_MEAN_CONTRAST_VS_0F
    assert good["bright_mass_fraction"] >= th.CHALK_MIN_BRIGHT_MASS_FRACTION
    assert good["perimeter_mean_Y"] <= th.CHALK_MAX_PERIMETER_MEAN_Y
    assert good["left38_mean_Y"] <= th.CHALK_MAX_LEFT38_MEAN_Y

    # Adversarial 1: Dim chalkboard (low dark-feed contrast & low bright chalk mass)
    dim_png = tmp_path / "chalk_dim.png"
    Image.new("RGB", (1920, 1080), (25, 35, 31)).save(dim_png, format="PNG")
    dim_res = th.audit_thumbnail_feed_photometry(dim_png, "warm_chalkboard", dpr=1.5)
    assert dim_res["passed"] is False
    dim_joined = " | ".join(dim_res["issues"])
    assert "chalk_dark_feed_pop_low" in dim_joined
    assert "chalk_bright_mass_low" in dim_joined

    # Adversarial 2: Split-Mat bright cream sidebar on left 38%
    split_mat = Image.new("RGB", (1920, 1080), (25, 35, 31))
    draw = ImageDraw.Draw(split_mat)
    draw.rectangle([20, 20, 740, 1060], fill=(242, 237, 226))  # bright cream sidebar
    draw.rectangle([820, 120, 1840, 960], fill=(242, 207, 109))
    split_png = tmp_path / "chalk_split_mat.png"
    split_mat.save(split_png, format="PNG")
    split_res = th.audit_thumbnail_feed_photometry(split_png, "warm_chalkboard", dpr=1.5)
    assert split_res["passed"] is False
    assert any("banned_warm_chalkboard_split_mat_sidebar" in i for i in split_res["issues"])

    # Adversarial 3: 4-sided yellow/ochre outer picture frame on warm_chalkboard
    framed = Image.new("RGB", (1920, 1080), (25, 35, 31))
    fdraw = ImageDraw.Draw(framed)
    fdraw.rectangle([0, 0, 1919, 1079], outline=(242, 207, 109), width=24)
    fdraw.rectangle([760, 120, 1820, 940], fill=(242, 237, 226))
    framed_png = tmp_path / "chalk_framed.png"
    framed.save(framed_png, format="PNG")
    framed_res = th.audit_thumbnail_feed_photometry(framed_png, "warm_chalkboard", dpr=1.5)
    assert framed_res["passed"] is False
    assert any("banned_warm_chalkboard_outer_frame" in i for i in framed_res["issues"])


def test_photometry_light_paper_keyline_pass_and_unbordered_paper_failure(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    """PASS on keylined vellum & broadsheet (>= 8.0:1 vs #0F & #FF); FAIL on unbordered light paper."""
    for theme_id in ("engineering_vellum", "editorial_broadsheet"):
        theme = schemas.load_theme_manifest(theme_id)
        tokens = ctl_tokens.compile_tokens_dict(theme.model_dump(mode="python"))
        concept = _concept_for_layout("split_reality")
        hero = tmp_path / f"{theme_id}_hero.png"
        th._generate_dry_run_hero_png(
            concept, hero, theme_manifest=theme, target_size=(1920, 1080), tokens=tokens
        )
        rendered = th.render_single_thumbnail(
            concept,
            hero_path=hero,
            hero_is_transparent_rgba=False,
            out_png=tmp_path / f"{theme_id}_good.png",
            renderer=shared_renderer,
            theme_manifest=theme,
            tokens=tokens,
        )
        photo = rendered["photometry"]
        assert photo["passed"] is True, f"{theme_id} issues: {photo['issues']}"
        assert photo["mean_contrast_vs_0f0f0f"] >= th.LIGHT_MIN_MEAN_CONTRAST_VS_0F
        assert photo["edge_contrast_vs_ffffff"] >= th.LIGHT_MIN_EDGE_CONTRAST_VS_FF

        # Adversarial: unbordered cream paper dissolving into YouTube Light Mode #FFFFFF
        unbordered = tmp_path / f"{theme_id}_unbordered.png"
        bg_rgb = ctl_tokens.hex_to_rgb(theme.surfaces.canvas_bg)
        Image.new("RGB", (1920, 1080), bg_rgb).save(unbordered, format="PNG")
        bad_edge = th.audit_thumbnail_feed_photometry(unbordered, theme_id, dpr=1.5)
        assert bad_edge["passed"] is False
        assert any("light_paper_keyline_missing_or_weak" in i for i in bad_edge["issues"])

    # Adversarial: dark-flooded frame claiming engineering_vellum fails light_paper_dark_feed_pop_low
    dark_vellum = tmp_path / "vellum_dark_flood.png"
    Image.new("RGB", (1920, 1080), (26, 34, 45)).save(dark_vellum, format="PNG")
    dark_res = th.audit_thumbnail_feed_photometry(dark_vellum, "engineering_vellum", dpr=1.5)
    assert dark_res["passed"] is False
    assert any("light_paper_dark_feed_pop_low" in i for i in dark_res["issues"])


# ---------------------------------------------------------------------------
# 5. lint_thumbnail_jargon(): Zero-Jargon Thumbnail Law
# ---------------------------------------------------------------------------


def test_lint_thumbnail_jargon_blocks_greek_formulas_insider_kickers_and_accepts_clean_copy() -> (
    None
):
    # Greek symbols
    for text in ("κ = 0.48", "σ > 2", "μ vs λ"):
        hits = th.lint_thumbnail_jargon(text)
        assert any("banned_greek_symbol" in h for h in hits), (
            f"Expected Greek ban on {text!r}: {hits}"
        )

    # Formula pills
    for text in ("k = 0.48", "P_e = 0.87", "R^2 = 0.9"):
        hits = th.lint_thumbnail_jargon(text)
        assert any("banned_formula_pill" in h for h in hits), (
            f"Expected formula ban on {text!r}: {hits}"
        )

    # Insider jargon
    for text in ("2-1 SPLIT", "BLIND REVIEW", "MODEL ECHO", "CH. 4", "COHEN'S KAPPA", "RUBRIC"):
        hits = th.lint_thumbnail_jargon(text)
        assert any("banned_insider_jargon" in h for h in hits), (
            f"Expected jargon ban on {text!r}: {hits}"
        )

    # Kicker pills
    for text in ("2 PASS · 1 FAIL", "EP 4 | AI"):
        hits = th.lint_thumbnail_jargon(text)
        assert any("banned_kicker_pill" in h for h in hits), (
            f"Expected kicker ban on {text!r}: {hits}"
        )

    # Dense fragment
    dense_hits = th.lint_thumbnail_jargon("WHY RAW AGREEMENT ALWAYS MISLEADS TEAMS")
    assert any("banned_dense_fragment" in h for h in dense_hits)

    # Clean zero-jargon winners MUST pass with empty list
    for p, s in (
        ("85%", "= COIN FLIP"),
        ("SAME AI.", None),
        ("TUESDAY", "FRIDAY"),
        ("90.5%", "87% LUCK"),
    ):
        assert th.lint_thumbnail_jargon(p, s) == [], f"Unexpected jargon hit on {(p, s)!r}"

    # Pydantic model validator enforces Zero-Jargon Law
    with pytest.raises(ValidationError, match="Zero-Jargon Thumbnail Law"):
        th.ThumbnailConceptSpec(
            concept_id="A",
            slug="bad_jargon",
            layout_archetype="big_number_poster",
            hook_archetype="paradox_metric",
            paired_title="Why Raw Agreement Misleads AI Eval Engineers",
            headline_primary="BLIND REVIEW",
            headline_secondary=None,
            cited_beat_id="s01_b05",
            nb3_prompt="Hand-drawn chalk balance diagram filling right half of warm chalkboard.",
        )


# ---------------------------------------------------------------------------
# 6. validate_orthogonal_trio(): Distinct Layouts, <=1 Zero-Word, Slot A Anchor
# ---------------------------------------------------------------------------


def test_validate_orthogonal_trio_enforces_distinct_layouts_zero_word_limit_and_slot_a_anchor() -> (
    None
):
    # Valid 3-slot orthogonal trio (Slot A anchored, Slot B 0-word, Slot C magnified)
    valid_trio = th.ThumbnailPlan(
        theme_id="warm_chalkboard",
        candidates=[
            _concept_for_layout("big_number_poster", concept_id="A"),
            _concept_for_layout("full_bleed_paradox", concept_id="B"),
            _concept_for_layout("magnified_anomaly", concept_id="C"),
        ],
    )
    th.validate_orthogonal_trio(valid_trio)

    # Reject duplicate layouts
    with pytest.raises(ValidationError, match="Non-orthogonal layout collision"):
        th.ThumbnailPlan(
            theme_id="warm_chalkboard",
            candidates=[
                _concept_for_layout("big_number_poster", concept_id="A"),
                _concept_for_layout("big_number_poster", concept_id="B").model_copy(
                    update={"slug": "second_big_num"}
                ),
            ],
        )

    # Reject zero-word Slot A in a 3-slot trio
    with pytest.raises(ValidationError, match="Slot 'A' must carry a concrete 1-3 word anchor"):
        th.ThumbnailPlan(
            theme_id="warm_chalkboard",
            candidates=[
                _concept_for_layout("full_bleed_paradox", concept_id="A"),
                _concept_for_layout("big_number_poster", concept_id="B"),
                _concept_for_layout("magnified_anomaly", concept_id="C"),
            ],
        )

    # Reject 2+ zero-word covers explicitly in validate_orthogonal_trio()
    synthetic_two_zero = SimpleNamespace(
        candidates=[
            SimpleNamespace(
                concept_id="A",
                slug="zero_a",
                layout_archetype="full_bleed_paradox",
                headline_primary=None,
            ),
            SimpleNamespace(
                concept_id="B",
                slug="zero_b",
                layout_archetype="magnified_anomaly",
                headline_primary=None,
            ),
        ]
    )
    with pytest.raises(th.ThumbnailValidationError, match="At most 1 zero-word thumbnail"):
        th.validate_orthogonal_trio(synthetic_two_zero)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 7. Refined <= 1 Anchor-Token Overlap & Prestige Title Guard
# ---------------------------------------------------------------------------


def test_refined_title_thumb_overlap_allows_one_bridge_and_blocks_echoes() -> None:
    # 0-word cover -> always non-redundant
    r0, red0, m0 = th.compute_title_thumb_overlap(
        "Why Senior Engineers Can't Agree If AI Works", None, None
    )
    assert (r0, red0, m0) == (0.0, False, [])

    # 1 numeric anchor bridge token on 3-token cover PASSES (fixes naive 0.25 false fail!)
    r1, red1, m1 = th.compute_title_thumb_overlap(
        "When 85% AI Agreement Is Worse Than Guessing", "85%", "= COIN FLIP"
    )
    assert red1 is False
    assert m1 == ["85%"]
    assert 0.30 <= r1 <= 0.35

    # 0 shared tokens PASSES
    r2, red2, m2 = th.compute_title_thumb_overlap(
        "The Hidden Trap Faking 95% Judge Agreement", "SAME AI.", None
    )
    assert (r2, red2, m2) == (0.0, False, [])

    # >= 2 matched content tokens HARD FAILS
    r3, red3, m3 = th.compute_title_thumb_overlap(
        "When 85% Agreement Is a Coin Flip", "85%", "= COIN FLIP"
    )
    assert red3 is True
    assert r3 == 1.0
    assert {"85%", "coin", "flip"}.issubset(set(m3))

    # 1-word echo ("BROKEN") HARD FAILS
    r4, red4, m4 = th.compute_title_thumb_overlap("Why Your AI Eval Is Broken", "BROKEN", None)
    assert red4 is True
    assert r4 == 1.0
    assert m4 == ["broken"]


def test_lint_paired_title_prestige_guard_blocks_clickbait_and_corporate_snoozers() -> None:
    # Clickbait trust-collapse phrase ("Lying to You")
    cb_adv = th.lint_paired_title("Why Your AI Judge Is Lying to You")
    assert any("clickbait_hype_phrase" in a for a in cb_adv)

    # All-caps shouting + hype exclamation
    shout_adv = th.lint_paired_title("SHOCKING TRUTH DESTROYS Your Eval Pipeline!!!")
    assert any("clickbait_hype_phrase" in a for a in shout_adv)
    assert any("clickbait_all_caps_shouting" in a for a in shout_adv)

    # Corporate snoozer opener
    sn_adv = th.lint_paired_title("How Teams Agree on AI Quality Standards")
    assert any("corporate_snoozer_opener" in a for a in sn_adv)

    # Length bounds (< 28 chars & > 60 chars)
    assert any("title_too_terse" in a for a in th.lint_paired_title("Short AI Eval Title"))
    assert any(
        "title_mobile_truncation_risk" in a
        for a in th.lint_paired_title(
            "When High Inter-Annotator Raw Agreement Masks Massive Statistical Base-Rate Skew"
        )
    )

    # Clean high-prestige educational titles PASS with zero advisories
    assert th.lint_paired_title("The Hidden Trap Faking 95% Judge Agreement") == []
    assert th.lint_paired_title("When 85% AI Agreement Is Worse Than Guessing") == []


# ---------------------------------------------------------------------------
# 8. Dual VLM Gate (Curiosity >= 0.70 & Prestige >= 0.65 + Math) & Copy Retry
# ---------------------------------------------------------------------------


def test_dual_vlm_gate_unit_matrix_curiosity_prestige_math_and_stage1_floors() -> None:
    # 1. High curiosity (0.78) + low prestige (0.24) clicktrap MUST FAIL
    ok_trap, reasons_trap = th.evaluate_helium_candidate_verdict(
        th.HeliumCandidatePackagingAudit(
            concept_id="A",
            factual_math_check="PASS",
            visual_cohesion_score=4.2,
            cold_viewer_curiosity_score=0.78,
            educational_trust_prestige_score=0.24,
        )
    )
    assert ok_trap is False
    assert any("educational_trust_prestige_low" in r for r in reasons_trap)

    # 2. Low curiosity (0.55) + high prestige (0.80) dry textbook slide MUST FAIL
    ok_dry, reasons_dry = th.evaluate_helium_candidate_verdict(
        th.HeliumCandidatePackagingAudit(
            concept_id="A",
            factual_math_check="PASS",
            visual_cohesion_score=4.4,
            cold_viewer_curiosity_score=0.55,
            educational_trust_prestige_score=0.80,
        )
    )
    assert ok_dry is False
    assert any("cold_viewer_curiosity_low" in r for r in reasons_dry)

    # 3. High curiosity + high prestige + factual_math_check == "FAIL" MUST FAIL
    ok_math, reasons_math = th.evaluate_helium_candidate_verdict(
        th.HeliumCandidatePackagingAudit(
            concept_id="A",
            factual_math_check="FAIL",
            factual_math_rationale="Sign inverted vs ground truth.",
            visual_cohesion_score=4.8,
            cold_viewer_curiosity_score=0.90,
            educational_trust_prestige_score=0.85,
        )
    )
    assert ok_math is False
    assert any("factual_math_check=FAIL" in r for r in reasons_math)

    # 4. Passing dual pair MUST PASS
    ok_pass, reasons_pass = th.evaluate_helium_candidate_verdict(
        th.HeliumCandidatePackagingAudit(
            concept_id="A",
            factual_math_check="PASS",
            visual_cohesion_score=3.5,
            cold_viewer_curiosity_score=0.87,
            educational_trust_prestige_score=0.74,
        )
    )
    assert ok_pass is True
    assert reasons_pass == []

    # 5. Stage 1 decision triage low curiosity/prestige fails borderline Helium score
    ok_s1, reasons_s1 = th.evaluate_helium_candidate_verdict(
        th.HeliumCandidatePackagingAudit(
            concept_id="A",
            factual_math_check="PASS",
            visual_cohesion_score=4.1,
            cold_viewer_curiosity_score=0.71,
            educational_trust_prestige_score=0.66,
        ),
        decision_scores={
            "cold_viewer_curiosity_pull": {"noul": 0.52},
            "educational_trust_prestige": {"noul": 0.48},
        },
    )
    assert ok_s1 is False
    assert any("decision_curiosity_pull_low" in r for r in reasons_s1)
    assert any("decision_trust_prestige_low" in r for r in reasons_s1)

    # 6. video_uri_checked enforces 0-8s inline preview continuity & zero black fade/bumper
    ok_vid, reasons_vid = th.evaluate_helium_candidate_verdict(
        th.HeliumCandidatePackagingAudit(
            concept_id="A",
            factual_math_check="PASS",
            visual_cohesion_score=4.2,
            cold_viewer_curiosity_score=0.84,
            educational_trust_prestige_score=0.79,
            inline_preview_0_8s_aligned=False,
            no_black_fade_or_logo_bumper=False,
        ),
        video_uri_checked=True,
    )
    assert ok_vid is False
    assert any("inline_preview_0_8s_aligned" in r for r in reasons_vid)
    assert any("no_black_fade_or_logo_bumper" in r for r in reasons_vid)


def test_dual_vlm_gate_e2e_blocks_clicktrap_and_dry_slide_and_repairs_low_prestige_title(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bounded max-1 free Playwright copy retry repairs low-prestige title; unrepairable fails."""
    _, ws = _create_v6_workspace(tmp_path, theme_id="warm_chalkboard")
    theme = schemas.load_theme_manifest("warm_chalkboard")
    tokens = ctl_tokens.compile_tokens_dict(theme.model_dump(mode="python"))

    # Pre-seed luminous RGBA plate so dry_run=False executes full Dual VLM QA at $0 NB3 spend
    rgba_plate = ws / "luminous_chalk_rgba.png"
    arr = np.zeros((512, 512, 4), dtype=np.uint8)
    arr[24:488, 24:488, :3] = (242, 237, 226)
    arr[24:488, 24:488, 3] = 255
    arr[128:384, 128:384, :3] = (242, 207, 109)
    Image.fromarray(arr, mode="RGBA").save(rgba_plate, format="PNG")

    clickbait_concept = _concept_for_layout("magnified_anomaly", concept_id="A").model_copy(
        update={
            "paired_title": "Why Your AI Judge Is Lying to You",
            "reuse_transparent_plate": str(rgba_plate),
        }
    )
    plan = th.ThumbnailPlan(theme_id="warm_chalkboard", candidates=[clickbait_concept])

    def _mock_decision(
        client: Any, shared_input: Any, questions: Any, **kwargs: Any
    ) -> tuple[dict[str, dict[str, Any]], gemini_qa.CallTelemetry]:
        answers = {k: {"noul": 0.90, "confidence": 0.90} for k in questions}
        return answers, gemini_qa.CallTelemetry(
            model_id="gemini-decision-2",
            endpoint="decisions",
            input_tokens=600,
            cached_input_tokens=0,
            output_tokens=0,
            thought_tokens=0,
            media_output_tokens=0,
            cost_usd=0.00006,
            cost_source="usage_metadata",
        )

    helium_calls: list[int] = []

    def _mock_helium_repair_prestige(
        client: Any, contents: Any, response_schema: Any, **kwargs: Any
    ) -> tuple[Any, gemini_qa.CallTelemetry]:
        helium_calls.append(1)
        if len(helium_calls) == 1:
            audit = th.HeliumPackagingBatchAudit(
                candidates=[
                    th.HeliumCandidatePackagingAudit(
                        concept_id="A",
                        factual_math_check="PASS",
                        visual_cohesion_score=4.4,
                        cold_viewer_curiosity_score=0.78,
                        educational_trust_prestige_score=0.24,  # F6 clickbait trust collapse!
                        failure_category="typography_or_copy_only",
                        suggested_paired_title="The Hidden Trap Faking 95% Judge Agreement",
                        critique="Replace clickbait 'Lying to You' with authoritative curiosity framing.",
                    )
                ],
                recommended_upload_order=["A"],
            )
        else:
            audit = th.HeliumPackagingBatchAudit(
                candidates=[
                    th.HeliumCandidatePackagingAudit(
                        concept_id="A",
                        factual_math_check="PASS",
                        visual_cohesion_score=4.4,
                        cold_viewer_curiosity_score=0.85,
                        educational_trust_prestige_score=0.81,
                    )
                ],
                recommended_upload_order=["A"],
            )
        return audit, gemini_qa.CallTelemetry(
            model_id="gemini-helium",
            endpoint="generate_content",
            input_tokens=2000,
            cached_input_tokens=0,
            output_tokens=160,
            thought_tokens=200,
            media_output_tokens=0,
            cost_usd=0.006,
            cost_source="usage_metadata",
        )

    monkeypatch.setattr(gemini_qa, "run_decision_triage", _mock_decision)
    monkeypatch.setattr(gemini_qa, "run_helium_structured_audit", _mock_helium_repair_prestige)

    repaired_rep = th.generate_thumbnails(
        ws,
        plan=plan,
        skip_vlm_qa=False,
        dry_run=False,
        client=SimpleNamespace(),
        renderer=shared_renderer,
    )
    assert repaired_rep.passed is True, repaired_rep.candidates[0].failure_reasons
    assert len(helium_calls) == 2
    assert repaired_rep.candidates[0].retry_count == 1
    assert repaired_rep.candidates[0].paired_title == "The Hidden Trap Faking 95% Judge Agreement"
    assert repaired_rep.candidates[0].educational_trust_prestige_score == 0.81

    # Unrepairable high-curiosity / low-prestige clicktrap MUST FAIL without infinite looping
    def _mock_helium_unrepairable_trap(
        client: Any, contents: Any, response_schema: Any, **kwargs: Any
    ) -> tuple[Any, gemini_qa.CallTelemetry]:
        return (
            th.HeliumPackagingBatchAudit(
                candidates=[
                    th.HeliumCandidatePackagingAudit(
                        concept_id="A",
                        factual_math_check="PASS",
                        visual_cohesion_score=4.1,
                        cold_viewer_curiosity_score=0.78,
                        educational_trust_prestige_score=0.24,
                        failure_category="visual_or_art",
                    )
                ],
                recommended_upload_order=["A"],
            ),
            gemini_qa.CallTelemetry(
                model_id="gemini-helium",
                endpoint="generate_content",
                input_tokens=2000,
                cached_input_tokens=0,
                output_tokens=150,
                thought_tokens=200,
                media_output_tokens=0,
                cost_usd=0.006,
                cost_source="usage_metadata",
            ),
        )

    monkeypatch.setattr(gemini_qa, "run_helium_structured_audit", _mock_helium_unrepairable_trap)
    trap_rep = th.generate_thumbnails(
        ws,
        plan=plan,
        skip_vlm_qa=False,
        dry_run=False,
        client=SimpleNamespace(),
        renderer=shared_renderer,
    )
    assert trap_rep.passed is False
    assert trap_rep.candidates[0].retry_count == 0
    assert any(
        "educational_trust_prestige_low" in r for r in trap_rep.candidates[0].failure_reasons
    )

    # Low-curiosity (0.55) / high-prestige (0.80) dry textbook slide MUST ALSO FAIL end-to-end
    def _mock_helium_dry_slide(
        client: Any, contents: Any, response_schema: Any, **kwargs: Any
    ) -> tuple[Any, gemini_qa.CallTelemetry]:
        return (
            th.HeliumPackagingBatchAudit(
                candidates=[
                    th.HeliumCandidatePackagingAudit(
                        concept_id="A",
                        factual_math_check="PASS",
                        visual_cohesion_score=4.2,
                        cold_viewer_curiosity_score=0.55,
                        educational_trust_prestige_score=0.80,
                        failure_category="visual_or_art",
                    )
                ],
                recommended_upload_order=["A"],
            ),
            gemini_qa.CallTelemetry(
                model_id="gemini-helium",
                endpoint="generate_content",
                input_tokens=2000,
                cached_input_tokens=0,
                output_tokens=150,
                thought_tokens=200,
                media_output_tokens=0,
                cost_usd=0.006,
                cost_source="usage_metadata",
            ),
        )

    monkeypatch.setattr(gemini_qa, "run_helium_structured_audit", _mock_helium_dry_slide)
    dry_rep = th.generate_thumbnails(
        ws,
        plan=plan,
        skip_vlm_qa=False,
        dry_run=False,
        client=SimpleNamespace(),
        renderer=shared_renderer,
    )
    assert dry_rep.passed is False
    assert any("cold_viewer_curiosity_low" in r for r in dry_rep.candidates[0].failure_reasons)
    assert tokens["theme_id"] == "warm_chalkboard"


# ---------------------------------------------------------------------------
# 9. $0 Localization (Hero Reuse + 0-Word Pass-Through) & Dual-Mode Feed Sheet
# ---------------------------------------------------------------------------


def test_zero_dollar_localization_reuses_hero_and_passthroughs_zero_word_cover(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    """Verify $0 es-419 & ja-JP hero SHA-256 reuse, 0-word copy-through, and non-destructive locale add."""
    _, ws = _create_v6_workspace(tmp_path, theme_id="warm_chalkboard")
    plan = th.ThumbnailPlan(
        theme_id="warm_chalkboard",
        candidates=[
            _concept_for_layout("big_number_poster", concept_id="A"),
            _concept_for_layout("full_bleed_paradox", concept_id="B"),
            _concept_for_layout("magnified_anomaly", concept_id="C"),
        ],
    )
    report = th.generate_thumbnails(
        ws,
        plan=plan,
        locales=["es-419", "ja-JP"],
        skip_vlm_qa=True,
        dry_run=True,
        renderer=shared_renderer,
    )
    assert report.passed is True, [c.failure_reasons for c in report.candidates]

    by_id = {c.concept_id: c for c in report.candidates}
    for cid in ("A", "B", "C"):
        cand = by_id[cid]
        for lang in ("es-419", "ja-JP"):
            loc = cand.localized_outputs[lang]
            assert loc["hero_image_sha256"] == cand.hero_image_sha256
            assert loc["dom_qa_passed"] is True
            assert loc["missing_glyph_ratio"] == 0.0
            if cid == "B":
                assert loc.get("zero_word_passthrough") is True
                assert loc["output_sha256"] == cand.output_sha256
                assert loc["checked_chars"] == 0
            else:
                assert loc["checked_chars"] > 0

    # Non-destructive locale addition (fr-FR) preserves existing es-419 & ja-JP + 0-word passthrough
    assert (
        th.ensure_localized_thumbnails_non_destructive(ws, "fr-FR", renderer=shared_renderer)
        is True
    )
    reloaded = th.ThumbnailPackagingReport.model_validate_json(
        (ws / "05_output" / "thumbnails" / "packaging_qa_report.json").read_text(encoding="utf-8")
    )
    reloaded_by_id = {c.concept_id: c for c in reloaded.candidates}
    for cid in ("A", "B", "C"):
        assert {"es-419", "ja-JP", "fr-FR"}.issubset(reloaded_by_id[cid].localized_outputs.keys())
    assert reloaded_by_id["B"].localized_outputs["fr-FR"].get("zero_word_passthrough") is True


def test_dual_mode_youtube_feed_sheet_renders_dark_0f_and_light_ff_bands_across_themes(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    """Verify Dual-Mode youtube_feed_sheet.html renders exact #0F0F0F dark & #FFFFFF light bands."""
    for theme_id in ("warm_chalkboard", "engineering_vellum"):
        _, ws = _create_v6_workspace(tmp_path / f"sheet_{theme_id}", theme_id=theme_id)
        theme = schemas.load_theme_manifest(theme_id)
        tokens = ctl_tokens.compile_tokens_dict(theme.model_dump(mode="python"))
        thumbs_dir = ws / "05_output" / "thumbnails"
        thumbs_dir.mkdir(parents=True, exist_ok=True)

        candidates_meta: list[dict[str, Any]] = []
        for cid, layout in (("A", "big_number_poster"), ("B", "full_bleed_paradox")):
            concept = _concept_for_layout(layout, concept_id=cid)
            hero = thumbs_dir / f"hero_{cid}.png"
            th._generate_dry_run_hero_png(
                concept, hero, theme_manifest=theme, target_size=(1920, 1080), tokens=tokens
            )
            rendered = th.render_single_thumbnail(
                concept,
                hero_path=hero,
                hero_is_transparent_rgba=False,
                out_png=thumbs_dir / f"thumb_{cid}_{concept.slug}.png",
                renderer=shared_renderer,
                theme_manifest=theme,
                tokens=tokens,
            )
            candidates_meta.append(
                {
                    "concept_id": cid,
                    "paired_title": concept.paired_title,
                    "layout_archetype": concept.layout_archetype,
                    "hook_archetype": concept.hook_archetype,
                    "cited_beat_id": concept.cited_beat_id,
                    "headline_primary": concept.headline_primary,
                    "headline_secondary": concept.headline_secondary,
                    "output_path": rendered["output_path"],
                    "photometry": rendered["photometry"],
                }
            )

        out_sheet = thumbs_dir / "youtube_feed_mockup.png"
        sheet_res = th.render_youtube_feed_mockup(
            candidates_meta,
            out_png=out_sheet,
            thumbs_dir=thumbs_dir,
            lesson_title="Why Raw Agreement Lies in AI Evals",
            duration_label="15:00",
            renderer=shared_renderer,
            theme_manifest=theme,
            tokens=tokens,
            style_contact_sheet_path=ws.parent / "visual_bible" / "style_contact_sheet.png",
        )
        assert out_sheet.is_file()
        assert (sheet_res["width_px"], sheet_res["height_px"]) == (1640, 1240)
        fm = sheet_res["frame_metrics"]
        assert fm["desktop"]["A"] == {"w": 380, "h": 214}
        assert fm["mobile"]["A"] == {"w": 168, "h": 94}
        assert fm["light_desktop"]["A"] == {"w": 320, "h": 180}
        assert fm["light_mobile"]["A"] == {"w": 168, "h": 94}

        # Verify actual rendered pixels include pure #0F0F0F dark band and pure #FFFFFF light band!
        with Image.open(out_sheet) as im:
            arr = np.asarray(im.convert("RGB"), dtype=np.uint8)
        top_dark_px = arr[10, 10]
        assert tuple(int(v) for v in top_dark_px) == (15, 15, 15)
        # Scan left margin for Band 3 (#FFFFFF light band background)
        left_margin = arr[:, 10, :]
        has_white_band = bool(np.any(np.all(left_margin == 255, axis=1)))
        assert has_white_band is True


# ---------------------------------------------------------------------------
# 10. t=0:00-0:08 Muted Inline Feed-Preview Continuity (thumbnails + critic_audit)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("theme_id", ("warm_chalkboard", "engineering_vellum"))
def test_inline_preview_0_8s_passes_animated_hook_dark_chalk_and_light_paper(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
    theme_id: schemas.ThemeId,
) -> None:
    """Immediate animated opening hook MP4 passes check_inline_preview_0_8s_frames on dark & light."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")

    mp4 = _build_animated_hook_mp4(tmp_path / f"hook_ok_{theme_id}.mp4", theme_id=theme_id)
    theme = schemas.load_theme_manifest(theme_id)
    tokens = ctl_tokens.compile_tokens_dict(theme.model_dump(mode="python"))
    concept = _concept_for_layout("big_number_poster")
    hero = tmp_path / f"hero_cont_{theme_id}.png"
    th._generate_dry_run_hero_png(
        concept, hero, theme_manifest=theme, target_size=(1920, 1080), tokens=tokens
    )
    thumb_res = th.render_single_thumbnail(
        concept,
        hero_path=hero,
        hero_is_transparent_rgba=False,
        out_png=tmp_path / f"thumb_cont_{theme_id}.png",
        renderer=shared_renderer,
        theme_manifest=theme,
        tokens=tokens,
    )

    probe = critic_audit.check_inline_preview_0_8s_frames(
        mp4,
        theme_id=theme_id,
        thumbnail_path=thumb_res["output_path"],
    )
    assert probe["checked"] is True
    assert probe["passed"] is True, probe["issues"]
    assert probe["inline_preview_0_8s_clean"] is True
    assert probe["has_black_cut"] is False
    assert probe["is_frozen_bumper"] is False
    assert probe["is_blank_canvas"] is False
    assert probe["max_motion_mae"] >= critic_audit.INLINE_PREVIEW_MIN_MOTION_MAE
    assert (
        probe["min_hook_foreground_fraction"] >= critic_audit.INLINE_PREVIEW_MIN_FOREGROUND_FRACTION
    )
    assert probe["thumbnail_continuity"]["checked"] is True
    assert probe["thumbnail_continuity"]["polarity_aligned"] is True

    # Wrapper in thumbnails.py forwards cleanly with paired_title
    th_probe = th.audit_inline_feed_preview_continuity(
        mp4,
        theme_id=theme_id,
        thumbnail_path=thumb_res["output_path"],
        paired_title=concept.paired_title,
    )
    assert th_probe["passed"] is True
    assert th_probe["paired_title"] == concept.paired_title


def test_inline_preview_0_8s_fails_pure_black_cut_blank_canvas_and_frozen_bumper(
    tmp_path: Path,
) -> None:
    """Reject pure-black void, blank canvas (even with subtle grain), frozen bumper, and dark flash on paper."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")

    w, h, n_frames = 320, 180, 42

    # 1. Pure-black cut at 0..2s
    black_frames = [np.zeros((h, w, 3), dtype=np.uint8) for _ in range(n_frames)]
    black_mp4 = _encode_rgb_frames_to_mp4(tmp_path / "pure_black.mp4", black_frames)
    res_black = critic_audit.check_inline_preview_0_8s_frames(black_mp4, theme_id="warm_chalkboard")
    assert res_black["checked"] is True
    assert res_black["passed"] is False
    assert res_black["inline_preview_0_8s_clean"] is False
    assert res_black["has_black_cut"] is True

    # 2. Blank warm_chalkboard canvas with subtle +/-3 LSB procedural chalk grain (must STILL fail blank check!)
    rng = np.random.default_rng(19)
    base_chalk = np.array([25, 35, 31], dtype=np.int16)
    blank_frames = [
        np.clip(base_chalk + rng.integers(-3, 4, size=(h, w, 3)), 0, 255).astype(np.uint8)
        for _ in range(n_frames)
    ]
    blank_mp4 = _encode_rgb_frames_to_mp4(tmp_path / "blank_chalk.mp4", blank_frames)
    res_blank = critic_audit.check_inline_preview_0_8s_frames(blank_mp4, theme_id="warm_chalkboard")
    assert res_blank["passed"] is False
    assert res_blank["is_blank_canvas"] is True

    # 3. Frozen static bumper: generous bright chalk mass (NOT blank!), zero motion across 0..8s
    static_frame = np.full((h, w, 3), (25, 35, 31), dtype=np.uint8)
    static_frame[30:150, 50:270] = (242, 237, 226)
    frozen_mp4 = _encode_rgb_frames_to_mp4(
        tmp_path / "frozen_bumper.mp4", [static_frame.copy() for _ in range(n_frames)]
    )
    res_frozen = critic_audit.check_inline_preview_0_8s_frames(
        frozen_mp4, theme_id="warm_chalkboard"
    )
    assert res_frozen["passed"] is False
    assert res_frozen["has_black_cut"] is False
    assert res_frozen["is_blank_canvas"] is False
    assert res_frozen["is_frozen_bumper"] is True

    # 4. Dark opening frame on light-paper engineering_vellum triggers has_black_cut!
    dark_on_paper = critic_audit.check_inline_preview_0_8s_frames(
        frozen_mp4, theme_id="engineering_vellum"
    )
    assert dark_on_paper["passed"] is False
    assert dark_on_paper["has_black_cut"] is True


def test_critic_audit_tier0_and_thumbnails_wire_inline_preview_0_8s_clean(
    tmp_path: Path,
    shared_renderer: ra.PlaywrightCardRenderer,
) -> None:
    """Verify critic_audit Tier-0 13-question registry + findings AND thumbnails --video-path wiring."""
    assert "inline_preview_0_8s_clean" in critic_audit.TIER0_BINARY_POSITIVE_QUESTIONS
    q_map = critic_audit.build_tier0_decision_questions(
        theme_manifest=schemas.load_theme_manifest("warm_chalkboard")
    )
    assert len(q_map) == 13
    assert "inline_preview_0_8s_clean" in q_map
    assert "Warm Chalkboard" in q_map["inline_preview_0_8s_clean"]["instructions"]

    # Tier-0 finding emitted when inline_preview_0_8s_clean < 0.5
    tier0_findings = critic_audit._evaluate_tier0_findings(
        {"inline_preview_0_8s_clean": 0.22},
        stage="draft_tier0",
    )
    assert any(
        f.category == "pacing_advisory" and f.start_s == 0.0 and f.end_s == 8.0
        for f in tier0_findings
    )

    # Probe-to-findings converter emits HIGH auto_fix_objective for black cut & MED for frozen/blank
    probe_findings = critic_audit._inline_preview_probe_to_findings(
        {
            "checked": True,
            "passed": False,
            "theme_id": "warm_chalkboard",
            "has_black_cut": True,
            "is_frozen_bumper": True,
            "is_blank_canvas": False,
            "issues": ["pure_black_void_at_0s", "frozen_intro_or_muted_dead_air"],
        },
        stage="draft_tier0",
    )
    assert any(
        f.severity == "HIGH" and f.actionability == "auto_fix_objective" for f in probe_findings
    )
    assert any(f.severity == "MED" and f.category == "visual_sync" for f in probe_findings)

    # End-to-end thumbnails.generate_thumbnails(..., video_path=...) wiring
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")

    _, ws = _create_v6_workspace(tmp_path, theme_id="warm_chalkboard")
    good_mp4 = _build_animated_hook_mp4(tmp_path / "good_hook.mp4", theme_id="warm_chalkboard")
    black_mp4 = _encode_rgb_frames_to_mp4(
        tmp_path / "bad_hook.mp4", [np.zeros((180, 320, 3), dtype=np.uint8) for _ in range(42)]
    )
    plan = th.ThumbnailPlan(
        theme_id="warm_chalkboard",
        candidates=[_concept_for_layout("big_number_poster", concept_id="A")],
    )

    rep_good = th.generate_thumbnails(
        ws,
        plan=plan,
        video_path=good_mp4,
        skip_vlm_qa=True,
        dry_run=True,
        renderer=shared_renderer,
    )
    assert rep_good.inline_preview_dsp["checked"] is True
    assert rep_good.inline_preview_dsp["passed"] is True
    assert rep_good.candidates[0].inline_preview_0_8s_aligned is True

    rep_bad = th.generate_thumbnails(
        ws,
        plan=plan,
        video_path=black_mp4,
        skip_vlm_qa=True,
        dry_run=True,
        renderer=shared_renderer,
    )
    assert rep_bad.inline_preview_dsp["checked"] is True
    assert rep_bad.inline_preview_dsp["passed"] is False
    assert rep_bad.candidates[0].inline_preview_0_8s_aligned is False
    assert any("0:00-0:08" in adv for adv in rep_bad.advisories)


# ---------------------------------------------------------------------------
# 11. Theme-Native NB3 Prompt Builder & CLI Flag Coverage
# ---------------------------------------------------------------------------


def test_theme_native_nb3_prompt_builder_across_all_3_themes_and_4_layouts() -> None:
    """Verify build_thumbnail_nb3_prompt injects active theme material & layout locks cleanly."""
    for theme_id in ALL_V6_THEMES:
        theme = schemas.load_theme_manifest(theme_id)
        for layout in ALL_V6_LAYOUTS:
            concept = _concept_for_layout(layout)
            prompt = th.build_thumbnail_nb3_prompt(concept, theme_manifest=theme)
            assert theme.display_name in prompt
            assert theme.thumbnail.material_clause in prompt
            assert f"COMPOSITION LOCK ({layout})" in prompt
            assert th.THUMB_CONCEPT_METAPHOR_CLAUSE in prompt
            assert "ZERO TEXT" in prompt.upper()
            if layout == "magnified_anomaly":
                assert "FOCAL ANOMALY COORDINATE" in prompt


def test_cli_supports_theme_uhd_legacy_2mb_and_video_path_flags(tmp_path: Path) -> None:
    """Verify CLI --plan, --theme, --uhd, --legacy-2mb, and --video-path flags work offline."""
    _, ws = _create_v6_workspace(tmp_path / "cli_vellum", theme_id="engineering_vellum")
    env = dict(os.environ)
    env.pop("GEMINI_API_KEY", None)
    env["CTL_PLUGIN_ROOT"] = str(REPO_ROOT)

    vellum_plan_path = tmp_path / "vellum_plan.json"
    schemas.save_json_atomic(
        vellum_plan_path,
        th.ThumbnailPlan(
            theme_id="engineering_vellum",
            candidates=[_concept_for_layout("split_reality", concept_id="A")],
        ),
    )

    # 1. --theme engineering_vellum --plan ... --uhd --dry-run --json
    proc_uhd = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "thumbnails.py"),
            "--workspace",
            str(ws),
            "--plan",
            str(vellum_plan_path),
            "--theme",
            "engineering_vellum",
            "--uhd",
            "--dry-run",
            "--json",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc_uhd.returncode == 0, f"CLI UHD failed:\n{proc_uhd.stderr}"
    parsed_uhd = th.ThumbnailPackagingReport.model_validate_json(proc_uhd.stdout)
    assert parsed_uhd.passed is True
    assert parsed_uhd.theme_id == "engineering_vellum"
    assert parsed_uhd.dpr == th.THUMB_UHD_DPR
    assert all(c.width_px == 3840 and c.height_px == 2160 for c in parsed_uhd.candidates)
    assert all(
        c.photometry["edge_contrast_vs_ffffff"] >= th.LIGHT_MIN_EDGE_CONTRAST_VS_FF
        for c in parsed_uhd.candidates
    )

    # 2. --theme editorial_broadsheet --plan ... --legacy-2mb --video-path <mp4> --dry-run --json
    if shutil.which("ffmpeg"):
        _, ws_ed = _create_v6_workspace(tmp_path / "cli_ed", theme_id="editorial_broadsheet")
        ed_plan_path = tmp_path / "ed_plan.json"
        schemas.save_json_atomic(
            ed_plan_path,
            th.ThumbnailPlan(
                theme_id="editorial_broadsheet",
                candidates=[_concept_for_layout("big_number_poster", concept_id="A")],
            ),
        )
        ed_mp4 = _build_animated_hook_mp4(tmp_path / "ed_hook.mp4", theme_id="editorial_broadsheet")
        proc_ed = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "thumbnails.py"),
                "--workspace",
                str(ws_ed),
                "--plan",
                str(ed_plan_path),
                "--theme",
                "editorial_broadsheet",
                "--legacy-2mb",
                "--video-path",
                str(ed_mp4),
                "--dry-run",
                "--json",
            ],
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        assert proc_ed.returncode == 0, f"CLI broadsheet failed:\n{proc_ed.stderr}"
        parsed_ed = th.ThumbnailPackagingReport.model_validate_json(proc_ed.stdout)
        assert parsed_ed.passed is True
        assert parsed_ed.theme_id == "editorial_broadsheet"
        assert parsed_ed.inline_preview_dsp.get("passed") is True
        assert all(c.file_size_bytes <= th.THUMB_LEGACY_2MB_BYTES for c in parsed_ed.candidates)


def test_cross_theme_override_ignores_mismatched_visual_bible_and_normalizes_light_paper(
    tmp_path: Path,
) -> None:
    """Overriding --theme on a warm_chalkboard book must not inject dark-slate bible prompts or plates."""
    book_dir, _ws = _create_v6_workspace(tmp_path / "cross_theme", theme_id="warm_chalkboard")
    vb = schemas.load_visual_bible(book_dir / "visual_bible.json")
    assert vb.aesthetic_preset == "warm_chalkboard"

    vellum = schemas.load_theme_manifest("engineering_vellum")
    tokens = ctl_tokens.compile_tokens_dict(vellum.model_dump(mode="python"))
    concept = _concept_for_layout("big_number_poster", concept_id="A")

    prompt = th.build_thumbnail_nb3_prompt(
        concept,
        theme_manifest=vellum,
        visual_bible=vb,
        tokens=tokens,
    )
    assert "#19231F" not in prompt
    assert "Hagoromo" not in prompt
    assert "Engineering Vellum" in prompt

    # Light-paper NB3 resize helper must normalize off-white paper edges to pure #FFFFFF for multiply
    import io

    buf = io.BytesIO()
    Image.new("RGB", (640, 360), (240, 235, 224)).save(buf, format="PNG")
    norm_bytes = th._resize_hero_bicubic(
        buf.getvalue(),
        target_size=(640, 360),
        theme_manifest=vellum,
    )
    with Image.open(io.BytesIO(norm_bytes)) as norm_im:
        arr = np.asarray(norm_im.convert("RGB"))
        assert tuple(int(v) for v in arr[0, 0]) == (255, 255, 255)
        assert tuple(int(v) for v in arr[-1, -1]) == (255, 255, 255)

    # Dark-matte chalkboard calibration restores studio overhead pool without lifting outer perimeter
    chalk = schemas.load_theme_manifest("warm_chalkboard")
    dim_chalk = Image.new("RGB", (640, 360), (25, 35, 31))
    draw = ImageDraw.Draw(dim_chalk)
    draw.ellipse([260, 50, 590, 310], fill=(165, 160, 130))
    cal_chalk = th.calibrate_warm_chalkboard_thumbnail_hero(dim_chalk, theme_manifest=chalk)
    raw_y = float(th._srgb_u8_to_linear_y(np.asarray(dim_chalk, dtype=np.uint8)).mean())
    cal_arr = np.asarray(cal_chalk, dtype=np.uint8)
    cal_y = float(th._srgb_u8_to_linear_y(cal_arr).mean())
    assert cal_y > raw_y + 0.04
    cal_y_map = th._srgb_u8_to_linear_y(cal_arr)
    assert float(cal_y_map[:6, :].mean()) <= th.CHALK_MAX_PERIMETER_MEAN_Y
