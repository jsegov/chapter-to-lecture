"""TeX-free tests for V4/V6 CinemaKit v2, SafeIcon (96 Lucide icons), Themed Ambient Canvas, EditorialFrame, video slots & SFX."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
from manim import (
    Animation,
    Group,
    ImageMobject,
    LaggedStart,
    SVGMobject,
    VGroup,
    VMobject,
    config,
    tempconfig,
)
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import lecture_kit as lk
from schemas import SfxEventManifest, VideoOverlayManifest


@pytest.fixture(autouse=True)
def _isolate_manim_and_strip_tex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Force Manim media into tmp_path and strip any TeX directories from PATH."""
    old_media = config.media_dir
    config.media_dir = str(tmp_path / "manim_media")

    clean_path = os.pathsep.join(
        p
        for p in os.environ.get("PATH", "").split(os.pathsep)
        if p and not (Path(p) / "latex").exists() and not (Path(p) / "pdflatex").exists()
    )
    monkeypatch.setenv("PATH", clean_path)
    monkeypatch.setenv("CTL_PLUGIN_ROOT", str(REPO_ROOT))
    monkeypatch.delenv("CTL_AMBIENT_CANVAS", raising=False)
    monkeypatch.delenv("CTL_SCENE_MOOD", raising=False)
    monkeypatch.delenv("CTL_RENDER_QUALITY", raising=False)
    monkeypatch.delenv("CTL_SCENE_DIR", raising=False)
    monkeypatch.delenv("CTL_THEME", raising=False)
    assert shutil.which("latex") is None
    assert shutil.which("pdflatex") is None
    yield
    lk.apply_theme("warm_chalkboard")
    config.media_dir = old_media


def _make_scene_workspace(tmp_path: Path, scene_id: str = "scene_01_cinema_demo") -> Path:
    scene_dir = tmp_path / "04_scenes" / scene_id
    (scene_dir / "assets").mkdir(parents=True, exist_ok=True)
    return scene_dir


# ---------------------------------------------------------------------------
# 1. Themed Ambient Canvas & _ctl_is_backdrop Exemptions
# ---------------------------------------------------------------------------


def test_themed_ambient_canvas_wiring_and_mood_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_dir = _make_scene_workspace(tmp_path, "scene_02_build_demo")
    sb_dir = tmp_path / "02_pedagogy"
    sb_dir.mkdir(parents=True, exist_ok=True)
    (sb_dir / "director_storyboard.json").write_text(
        json.dumps(
            {
                "scenes": [
                    {"scene_id": "scene_02_build_demo", "music_mood": "derivation"},
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))

    # 1. Storyboard fallback mood -> warm_chalkboard_derivation.png (0 extra mobjects, 0 image slots)
    with tempconfig({"pixel_width": 320, "pixel_height": 180}):
        sc = lk.LectureScene()
        sc.setup()
        assert sc._ambient_backdrop_path is not None
        assert sc._ambient_backdrop_path.name == "warm_chalkboard_derivation.png"
        assert sc.camera.background_image == str(sc._ambient_backdrop_path)
        assert sc.camera.background.shape[:2] == (180, 320)
        assert sc.verify_frame("empty_chalkboard") == []

    # 2. CTL_SCENE_MOOD overrides storyboard
    monkeypatch.setenv("CTL_SCENE_MOOD", "resolution")
    sc2 = lk.LectureScene()
    sc2.setup()
    assert sc2._ambient_backdrop_path is not None
    assert sc2._ambient_backdrop_path.name == "warm_chalkboard_resolution.png"

    # 3. Class attribute ambient_mood overrides CTL_SCENE_MOOD
    class _BuildScene(lk.LectureScene):
        ambient_mood = "build"

    sc3 = _BuildScene()
    sc3.setup()
    assert sc3._ambient_backdrop_path is not None
    assert sc3._ambient_backdrop_path.name == "warm_chalkboard_build.png"

    # 3b. Light-theme override loads engineering_vellum_build.png
    monkeypatch.setenv("CTL_THEME", "engineering_vellum")
    sc_vellum = _BuildScene()
    sc_vellum.setup()
    assert sc_vellum._ambient_backdrop_path is not None
    assert sc_vellum._ambient_backdrop_path.name == "engineering_vellum_build.png"
    monkeypatch.delenv("CTL_THEME", raising=False)
    lk.apply_theme("warm_chalkboard")

    # 4. CTL_AMBIENT_CANVAS=0 falls back cleanly to solid canvas_bg
    monkeypatch.setenv("CTL_AMBIENT_CANVAS", "0")
    sc4 = _BuildScene()
    sc4.setup()
    assert sc4._ambient_backdrop_path is None
    assert sc4.camera.background_image is None

    # 5. CTL_AMBIENT_CANVAS=false also disables canvas
    monkeypatch.setenv("CTL_AMBIENT_CANVAS", "false")
    sc5 = lk.LectureScene()
    sc5.setup()
    assert sc5._ambient_backdrop_path is None


def test_ctl_is_backdrop_exempt_in_verify_frame_and_clear_except(tmp_path: Path) -> None:
    sc = lk.LectureScene()
    sc.setup()
    # Oversized StageGlow that spans into caption band & overlaps a centered GlassCard
    glow = lk.StageGlow(radius=4.5, color=lk.BLUE_C, peak_opacity=0.14, rings=5)
    card = lk.GlassCard("Drift Detector", "Monitors judge stability.", icon="activity")
    sc.stage.register("glow", glow)
    sc.stage.register("card", card)
    sc.add(glow, card)

    assert getattr(glow, "_ctl_is_backdrop", False) is True
    assert getattr(glow, "_ctl_ignore_overlap", False) is True
    assert not any(isinstance(m, ImageMobject) for m in glow.get_family())

    # verify_frame ignores _ctl_is_backdrop for bounds, caption intrusion, and overlap
    assert sc.verify_frame("backdrop_check") == []

    # stage.clear_except() keeps _ctl_is_backdrop while fading foreground card
    anim = sc.stage.clear_except()
    assert anim is not None
    faded_mobs = [a.mobject for a in anim.animations]
    assert card in faded_mobs
    assert glow not in faded_mobs
    assert "glow" in sc.stage._registry
    assert "card" not in sc.stage._registry


# ---------------------------------------------------------------------------
# 2. SafeIcon — ALL 96 Bundled Lucide Icons, Pure VMobject, ZERO SVGMobject
# ---------------------------------------------------------------------------


def test_all_96_lucide_icons_compile_to_non_empty_vmobjects() -> None:
    names = lk.list_icons()
    assert len(names) == 96
    for required in (
        "monitor",
        "anchor",
        "git-commit-horizontal",
        "message-square-warning",
        "git-compare",
    ):
        assert required in names

    size = 0.48
    for icon_name in names:
        ic = lk.SafeIcon(icon_name, color=lk.BLUE_C, size=size, stroke_width=2.4)
        assert isinstance(ic, VMobject)
        assert isinstance(ic, VGroup)
        assert len(ic.submobjects) > 0, f"Icon {icon_name!r} has no submobjects"
        pts = ic.get_all_points()
        assert pts is not None and len(pts) > 0, f"Icon {icon_name!r} has no points"
        assert ic.width > 0 or ic.height > 0, f"Icon {icon_name!r} has zero geometry"
        assert ic.width <= size * 1.15 and ic.height <= size * 1.15, (
            f"Icon {icon_name!r} bbox ({ic.width:.3f}x{ic.height:.3f}) exceeds size={size}"
        )
        for sub in ic.get_family():
            assert not isinstance(sub, SVGMobject), f"Icon {icon_name!r} used SVGMobject!"
            assert not isinstance(sub, ImageMobject), f"Icon {icon_name!r} used ImageMobject!"


def test_safe_icon_aliases_unknown_error_and_all_svg_path_commands() -> None:
    # Aliases & underscore normalization
    ic_alias = lk.SafeIcon("check_circle", color=lk.GREEN_C)
    assert ic_alias._ctl_name == "icon:check-circle-2"
    ic_alert = lk.SafeIcon("alert", color=lk.RED_C)
    assert ic_alert._ctl_name == "icon:alert-triangle"

    # Unknown icon raises KeyError with helpful matches / samples
    with pytest.raises(KeyError, match=r"Close matches|Sample available icons"):
        lk.SafeIcon("zzzz_nonexistent_icon_xyz")
    with pytest.raises(KeyError, match="users"):
        lk.SafeIcon("usres")

    # Exercise S/s, Q/q, T/t, A/a with compact arc flags, polygon primitive
    pt_fn = lambda x, y: np.array([(x - 12.0) * 0.02, (12.0 - y) * 0.02, 0.0])
    style = {"fill_opacity": 0.0, "stroke_color": lk.WHITE, "stroke_width": 2.0}
    d_full = (
        "M2 2 L6 2 h4 v4 l2 2 H14 V10 "
        "C16 10 18 12 18 14 S20 18 22 18 "
        "Q18 20 14 20 T6 20 "
        "a2 2 0 014 0 A2 2 0 1 0 12 22 Z"
    )
    vm = lk._build_svg_path_vmobject(d_full, pt_fn, style)
    assert len(vm.get_all_points()) > 20

    poly = lk._build_lucide_primitive(
        {"type": "polygon", "points": [[2, 2], [22, 2], [12, 22]]},
        pt_fn,
        0.02,
        style,
    )
    assert len(poly.get_all_points()) > 0

    # Zero SVGMobject usage in lecture_kit.py source
    src = (SCRIPTS_DIR / "lecture_kit.py").read_text(encoding="utf-8")
    assert "SVGMobject(" not in src


# ---------------------------------------------------------------------------
# 3. CinemaKit v2 Components & HeaderBar / swap_header
# ---------------------------------------------------------------------------


def test_cinemakit_v2_cards_and_callout_contracts() -> None:
    sc = lk.LectureScene()
    sc.setup()

    # GlassCard: Greek-safe default Inter font, .bg at [0], .border unfilled, .content, pulse_border
    gc = lk.GlassCard(
        "Cohen's κ Ceiling",
        body="Noisy human labels cap automated LLM judge accuracy.",
        icon="scale",
        eyebrow="ALIGNMENT",
        accent_color=lk.BLUE_C,
        width=4.2,
    )
    assert gc[0] is gc.bg
    assert gc.border.fill_opacity == 0.0
    assert gc.content is not None
    assert isinstance(gc.pulse_border(), Animation)

    # GlassCard with Sequence[str] bullets and Mobject body
    gc_bullets = lk.GlassCard(
        "Checklist", body=["Blind review", "Frozen anchor set"], accent_edge="left"
    )
    assert gc_bullets[0] is gc_bullets.bg
    gc_mob = lk.GlassCard("Formula Card", body=lk.Formula(r"\kappa = 0.85"), accent_edge="none")
    assert gc_mob[0] is gc_mob.bg

    # MetricStatCard: string value + delta + omitted label, and live numeric SafeDecimal
    mc_str = lk.MetricStatCard(
        "κ: 0.42 → 0.94",
        eyebrow="DIAGNOSTIC PUZZLE",
        delta="0 Rubric Edits",
        icon="git-commit-horizontal",
        accent_color=lk.YELLOW_C,
    )
    assert mc_str[0] is mc_str.bg
    assert mc_str.border.fill_opacity == 0.0
    assert mc_str.delta_mob is not None

    mc_num = lk.MetricStatCard(
        0.42,
        "Observed Kappa",
        num_decimal_places=2,
        accent_color=lk.GREEN_C,
    )
    mc_num.set_value(0.91)
    assert abs(mc_num._backed_decimal.get_value() - 0.91) < 1e-6

    # CalloutBanner
    banner = lk.CalloutBanner(
        "2–1 Majority Vote — What Quietly Breaks?",
        icon="help-circle",
        eyebrow="PAUSE & PONDER",
        subtitle="Think about how disagreements compound at scale.",
        accent_color=lk.YELLOW_C,
    )
    assert banner[0] is banner.bg
    assert banner.border.fill_opacity == 0.0
    assert banner.width <= 11.6 + 1e-6

    # Layout side-by-side inside safe bounds -> 0 verify_frame errors
    lk.fit_in_zone(gc, lk.LEFT_ZONE)
    lk.fit_in_zone(mc_num, lk.RIGHT_ZONE)
    sc.add(gc, mc_num)
    assert sc.verify_frame("cards_pair") == []


def test_header_bar_bounds_and_swap_header_zero_double_exposure(tmp_path: Path) -> None:
    hdr_prog = lk.HeaderBar(
        "Three Evaluation Traps & The Alignment Stack",
        act_label="ACT 7 · TRAPS & SYNTHESIS",
        step_index=8,
        step_total=8,
        accent_color=lk.PURPLE_C,
    )
    hdr_badge = lk.HeaderBar(
        "κ Drift & Alignment",
        act_label="ACT 3",
        badge_text="LIVE DEMO",
        font="Inter",
    )
    sc = lk.LectureScene()
    sc.setup()
    sc.add(hdr_prog)
    assert sc.verify_frame("header_progress") == []
    sc.remove(hdr_prog)
    sc.add(hdr_badge)
    assert sc.verify_frame("header_badge") == []

    # Verify swap_header performs sequential swap with ZERO double exposure in a real render
    scene_dir = _make_scene_workspace(tmp_path, "scene_03_header_swap")
    seen_double_exposure = False
    headers_seen: list[lk.HeaderBar] = []

    class _HeaderSwapScene(lk.LectureScene):
        def construct(self) -> None:
            self.h1 = self.swap_header(
                "Step One", act_label="ACT 1", step_index=1, step_total=3, run_time=0.2
            )
            headers_seen.append(self.h1)
            self.wait(0.5)
            self.h2 = self.swap_header(
                "Step Two — κ Check",
                act_label="ACT 2",
                step_index=2,
                step_total=3,
                font="Inter",
                run_time=0.2,
            )
            headers_seen.append(self.h2)
            assert self.h1 not in self.mobjects
            assert self.h2 in self.mobjects
            assert self._active_header is self.h2
            assert self.verify_frame("after_swap") == []

        def update_to_time(self, t: float) -> None:
            nonlocal seen_double_exposure
            super().update_to_time(t)
            if (
                hasattr(self, "h1")
                and hasattr(self, "h2")
                and self.h1 in self.mobjects
                and self.h2 in self.mobjects
            ):
                seen_double_exposure = True

    old_env = os.environ.get("CTL_SCENE_DIR")
    os.environ["CTL_SCENE_DIR"] = str(scene_dir)
    try:
        with tempconfig(
            {
                "write_to_movie": False,
                "disable_caching": True,
                "frame_rate": 15,
                "pixel_width": 320,
                "pixel_height": 180,
                "media_dir": str(tmp_path / "m_hdr"),
            }
        ):
            _HeaderSwapScene().render()
    finally:
        if old_env is None:
            os.environ.pop("CTL_SCENE_DIR", None)
        else:
            os.environ["CTL_SCENE_DIR"] = old_env

    assert len(headers_seen) == 2
    assert seen_double_exposure is False


# ---------------------------------------------------------------------------
# 4. EditorialFrame, overlay_layer (0 Overlap Errors), is_asset_fallback & load_editorial_frame
# ---------------------------------------------------------------------------


def test_editorial_frame_overlay_layer_and_fallback_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_dir = _make_scene_workspace(tmp_path, "scene_01_editorial")
    assets_dir = scene_dir / "assets"

    # Normal multi-layer editorial plate (layer_0 + layer_1)
    l0 = assets_dir / "duplex_cutaway_layer_0.png"
    l1 = assets_dir / "duplex_cutaway_layer_1.png"
    flat = assets_dir / "duplex_cutaway.png"
    Image.new("RGBA", (1200, 900), (11, 17, 28, 255)).save(l0)
    Image.new("RGBA", (1200, 900), (88, 196, 221, 180)).save(l1)
    Image.new("RGBA", (1200, 900), (11, 17, 28, 255)).save(flat)
    (assets_dir / "duplex_cutaway.anchors.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "asset_id": "duplex_cutaway",
                "producer": "editorial_plate",
                "spec_hash": "sha256:" + "a" * 64,
                "canvas_px": {
                    "width": 1200,
                    "height": 900,
                    "dpr": 2,
                    "physical_width": 1200,
                    "physical_height": 900,
                },
                "anchors": {"hero": {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}},
                "routes": {},
                "layers": {
                    "layer_0": "04_scenes/scene_01_editorial/assets/duplex_cutaway_layer_0.png",
                    "layer_1": "04_scenes/scene_01_editorial/assets/duplex_cutaway_layer_1.png",
                },
                "fallback_used": False,
            }
        ),
        encoding="utf-8",
    )

    # Fallback asset (sentinel 64x64 with fallback_used=True)
    Image.new("RGBA", (64, 64), (13, 17, 23, 255)).save(assets_dir / "failed_plate.png")
    (assets_dir / "failed_plate.anchors.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "asset_id": "failed_plate",
                "producer": "editorial_plate",
                "spec_hash": "sha256:" + "b" * 64,
                "canvas_px": {
                    "width": 64,
                    "height": 64,
                    "dpr": 2,
                    "physical_width": 64,
                    "physical_height": 64,
                },
                "anchors": {},
                "routes": {},
                "fallback_used": True,
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))
    sc = lk.LectureScene()
    sc.setup()

    assert sc.is_asset_fallback("duplex_cutaway") is False
    assert sc.is_asset_fallback("failed_plate") is True

    # Load normal EditorialFrame + overlay_layer("layer_1")
    frame = sc.load_editorial_frame(
        "duplex_cutaway",
        zone=lk.LEFT_ZONE,
        layer="layer_0",
        eyebrow="CASE STUDY",
        caption="Investor duplex architectural cutaway",
    )
    assert isinstance(frame, lk.EditorialFrame)
    assert isinstance(frame, Group)
    assert not isinstance(frame, VGroup)
    assert frame[0] is frame.bg

    ov = frame.overlay_layer("layer_1", z_offset=0.5)
    assert isinstance(ov, lk.AnchorOverlayCard)
    assert np.linalg.norm(ov.get_center() - frame.card.get_center()) < 1e-6
    assert abs(ov.width - frame.card.width) < 1e-6
    assert abs(ov.height - frame.card.height) < 1e-6
    assert ov.z_index > frame.card.z_index
    assert getattr(ov, "_ctl_parent_card", None) is frame.card
    assert getattr(ov, "_ctl_ignore_overlap", False) is True

    # Unknown layer raises clean KeyError
    with pytest.raises(KeyError, match="layer_1"):
        frame.overlay_layer("layer_99")

    # Fallback asset automatically returns deterministic GlassCard
    fb_card = sc.load_editorial_frame(
        "failed_plate",
        zone=lk.RIGHT_ZONE,
        fallback_title="Synthetic Collusion",
        fallback_subtitle="Deterministic GlassCard fallback",
        fallback_icon="alert-triangle",
    )
    assert isinstance(fb_card, lk.GlassCard)

    # Putting frame + overlay_layer + fallback GlassCard on stage passes verify_frame with 0 errors!
    sc.add(frame, ov, fb_card)
    violations = sc.verify_frame("editorial_multilayer_check")
    assert violations == [], f"Unexpected verify_frame violations: {violations}"


# ---------------------------------------------------------------------------
# 5. Kinetic Helpers (Ease, enter, exit_mob, stagger_enter, wait_to, camera_push/reset)
# ---------------------------------------------------------------------------


def test_kinetic_helpers_and_camera_controls() -> None:
    for fn in (
        lk.Ease.out_cubic,
        lk.Ease.in_cubic,
        lk.Ease.out_expo,
        lk.Ease.out_back,
        lk.Ease.in_out_cubic,
        lk.Ease.snap,
    ):
        assert abs(fn(0.0) - 0.0) < 1e-9
        assert abs(fn(1.0) - 1.0) < 1e-9
        assert np.isfinite(fn(0.5))
    # Damped out_back subtly overshoots 1.0
    assert 1.0 < lk.Ease.out_back(0.72) < 1.10

    c1 = lk.GlassCard("Card A")
    c2 = lk.GlassCard("Card B")
    assert isinstance(lk.enter(c1), Animation)
    assert isinstance(lk.exit_mob(c1), Animation)
    stag = lk.stagger_enter([c1, c2])
    assert isinstance(stag, LaggedStart)

    sc = lk.LectureScene()
    sc.setup()
    # camera_push & camera_reset
    push_anim = sc.camera_push(scale=0.90, target=c1).build()
    assert push_anim.target_mobject.width < config.frame_width
    assert push_anim.target_mobject.get_center()[1] < c1.get_center()[1]
    reset_anim = sc.camera_reset().build()
    assert abs(reset_anim.target_mobject.width - config.frame_width) < 1e-6


# ---------------------------------------------------------------------------
# 6. mount_video_slot (draft & final) + sfx() + Schema Validation (fps=15 & fps=30)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fps", [15, 30])
def test_video_overlays_and_sfx_manifests_validate_against_schemas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fps: int
) -> None:
    scene_id = "scene_08_traps_and_synthesis"
    scene_dir = _make_scene_workspace(tmp_path, scene_id)
    assets_dir = scene_dir / "assets"

    # Provide keyframe PNG + MP4 placeholder file + anchors.json
    Image.new("RGBA", (1280, 720), (13, 17, 23, 255)).save(assets_dir / "s08_stinger.png")
    (assets_dir / "s08_stinger.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    (assets_dir / "s08_stinger.anchors.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "asset_id": "s08_stinger",
                "producer": "html_motion",
                "spec_hash": "sha256:" + "c" * 64,
                "canvas_px": {
                    "width": 1280,
                    "height": 720,
                    "dpr": 2,
                    "physical_width": 1280,
                    "physical_height": 720,
                },
                "anchors": {},
                "routes": {},
                "mp4_path": f"04_scenes/{scene_id}/assets/s08_stinger.mp4",
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))

    # --- Draft mode: keyframe EditorialFrame + Ken Burns, NO video_overlays.json ---
    monkeypatch.setenv("CTL_RENDER_QUALITY", "draft")
    with tempconfig({"frame_rate": fps, "pixel_width": 854, "pixel_height": 480}):
        sc_draft = lk.LectureScene()
        sc_draft.setup()
        draft_slot = sc_draft.mount_video_slot(
            "s08_stinger",
            zone=lk.MAIN_STAGE,
            duration_s=2.0,
            start_s=0.0,
            eyebrow="ACT 7",
        )
        assert isinstance(draft_slot, lk.EditorialFrame)
        assert isinstance(draft_slot.ken_burns(2.0).build(), Animation)
        assert sc_draft._video_overlays == []

    # --- Final mode: bezel + video_overlays.json + sfx_events.json on tear_down ---
    monkeypatch.setenv("CTL_RENDER_QUALITY", "final")
    with tempconfig({"frame_rate": fps, "pixel_width": 1920, "pixel_height": 1080}):
        sc_final = lk.LectureScene()
        sc_final.setup()
        sc_final.timeline._active_beat_id = "s08_b01"

        final_slot = sc_final.mount_video_slot(
            "s08_stinger",
            zone=lk.LEFT_ZONE,
            duration_s=2.4,
            start_s=0.5,
            eyebrow="STINGER",
            caption="Pre-rendered motion plate",
        )
        assert isinstance(final_slot, Group)
        assert not isinstance(final_slot, lk.EditorialFrame)
        sc_final.add(final_slot)
        assert sc_final.verify_frame("video_slot_final") == []

        # SFX validation & 450ms refractory enforcement
        with pytest.raises(ValueError, match="Unknown SFX cue"):
            sc_final.sfx("not_a_real_cue")
        with pytest.raises(ValueError, match="volume_db"):
            sc_final.sfx("tick_soft", volume_db=12.0)

        assert sc_final.sfx("whoosh_in", offset_s=1.0, volume_db=-2.0) is True
        # Within 450ms refractory window -> non-priority cue suppressed!
        assert sc_final.sfx("tick_soft", offset_s=1.2) is False
        # Priority cue bypasses refractory window!
        assert sc_final.sfx("thud_alert", offset_s=1.25, volume_db=1.5) is True
        # Past 450ms after 1.25 -> non-priority cue accepted again
        assert sc_final.sfx("pop_reveal", offset_s=1.8, beat_id="s08_b02") is True

        sc_final.tear_down()

    ov_path = scene_dir / "video_overlays.json"
    sfx_path = scene_dir / "sfx_events.json"
    assert ov_path.is_file()
    assert sfx_path.is_file()

    ov_manifest = VideoOverlayManifest.model_validate_json(ov_path.read_text(encoding="utf-8"))
    assert ov_manifest.scene_id == scene_id
    assert ov_manifest.fps == fps
    assert ov_manifest.resolution == (1920, 1080)
    assert len(ov_manifest.overlays) == 1
    ov0 = ov_manifest.overlays[0]
    assert ov0.asset_id == "s08_stinger"
    assert ov0.start_frame == round(0.5 * fps)
    assert ov0.end_frame == ov0.start_frame + round(2.4 * fps)
    rx, ry, rw, rh = ov0.rect_px
    assert 0 <= rx < 1920 and 0 <= ry < 1080
    assert rw >= 2 and rh >= 2 and rw % 2 == 0 and rh % 2 == 0
    assert rx + rw <= 1920 and ry + rh <= 1080

    sfx_manifest = SfxEventManifest.model_validate_json(sfx_path.read_text(encoding="utf-8"))
    assert sfx_manifest.scene_id == scene_id
    assert sfx_manifest.fps == fps
    assert [e.cue_name for e in sfx_manifest.events] == ["whoosh_in", "thud_alert", "pop_reveal"]
    assert sfx_manifest.events[0].frame == round(1.0 * fps)
    assert sfx_manifest.events[0].beat_id == "s08_b01"
    assert sfx_manifest.events[2].beat_id == "s08_b02"


def test_wait_to_advances_real_scene_timeline(tmp_path: Path) -> None:
    scene_dir = _make_scene_workspace(tmp_path, "scene_04_wait_to")
    deltas: list[float] = []

    class _WaitToScene(lk.LectureScene):
        def construct(self) -> None:
            deltas.append(self.wait_to(0.4))
            # Already at ~0.4s -> asking for 0.2s returns 0.0
            deltas.append(self.wait_to(0.2))
            deltas.append(self.wait_to(0.8))

    old_env = os.environ.get("CTL_SCENE_DIR")
    os.environ["CTL_SCENE_DIR"] = str(scene_dir)
    try:
        with tempconfig(
            {
                "write_to_movie": False,
                "disable_caching": True,
                "frame_rate": 15,
                "pixel_width": 320,
                "pixel_height": 180,
                "media_dir": str(tmp_path / "m_wait"),
            }
        ):
            sc = _WaitToScene()
            sc.render()
            assert sc.timeline.now() >= 0.75
    finally:
        if old_env is None:
            os.environ.pop("CTL_SCENE_DIR", None)
        else:
            os.environ["CTL_SCENE_DIR"] = old_env

    assert deltas[0] > 0.35
    assert deltas[1] == 0.0
    assert deltas[2] > 0.35
