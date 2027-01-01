"""TeX-free unit & Manim smoke tests for V5 Cinema Motion Grammar & Plane-Aware QA in ``lecture_kit.py``."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
from manim import (
    LEFT,
    ORIGIN,
    RIGHT,
    Animation,
    AnimationGroup,
    Circle,
    FadeIn,
    FadeTransform,
    Group,
    Rectangle,
    ReplacementTransform,
    Square,
    TransformMatchingShapes,
    VGroup,
    config,
    tempconfig,
)
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import lecture_kit as lk
from schemas import ActualBeatOffsets, SfxEventManifest, VideoOverlayManifest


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
    monkeypatch.delenv("CTL_AUDIO_MANIFEST", raising=False)
    assert shutil.which("latex") is None
    assert shutil.which("pdflatex") is None
    yield
    config.media_dir = old_media


def _make_scene_workspace(tmp_path: Path, scene_id: str = "scene_01_v5_motion") -> Path:
    scene_dir = tmp_path / "04_scenes" / scene_id
    (scene_dir / "assets").mkdir(parents=True, exist_ok=True)
    return scene_dir


def _write_diorama_asset(
    scene_dir: Path,
    asset_id: str,
    *,
    num_layers: int = 3,
    size: tuple[int, int] = (640, 360),
    anchors: dict[str, dict[str, float]] | None = None,
    fallback_used: bool = False,
) -> dict[str, Path]:
    assets_dir = scene_dir / "assets"
    layer_rel: dict[str, str] = {}
    layer_files: dict[str, Path] = {}
    palette = [
        (11, 17, 28, 255),
        (88, 196, 221, 190),
        (131, 193, 103, 180),
        (255, 255, 0, 170),
        (252, 98, 85, 170),
        (154, 114, 172, 170),
    ]
    for k in range(num_layers):
        p = assets_dir / f"{asset_id}_layer_{k}.png"
        Image.new("RGBA", size, palette[k % len(palette)]).save(p)
        layer_files[f"layer_{k}"] = p
        layer_rel[f"layer_{k}"] = f"04_scenes/{scene_dir.name}/assets/{p.name}"
    Image.new("RGBA", size, palette[0]).save(assets_dir / f"{asset_id}.png")
    (assets_dir / f"{asset_id}.anchors.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "asset_id": asset_id,
                "producer": "editorial_plate",
                "spec_hash": "sha256:" + "d" * 64,
                "canvas_px": {
                    "width": size[0],
                    "height": size[1],
                    "dpr": 2,
                    "physical_width": size[0],
                    "physical_height": size[1],
                },
                "anchors": anchors
                or {
                    "tower": {"x": 0.55, "y": 0.35, "w": 0.20, "h": 0.25},
                    "corner_edge": {"x": 0.90, "y": 0.92, "w": 0.08, "h": 0.06},
                },
                "routes": {},
                "layers": layer_rel,
                "fallback_used": fallback_used,
            }
        ),
        encoding="utf-8",
    )
    return layer_files


def _write_card_png(path: Path, size: tuple[int, int] = (320, 200)) -> Path:
    Image.new("RGBA", size, (13, 17, 23, 255)).save(path)
    return path


# ---------------------------------------------------------------------------
# 1. Plane-Aware verify_frame(), Anonymous Group Unwrap & Dual Image Budget
# ---------------------------------------------------------------------------


def test_plane_resolution_and_proto1_exact_geometry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert lk.CTL_PLANES == ("backdrop", "diorama", "scrim", "content", "hud")

    # Plane resolver checks explicit plane + legacy flags + default
    m_default = Circle()
    assert lk._resolve_mobject_plane(m_default) == "content"
    m_bg = Circle()
    m_bg._ctl_is_backdrop = True
    assert lk._resolve_mobject_plane(m_bg) == "backdrop"
    m_dim = Rectangle()
    m_dim._ctl_is_dim_mask = True
    assert lk._resolve_mobject_plane(m_dim) == "scrim"
    m_hud = Circle()
    m_hud._ctl_plane = "hud"
    assert lk._resolve_mobject_plane(m_hud) == "hud"
    m_invalid = Circle()
    m_invalid._ctl_plane = "unknown_plane"
    assert lk._resolve_mobject_plane(m_invalid) == "content"

    # Reproduce proto1 exact geometry: unboxed full-bleed diorama + scrim + glow + HUD callout
    scene_dir = _make_scene_workspace(tmp_path, "scene_01_proto1_qa")
    _write_diorama_asset(scene_dir, "city_iso", num_layers=3)
    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))

    sc = lk.LectureScene()
    sc.setup()
    glow = lk.StageGlow(radius=5.0)
    diorama = sc.load_diorama("city_iso", overscan=1.06)
    assert isinstance(diorama, lk.ParallaxDiorama)
    callout = diorama.add_hud_callout("tower", "Drift +18%", offset=np.array([1.2, 0.6, 0.0]))
    hdr = lk.HeaderBar("Eval Drift", act_label="ACT 1")
    content_card = lk.GlassCard("Summary", "Clean foreground card", width=3.4).move_to(
        np.array([-3.0, 0.0, 0.0])
    )
    sc.add(glow, diorama, hdr, callout, content_card)

    # Zero false positives on full-bleed diorama + scrim + cross-plane stacking!
    assert sc.verify_frame("proto1_clean") == []

    # Now add a foreground HUD VGroup that pokes out to x=6.70 (> 6.65 = SAFE_FRAME.x_max + 0.05)
    bad_hud = VGroup(Rectangle(width=1.4, height=0.5)).move_to(np.array([6.0, 1.0, 0.0]))
    assert abs(float(bad_hud.get_right()[0]) - 6.70) < 1e-6
    bad_hud._ctl_plane = "hud"
    sc.add(bad_hud)

    violations = sc.verify_frame("proto1_hud_overflow")
    codes = [v["code"] for v in violations]
    assert codes == ["EDGE_OVERFLOW"], f"Expected exactly 1 EDGE_OVERFLOW, got {violations}"
    assert violations[0]["plane"] == "hud"
    assert violations[0]["bbox"][2] == pytest.approx(6.70, abs=1e-2)

    # Also verify CAPTION_ZONE_INTRUSION still fires for content & hud planes
    sc.remove(bad_hud)
    low_content = lk.ProseText("Too low").move_to(np.array([0.0, -3.2, 0.0]))
    sc.add(low_content)
    cap_violations = sc.verify_frame("caption_intrusion")
    assert [v["code"] for v in cap_violations] == ["CAPTION_ZONE_INTRUSION"]


def test_intra_plane_overlap_strict_and_exemptions_preserved() -> None:
    sc = lk.LectureScene()
    sc.setup()

    # Cross-plane stacking (content over hud, content over scrim, hud over diorama) is legal
    content_a = Rectangle(width=2.0, height=1.2).move_to(ORIGIN)
    content_a._ctl_name = "content_a"
    hud_a = Rectangle(width=2.0, height=1.2).move_to(ORIGIN)
    hud_a._ctl_plane = "hud"
    hud_a._ctl_name = "hud_a"
    scrim = Rectangle(width=16.0, height=9.0).move_to(ORIGIN)
    scrim._ctl_plane = "scrim"
    sc.add(scrim, content_a, hud_a)
    assert sc.verify_frame("cross_plane_ok") == []

    # Intra-plane content x content overlap fires MOBJECT_OVERLAP
    content_b = Rectangle(width=2.0, height=1.2).move_to(np.array([0.2, 0.0, 0.0]))
    content_b._ctl_name = "content_b"
    sc.add(content_b)
    v_content = sc.verify_frame("content_overlap")
    assert [v["code"] for v in v_content] == ["MOBJECT_OVERLAP"]
    assert v_content[0]["plane"] == "content"

    # _ctl_parent_card exemption silences overlap cleanly
    content_b._ctl_parent_card = content_a
    assert sc.verify_frame("parent_exempt") == []
    content_b._ctl_parent_card = None
    content_b._ctl_ignore_overlap = True
    assert sc.verify_frame("ignore_exempt") == []
    sc.remove(content_b)

    # Intra-plane hud x hud overlap fires MOBJECT_OVERLAP
    hud_b = Rectangle(width=2.0, height=1.2).move_to(np.array([0.1, 0.0, 0.0]))
    hud_b._ctl_plane = "hud"
    hud_b._ctl_name = "hud_b"
    sc.add(hud_b)
    v_hud = sc.verify_frame("hud_overlap")
    assert [v["code"] for v in v_hud] == ["MOBJECT_OVERLAP"]
    assert v_hud[0]["plane"] == "hud"


def test_anonymous_group_unwrap_in_multi_arg_fadein_and_preserves_named_subclasses(
    tmp_path: Path,
) -> None:
    scene_dir = _make_scene_workspace(tmp_path, "scene_02_fadein_group")

    # Unit checks on _iter_qa_mobjects
    c1 = Circle(radius=0.4).shift(LEFT * 3)
    c2 = Square(side_length=0.8).shift(RIGHT * 3)
    anon = Group(c1, c2)
    assert list(lk._iter_qa_mobjects([anon])) == [c1, c2]

    named_grp = Group(c1, c2)
    named_grp._ctl_name = "named_bundle"
    assert list(lk._iter_qa_mobjects([named_grp])) == [named_grp]

    planed_grp = Group(c1, c2)
    planed_grp._ctl_plane = "diorama"
    assert list(lk._iter_qa_mobjects([planed_grp])) == [planed_grp]

    vg = VGroup(c1, c2)
    assert list(lk._iter_qa_mobjects([vg])) == [vg]

    # Real Manim render with multi-arg FadeIn(a, b, c) + center card: 0 phantom overlap errors!
    qa_results: list[list[dict]] = []

    class _MultiFadeScene(lk.LectureScene):
        def construct(self) -> None:
            left_box = lk.GlassCard("Left", width=2.8).move_to(np.array([-4.4, 0.0, 0.0]))
            right_box = lk.GlassCard("Right", width=2.8).move_to(np.array([4.4, 0.0, 0.0]))
            mid_box = lk.GlassCard("Center", width=2.8).move_to(np.array([0.0, 0.0, 0.0]))
            self.play(FadeIn(left_box, right_box, run_time=0.2))
            self.add(mid_box)
            qa_results.append(self.verify_frame("after_multi_fadein"))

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
                "media_dir": str(tmp_path / "m_fade"),
            }
        ):
            _MultiFadeScene().render()
    finally:
        if old_env is None:
            os.environ.pop("CTL_SCENE_DIR", None)
        else:
            os.environ["CTL_SCENE_DIR"] = old_env

    assert qa_results == [[]], f"Phantom overlap from multi-arg FadeIn Group: {qa_results}"


def test_dual_image_budget_allows_6_layer_diorama_plus_card_and_caps_runaway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_dir = _make_scene_workspace(tmp_path, "scene_03_img_budget")
    _write_diorama_asset(scene_dir, "six_layer_world", num_layers=6)
    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))

    # Case 1: 6-layer ParallaxDiorama (1 asset, 6 raw images) + 1 card -> 2 assets <= 5, 7 raw <= 8 -> PASS
    sc = lk.LectureScene()
    sc.setup()
    diorama = sc.load_diorama("six_layer_world")
    card_png = _write_card_png(scene_dir / "assets" / "ref_card.png")
    c1 = lk.AnchorOverlayCard(card_png, zone=lk.RIGHT_ZONE)
    sc.add(diorama, c1)
    assert sc.verify_frame("diorama_plus_1_card") == []

    # Case 2: 6-layer diorama + 3 cards -> 4 assets <= 5, 9 raw > 8 -> IMAGE_BUDGET_EXCEEDED
    c2 = lk.AnchorOverlayCard(card_png, zone=None).scale(0.3).move_to(np.array([-4.5, 1.5, 0.0]))
    c3 = lk.AnchorOverlayCard(card_png, zone=None).scale(0.3).move_to(np.array([-4.5, -1.0, 0.0]))
    sc.add(c2, c3)
    v_raw = sc.verify_frame("raw_cap_exceeded")
    assert any(v["code"] == "IMAGE_BUDGET_EXCEEDED" and v["raw_image_count"] == 9 for v in v_raw)

    # Case 3: 6 distinct single-layer cards -> 6 assets > 5 (even though raw 6 <= 8) -> IMAGE_BUDGET_EXCEEDED
    sc2 = lk.LectureScene()
    sc2.setup()
    for idx in range(6):
        col = idx % 3
        row = idx // 3
        card = (
            lk.AnchorOverlayCard(card_png, zone=None)
            .scale(0.22)
            .move_to(np.array([-4.0 + col * 4.0, 1.2 - row * 2.4, 0.0]))
        )
        sc2.add(card)
    v_assets = sc2.verify_frame("asset_cap_exceeded")
    assert any(v["code"] == "IMAGE_BUDGET_EXCEEDED" and v["asset_count"] == 6 for v in v_assets)


# ---------------------------------------------------------------------------
# 2. HUD-Pinned HeaderBar, pin_to_hud(), swap_header() & hide_header()
# ---------------------------------------------------------------------------


def test_hud_pinned_header_bar_stays_inside_safe_frame_under_camera_push(tmp_path: Path) -> None:
    hdr_default = lk.HeaderBar("Pinned Default")
    assert hdr_default._ctl_plane == "hud"
    assert hdr_default._ctl_hud_pinned is True
    assert hdr_default.z_index == 50.0

    hdr_unpinned = lk.HeaderBar("Unpinned", hud_pinned=False)
    assert hdr_unpinned._ctl_plane == "hud"
    assert hdr_unpinned._ctl_hud_pinned is False

    scene_dir = _make_scene_workspace(tmp_path, "scene_04_hud_pin")
    checks: dict[str, object] = {}

    class _HudZoomScene(lk.LectureScene):
        def construct(self) -> None:
            h1 = self.swap_header(
                "Act 1 — World Setup", act_label="ACT 1", step_index=1, step_total=4, run_time=0.2
            )
            self.play(
                self.camera_push(
                    scale=0.60,
                    target=np.array([1.5, -0.5, 0.0]),
                    run_time=0.25,
                )
            )
            # Check HeaderBar stayed locked inside SAFE_FRAME in projected viewport coordinates!
            checks["zoom_violations"] = self.verify_frame("zoomed_hud")
            wbbox = lk._mobject_world_bbox(h1)
            assert wbbox is not None
            vbbox = lk._project_bbox_to_viewport(wbbox, self.camera.frame)
            checks["zoomed_vbbox"] = vbbox
            checks["h1_width_at_zoom"] = float(h1.width)

            # Swap header while still zoomed: old updater detached, new header auto-pinned!
            h2 = self.swap_header(
                "Act 2 — Zoomed Swap", act_label="ACT 2", step_index=2, step_total=4, run_time=0.2
            )
            checks["h1_updater_after_swap"] = getattr(h1, "_ctl_hud_updater", None)
            checks["h2_updater_after_swap"] = getattr(h2, "_ctl_hud_updater", None)
            checks["zoom_swap_violations"] = self.verify_frame("zoomed_after_swap")

            # Reset camera and verify h2 scales back to full canonical width
            self.play(self.camera_reset(run_time=0.2))
            checks["h2_width_after_reset"] = float(h2.width)
            checks["reset_violations"] = self.verify_frame("after_reset")

            # hide_header() cleanly returns FadeOut and removes active header
            hide_anim = self.hide_header(run_time=0.2)
            checks["hide_anim_is_animation"] = isinstance(hide_anim, Animation)
            assert hide_anim is not None
            self.play(hide_anim)
            checks["h2_in_mobjects_after_hide"] = h2 in self.mobjects
            checks["active_header_after_hide"] = self._active_header
            checks["second_hide_returns_none"] = self.hide_header() is None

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
                "media_dir": str(tmp_path / "m_hud"),
            }
        ):
            _HudZoomScene().render()
    finally:
        if old_env is None:
            os.environ.pop("CTL_SCENE_DIR", None)
        else:
            os.environ["CTL_SCENE_DIR"] = old_env

    assert checks["zoom_violations"] == []
    vx0, vy0, vx1, vy1 = checks["zoomed_vbbox"]  # type: ignore[misc]
    assert vx0 >= lk.SAFE_FRAME.x_min - 0.05
    assert vx1 <= lk.SAFE_FRAME.x_max + 0.05
    assert vy1 <= lk.SAFE_FRAME.y_max + 0.05
    assert vy0 >= lk.TOP_HEADER.y_min - 0.05
    assert float(checks["h1_width_at_zoom"]) == pytest.approx(12.80 * 0.60, rel=0.02)
    assert checks["h1_updater_after_swap"] is None
    assert checks["h2_updater_after_swap"] is not None
    assert checks["zoom_swap_violations"] == []
    assert float(checks["h2_width_after_reset"]) == pytest.approx(12.80, rel=0.02)
    assert checks["reset_violations"] == []
    assert checks["hide_anim_is_animation"] is True
    assert checks["h2_in_mobjects_after_hide"] is False
    assert checks["active_header_after_hide"] is None
    assert checks["second_hide_returns_none"] is True


def test_unpinned_header_clips_under_zoom_while_pinned_stays_safe() -> None:
    sc = lk.LectureScene()
    sc.setup()
    hdr = lk.HeaderBar("Unpinned Test", hud_pinned=False)
    sc.add(hdr)
    # Moderate zoom so header stays inside viewport vertically, but overflows x beyond 6.65
    sc.camera.frame.set(width=float(config.frame_width) * 0.85)
    violations = sc.verify_frame("unpinned_zoom")
    assert any(v["code"] == "EDGE_OVERFLOW" for v in violations)

    # Pinning the exact same header immediately brings it back inside SAFE_FRAME
    sc.pin_to_hud(hdr)
    assert sc.verify_frame("pinned_zoom") == []


# ---------------------------------------------------------------------------
# 3. Unboxed ParallaxDiorama & StageManager Continuity Helpers
# ---------------------------------------------------------------------------


def test_parallax_diorama_layers_calibration_drift_and_hud_callouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_dir = _make_scene_workspace(tmp_path, "scene_05_diorama")
    _write_diorama_asset(scene_dir, "arch_world", num_layers=6)
    _write_diorama_asset(scene_dir, "broken_world", num_layers=2, fallback_used=True)
    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))

    # Reject > 6 or 0 layers on direct ParallaxDiorama construction
    with pytest.raises(ValueError, match="1..6"):
        lk.ParallaxDiorama([])
    p0 = scene_dir / "assets" / "arch_world_layer_0.png"
    with pytest.raises(ValueError, match="1..6"):
        lk.ParallaxDiorama([p0] * 7)

    sc = lk.LectureScene()
    sc.setup()

    # Fallback returns deterministic GlassCard
    fb = sc.load_diorama("broken_world", fallback_title="Offline Fallback")
    assert isinstance(fb, lk.GlassCard)

    # Load 6-layer unboxed ParallaxDiorama
    diorama = sc.load_diorama("arch_world", overscan=1.06, scrim_color="#05080E")
    assert isinstance(diorama, lk.ParallaxDiorama)
    assert isinstance(diorama, Group)
    assert diorama._ctl_plane == "diorama"
    assert len(diorama.layers) == 6
    assert not hasattr(diorama, "border")
    assert not hasattr(diorama, "eyebrow_mob")
    assert not hasattr(diorama, "caption_mob")

    # Verify z-indices, planes, sizing (>= FULL_BLEED * overscan), and initial foreground opacity=0
    assert diorama.layers["layer_0"].z_index == 0.0
    assert diorama.layers["layer_0"]._ctl_plane == "diorama"
    assert diorama.layers["layer_0"].width >= lk.FULL_BLEED.width * 1.06 - 1e-3
    assert diorama.layers["layer_0"].height >= lk.FULL_BLEED.height * 1.06 - 1e-3
    assert diorama.scrim.z_index == 1.0
    assert diorama.scrim._ctl_plane == "scrim"
    assert diorama.scrim.get_fill_opacity() == 0.0
    for k in range(1, 6):
        lk_mob = diorama.layers[f"layer_{k}"]
        assert lk_mob.z_index == pytest.approx(2.0 + 0.5 * (k - 1))
        assert lk_mob._ctl_plane == "diorama"
        assert int(lk_mob.pixel_array[:, :, 3].max()) == 0

    # HUD callout on extreme corner anchor is clamped strictly inside SAFE_FRAME with z=5.0, plane='hud'
    callout = diorama.add_hud_callout(
        "corner_edge", "Clamped Edge Label", offset=np.array([4.0, -3.0, 0.0])
    )
    assert callout._ctl_plane == "hud"
    assert callout.z_index == 5.0
    cbbox = lk._mobject_world_bbox(callout)
    assert cbbox is not None
    assert cbbox[0] >= lk.SAFE_FRAME.x_min
    assert cbbox[2] <= lk.SAFE_FRAME.x_max
    assert cbbox[1] >= lk.SAFE_FRAME.y_min
    assert cbbox[3] <= lk.SAFE_FRAME.y_max

    # Calibrated parallax check: move camera to dx=+2.0, dy=+0.5, zoom scale=0.68
    base_callout_c = callout.get_center().copy()
    base_l1_w = float(diorama.layers["layer_1"].width)
    base_l2_w = float(diorama.layers["layer_2"].width)
    sc.camera.frame.set(width=float(config.frame_width) * 0.68).move_to(np.array([2.0, 0.5, 0.0]))
    diorama.update_parallax()
    callout.update(0)

    expected_delta = np.array([2.0, 0.5, 0.0])
    zoom_progress = 1.0 - 0.68

    # Registered layer_1 (-0.045 shift, +0.035 zoom)
    l1_c = diorama.layers["layer_1"].get_center()
    assert np.allclose(l1_c, lk.PARALLAX_REGISTERED_SHIFT * expected_delta, atol=1e-5)
    assert float(diorama.layers["layer_1"].width) == pytest.approx(
        base_l1_w * (1.0 + lk.PARALLAX_REGISTERED_ZOOM * zoom_progress), rel=1e-5
    )

    # Spatial layer_2 (-0.14 shift, +0.08 zoom)
    l2_c = diorama.layers["layer_2"].get_center()
    assert np.allclose(l2_c, lk.PARALLAX_SPATIAL_SHIFT * expected_delta, atol=1e-5)
    assert float(diorama.layers["layer_2"].width) == pytest.approx(
        base_l2_w * (1.0 + lk.PARALLAX_SPATIAL_ZOOM * zoom_progress), rel=1e-5
    )

    # HUD callout (-0.16 shift)
    assert np.allclose(
        callout.get_center() - base_callout_c,
        lk.PARALLAX_HUD_SHIFT * expected_delta,
        atol=1e-5,
    )

    # Unknown layer raises KeyError
    with pytest.raises(KeyError, match="layer_0"):
        diorama.reveal_layer("layer_99")

    # Micro-drift lifecycle tracking
    assert diorama._diorama_drift_active is False
    assert sc._diorama_drift_active is False
    diorama.start_micro_drift(amplitude_scale=0.03, period_s=12.0)
    assert diorama._diorama_drift_active is True
    assert sc._diorama_drift_active is True
    w_before = float(diorama.base_layer.width)
    diorama.update(3.0)
    assert float(diorama.base_layer.width) > w_before
    diorama.stop_micro_drift()
    assert diorama._diorama_drift_active is False
    assert sc._diorama_drift_active is False


def test_diorama_choreography_and_stage_continuity_smoke_render(tmp_path: Path) -> None:
    scene_dir = _make_scene_workspace(tmp_path, "scene_06_choreography")
    _write_diorama_asset(scene_dir, "duplex_world", num_layers=3)
    card_png = _write_card_png(scene_dir / "assets" / "panel_card.png")
    obs: dict[str, object] = {}

    class _CinemaChoreoScene(lk.LectureScene):
        def construct(self) -> None:
            d = self.load_diorama("duplex_world")
            assert isinstance(d, lk.ParallaxDiorama)
            self.add(d)

            # Concurrent dolly_to + reveal_layer must keep parallax live and finish opacity cleanly
            dolly = d.dolly_to("tower", scale=0.68, run_time=0.25)
            rev = d.reveal_layer(
                "layer_1", scrim_opacity=0.48, parallax_mode="registered", run_time=0.25
            )
            assert isinstance(dolly, Animation)
            assert isinstance(rev, AnimationGroup)
            self.play(dolly, rev)
            obs["scrim_after_reveal"] = float(d.scrim.get_fill_opacity())
            obs["l1_alpha_after_reveal"] = int(d.layers["layer_1"].pixel_array[:, :, 3].max())

            # pan_to + set_scrim
            pan = d.pan_to((0.40, 0.50), run_time=0.2)
            scrim_anim = d.set_scrim(0.20, run_time=0.2)
            assert isinstance(pan, Animation)
            assert isinstance(scrim_anim, Animation)
            self.play(pan, scrim_anim)
            obs["scrim_after_set"] = float(d.scrim.get_fill_opacity())
            self.play(self.camera_reset(run_time=0.2))

            # StageManager.dock(), rack_focus(), handoff()
            eq1 = lk.Formula(r"\kappa = \frac{P_o - P_e}{1 - P_e}")
            self.stage.register("eq", eq1)
            self.add(eq1)
            dock_anim = self.stage.dock("eq", zone=lk.EQUATION_DOCK, scale=0.58, run_time=0.2)
            assert isinstance(dock_anim, Animation)
            self.play(dock_anim)
            obs["eq_dock_y"] = float(eq1.get_center()[1])

            rf_anim = self.stage.rack_focus("eq", scrim_opacity=0.52, run_time=0.2)
            assert isinstance(rf_anim, AnimationGroup)
            self.play(rf_anim)
            scrim_mob = self.stage._rack_focus_scrim
            assert scrim_mob is not None
            obs["rack_scrim_plane"] = scrim_mob._ctl_plane
            obs["rack_scrim_opacity"] = float(scrim_mob.get_fill_opacity())
            obs["eq_above_scrim"] = eq1.z_index > scrim_mob.z_index
            obs["verify_after_rack"] = self.verify_frame("after_rack_focus")

            # handoff: vector morph, vector match, and raster-safe FadeTransform
            eq2 = lk.Formula(r"\kappa = 0.85").move_to(lk.EQUATION_DOCK.center)
            h_morph = self.stage.handoff("eq", eq2, style="morph", run_time=0.2)
            obs["handoff_morph_type"] = type(h_morph)
            self.play(h_morph)
            obs["registry_after_morph_is_eq2"] = self.stage._registry["eq"] is eq2

            eq3 = lk.Formula(r"\kappa = 0.94").move_to(lk.EQUATION_DOCK.center)
            h_match = self.stage.handoff("eq", eq3, style="match", run_time=0.2)
            obs["handoff_match_type"] = type(h_match)
            self.play(h_match)

            # Raster handoff automatically falls back to FadeTransform (never crashes Manim)
            img_a = lk.AnchorOverlayCard(card_png, zone=lk.LEFT_ZONE)
            img_b = lk.AnchorOverlayCard(card_png, zone=lk.LEFT_ZONE)
            self.stage.register("panel", img_a)
            self.add(img_a)
            h_raster = self.stage.handoff("panel", img_b, style="morph", run_time=0.2)
            obs["handoff_raster_type"] = type(h_raster)
            self.play(h_raster)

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
                "media_dir": str(tmp_path / "m_choreo"),
            }
        ):
            _CinemaChoreoScene().render()
    finally:
        if old_env is None:
            os.environ.pop("CTL_SCENE_DIR", None)
        else:
            os.environ["CTL_SCENE_DIR"] = old_env

    assert float(obs["scrim_after_reveal"]) == pytest.approx(0.48, abs=0.02)
    assert int(obs["l1_alpha_after_reveal"]) >= 185
    assert float(obs["scrim_after_set"]) == pytest.approx(0.20, abs=0.02)
    assert float(obs["eq_dock_y"]) == pytest.approx(float(lk.EQUATION_DOCK.center[1]), abs=0.05)
    assert obs["rack_scrim_plane"] == "scrim"
    assert float(obs["rack_scrim_opacity"]) == pytest.approx(0.52, abs=0.02)
    assert obs["eq_above_scrim"] is True
    assert obs["verify_after_rack"] == []
    assert obs["handoff_morph_type"] is ReplacementTransform
    assert obs["registry_after_morph_is_eq2"] is True
    assert obs["handoff_match_type"] is TransformMatchingShapes
    assert obs["handoff_raster_type"] is FadeTransform


# ---------------------------------------------------------------------------
# 4. FULL_BLEED & bezel=False in mount_video_slot()
# ---------------------------------------------------------------------------


def test_mount_video_slot_full_bleed_and_bezel_false_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert lk.FULL_BLEED == lk.SafeZone("FULL_BLEED", -7.1111, 7.1111, -4.00, 4.00)

    scene_id = "scene_07_stinger_fullbleed"
    scene_dir = _make_scene_workspace(tmp_path, scene_id)
    assets_dir = scene_dir / "assets"
    Image.new("RGBA", (1920, 1080), (6, 9, 15, 255)).save(assets_dir / "act1_stinger_v2.png")
    (assets_dir / "act1_stinger_v2.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    (assets_dir / "act1_stinger_v2.anchors.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "asset_id": "act1_stinger_v2",
                "producer": "html_motion",
                "spec_hash": "sha256:" + "e" * 64,
                "canvas_px": {
                    "width": 1920,
                    "height": 1080,
                    "dpr": 1,
                    "physical_width": 1920,
                    "physical_height": 1080,
                },
                "anchors": {},
                "routes": {},
                "mp4_path": f"04_scenes/{scene_id}/assets/act1_stinger_v2.mp4",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))

    # Draft mode + FULL_BLEED (default bezel=None -> auto bezel=False)
    monkeypatch.setenv("CTL_RENDER_QUALITY", "draft")
    with tempconfig({"frame_rate": 15, "pixel_width": 854, "pixel_height": 480}):
        sc_draft = lk.LectureScene()
        sc_draft.setup()
        slot_draft = sc_draft.mount_video_slot(
            "act1_stinger_v2",
            zone=lk.FULL_BLEED,
            duration_s=2.5,
            start_s=0.0,
            eyebrow="IGNORED",
            caption="IGNORED",
        )
        assert isinstance(slot_draft, Group)
        assert not isinstance(slot_draft, lk.EditorialFrame)
        assert len(slot_draft.submobjects) == 1
        assert isinstance(slot_draft.card, lk.AnchorOverlayCard)
        assert slot_draft.bg is None and slot_draft.border is None
        assert slot_draft.eyebrow_mob is None and slot_draft.caption_mob is None
        assert slot_draft._ctl_plane == "diorama"
        sc_draft.add(slot_draft)
        assert sc_draft.verify_frame("full_bleed_draft") == []

    # Final mode + FULL_BLEED (bezel=False) AND MAIN_STAGE (bezel=False)
    monkeypatch.setenv("CTL_RENDER_QUALITY", "final")
    with tempconfig({"frame_rate": 30, "pixel_width": 1920, "pixel_height": 1080}):
        sc_final = lk.LectureScene()
        sc_final.setup()
        slot_fb = sc_final.mount_video_slot(
            "act1_stinger_v2",
            zone=lk.FULL_BLEED,
            duration_s=3.0,
            start_s=0.0,
            bezel=False,
        )
        assert len(slot_fb.submobjects) == 1
        assert slot_fb.bg is None and slot_fb.border is None and slot_fb.glow is None
        assert slot_fb.sheen is None and slot_fb.eyebrow_mob is None and slot_fb.caption_mob is None
        assert slot_fb._ctl_plane == "diorama"
        sc_final.add(slot_fb)
        assert sc_final.verify_frame("full_bleed_final") == []

        slot_ms_nobezel = sc_final.mount_video_slot(
            "act1_stinger_v2",
            zone=lk.MAIN_STAGE,
            duration_s=2.0,
            start_s=4.0,
            bezel=False,
            register_as="stinger_ms",
        )
        assert len(slot_ms_nobezel.submobjects) == 1
        assert slot_ms_nobezel.border is None
        sc_final.tear_down()

    ov_manifest = VideoOverlayManifest.model_validate_json(
        (scene_dir / "video_overlays.json").read_text(encoding="utf-8")
    )
    assert len(ov_manifest.overlays) == 2
    ov_fb, ov_ms = ov_manifest.overlays
    assert ov_fb.rect_px == (0, 0, 1920, 1080)
    assert ov_fb.corner_radius_px == 0
    assert ov_ms.corner_radius_px == 0
    assert ov_ms.rect_px[2] < 1920 and ov_ms.rect_px[3] < 1080


# ---------------------------------------------------------------------------
# 5. AudioTimeline words[] Sync, Impact-Apex SFX & __all__ Exports
# ---------------------------------------------------------------------------


def test_audio_timeline_word_sync_normalization_occurrences_and_misses() -> None:
    manifest = {
        "schema_version": "1.0",
        "scene_id": "scene_01_word_sync",
        "fps": 30,
        "sample_rate": 24000,
        "total_frames": 300,
        "total_scene_duration_s": 10.0,
        "beats": [
            {
                "beat_id": "s01_b01",
                "tts_chunk_id": "s01_chunk_01",
                "audio_file": "03_audio/scene_01_word_sync/c1.wav",
                "timeline_start_s": 0.0,
                "speech_start_s": 0.0,
                "speech_end_s": 4.5,
                "visual_hold_s": 0.5,
                "timeline_end_s": 5.0,
                "spoken_text": "Rent is $2,400/month and Observed agreement beats chance agreement.",
                "caption_text": "Rent is $2,400/month and observed agreement beats chance agreement.",
                "cues": {"c1": 1.0},
                "words": [
                    {"word": "Rent", "start_s": 0.10, "end_s": 0.30},
                    {"word": "is", "start_s": 0.30, "end_s": 0.45},
                    {"word": "$2,400/month,", "start_s": 0.50, "end_s": 1.10},
                    {"word": "and", "start_s": 1.15, "end_s": 1.30},
                    {"word": "Observed.", "start_s": 1.40, "end_s": 1.80},
                    {"word": "agreement", "start_s": 1.85, "end_s": 2.30},
                    {"word": "beats", "start_s": 2.35, "end_s": 2.60},
                    {"word": "chance", "start_s": 2.65, "end_s": 3.00},
                    {"word": "agreement.", "start_s": 3.05, "end_s": 3.50},
                ],
            },
            {
                "beat_id": "s01_b02",
                "tts_chunk_id": "s01_chunk_01",
                "audio_file": "03_audio/scene_01_word_sync/c1.wav",
                "timeline_start_s": 5.0,
                "speech_start_s": 5.0,
                "speech_end_s": 9.0,
                "visual_hold_s": 1.0,
                "timeline_end_s": 10.0,
                "spoken_text": "Cohen's observed value is 0.85.",
                "caption_text": "Cohen's observed value is 0.85.",
                "cues": {},
                "words": [
                    {"word": "Cohen's", "start_s": 5.20, "end_s": 5.60},
                    {"word": "observed", "start_s": 5.65, "end_s": 6.10},
                    {"word": "value", "start_s": 6.15, "end_s": 6.50},
                    {"word": "is", "start_s": 6.55, "end_s": 6.70},
                    {"word": "0.85.", "start_s": 6.80, "end_s": 7.30},
                ],
            },
        ],
    }

    tl = lk.AudioTimeline(None, manifest, fps=30)
    assert len(tl._beat_words["s01_b01"]) == 9
    assert len(tl._all_words) >= 14

    # Full-scene search when no beat is active
    assert tl.word_time("$2,400/month") == pytest.approx(tl.snap(0.50))
    assert tl.word_time("$2,400/month", edge="end") == pytest.approx(tl.snap(1.10))
    assert tl.word_time("observed") == pytest.approx(tl.snap(1.40))
    assert tl.word_time("observed", occurrence=2) == pytest.approx(tl.snap(5.65))
    assert tl.word_time("chance agreement", edge="start") == pytest.approx(tl.snap(2.65))
    assert tl.word_time("chance agreement", edge="end") == pytest.approx(tl.snap(3.50))
    assert tl.word_time("Cohen's observed", beat_id="s01_b02") == pytest.approx(tl.snap(5.20))
    assert tl.word_time("0.85", beat_id="s01_b02") == pytest.approx(tl.snap(6.80))

    # Active beat scoping + wait_until_word advance & late-miss logging
    tl.begin_beat("s01_b01")
    assert tl.word_time("agreement", occurrence=1) == pytest.approx(tl.snap(1.85))
    assert tl.word_time("agreement", occurrence=2) == pytest.approx(tl.snap(3.05))

    waited = tl.wait_until_word("$2,400/month", offset_s=0.10)
    assert waited == pytest.approx(tl.snap(0.60))
    assert tl.now() == pytest.approx(tl.snap(0.60))

    # Move past "observed" (1.40s) and verify cue_misses records it cleanly
    tl._virtual_time = 2.0
    late_wait = tl.wait_until_word("observed")
    assert late_wait == 0.0
    tl.finish_beat("s01_b01")

    offsets = ActualBeatOffsets.model_validate(tl.to_actual_beat_offsets_dict())
    assert len(offsets.beats[0].cue_misses) == 1
    assert offsets.beats[0].cue_misses[0]["cue_id"] == "word:observed"

    # Unknown phrase raises KeyError with closest token suggestion
    with pytest.raises(KeyError, match=r"Closest tokens.*observed"):
        tl.word_time("obsreved", beat_id="s01_b02")


def test_sfx_apex_alignment_lead_in_impact_and_refractory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_id = "scene_08_sfx_apex"
    scene_dir = _make_scene_workspace(tmp_path, scene_id)
    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))

    with tempconfig({"frame_rate": 30, "pixel_width": 1920, "pixel_height": 1080}):
        sc = lk.LectureScene()
        sc.setup()

        # Swell cue at t=0.02s with align='apex' applies -0.08s lead-in, clamped >= 0.0 -> frame 0
        sc.renderer.time = 0.02
        assert sc.sfx("whoosh_in", align="apex") is True
        assert sc._sfx_events[-1]["frame"] == 0

        # Swell cue at t=2.0s with align='apex' -> 1.92s (frame 58)
        sc.renderer.time = 2.0
        assert sc.sfx("bloom_formula", align="apex") is True
        assert sc._sfx_events[-1]["frame"] == round(1.92 * 30)

        # Impact cue at t=3.0s with anim_run_time=0.8 -> 3.0 + 0.4 = 3.4s (frame 102)
        sc.renderer.time = 3.0
        assert sc.sfx("lock_click", align="apex", anim_run_time=0.8) is True
        assert sc._sfx_events[-1]["frame"] == round(3.4 * 30)

        # Within 450ms refractory after 3.4s -> non-priority cue suppressed!
        sc.renderer.time = 3.5
        assert sc.sfx("pop_reveal", align="apex", anim_run_time=0.4) is False  # 3.7s - 3.4s = 0.3s

        # Priority impact cue thud_alert bypasses refractory and lands at +0.5 * 0.6 = 3.8s
        assert sc.sfx("thud_alert", align="apex", anim_run_time=0.6) is True
        assert sc._sfx_events[-1]["frame"] == round(3.8 * 30)

        # Default align='start' ignores anim_run_time (100% backward compatible)
        sc.renderer.time = 4.5
        assert sc.sfx("tick_soft", align="start", anim_run_time=0.8) is True
        assert sc._sfx_events[-1]["frame"] == round(4.5 * 30)

        # Invalid align rejected
        with pytest.raises(ValueError, match="Unknown SFX align"):
            sc.sfx("tick_soft", align="invalid")  # type: ignore[arg-type]

        sc.tear_down()

    sfx_manifest = SfxEventManifest.model_validate_json(
        (scene_dir / "sfx_events.json").read_text(encoding="utf-8")
    )
    assert [e.cue_name for e in sfx_manifest.events] == [
        "whoosh_in",
        "bloom_formula",
        "lock_click",
        "thud_alert",
        "tick_soft",
    ]


def test_v5_public_symbols_exported_in_all() -> None:
    required = {
        "CTL_PLANES",
        "FULL_BLEED",
        "PARALLAX_REGISTERED_SHIFT",
        "PARALLAX_REGISTERED_ZOOM",
        "PARALLAX_SPATIAL_SHIFT",
        "PARALLAX_SPATIAL_ZOOM",
        "PARALLAX_HUD_SHIFT",
        "SCRIM_BG",
        "SFX_SWELL_LEAD_S",
        "ParallaxDiorama",
    }
    missing = required - set(lk.__all__)
    assert not missing, f"Missing V5 exports in lecture_kit.__all__: {sorted(missing)}"
    for sym in required:
        assert hasattr(lk, sym)


def test_parallax_diorama_deepcopy_and_fast_simd_blit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression guard: bound ParallaxDiorama survives FadeIn/copy() and renders via SIMD fast blit."""
    scene_dir = _make_scene_workspace(tmp_path, "scene_09_deepcopy_blit")
    _write_diorama_asset(scene_dir, "hero_plate", num_layers=2)
    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))

    with tempconfig({"frame_rate": 15, "pixel_width": 320, "pixel_height": 180}):
        sc = lk.LectureScene()
        sc.setup()
        assert getattr(sc.camera, "_ctl_fast_img_installed", False) is True

        diorama = sc.load_diorama("hero_plate", overscan=1.06)
        assert isinstance(diorama, lk.ParallaxDiorama)
        assert diorama.scene is sc
        # Static-background cache preservation: no permanent updater on stationary diorama
        assert len(diorama.updaters) == 0

        # Manim FadeIn / FadeOut calls mobject.copy() -> copy.deepcopy(); must not crash on scene locks
        cloned = diorama.copy()
        assert isinstance(cloned, lk.ParallaxDiorama)
        assert cloned.scene is sc
        assert cloned._hud_callouts == []

        # Exercise fast axis-aligned blit + 1-slot cache hit + zero-alpha layer_1 short-circuit
        sc.add(diorama)
        sc.camera.reset()
        sc.camera.capture_mobjects(sc.mobjects)
        assert getattr(diorama.base_layer, "_ctl_blit_cache", None) is not None
        assert (
            getattr(diorama.layers["layer_1"], "_ctl_blit_cache", None) is None
        )  # 0-alpha skipped!

        # Second capture hits 1-slot blit cache cleanly
        first_img_id = id(diorama.base_layer._ctl_blit_cache[1])
        sc.camera.reset()
        sc.camera.capture_mobjects(sc.mobjects)
        assert id(diorama.base_layer._ctl_blit_cache[1]) == first_img_id
        sc.tear_down()
