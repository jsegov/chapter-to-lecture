"""TeX-free tests for ``Formula``, all 10 ``Safe*`` wrappers, ``AnchorOverlayCard``, and ``AudioTimeline``."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
from manim import DEGREES, LEFT, RIGHT, UP, FadeTransform, Group, config
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import lecture_kit as lk
from schemas import ActualBeatOffsets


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
    assert shutil.which("latex") is None
    assert shutil.which("pdflatex") is None
    yield
    config.media_dir = old_media


# ---------------------------------------------------------------------------
# Formula + tex2typst + morph_formula + DARK_INK
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "latex_expr",
    [
        r"\kappa = \frac{P_o - P_e}{1 - P_e}",
        r"\kappa_w = 1 - \frac{\sum_{i,j} w_{ij} O_{ij}}{\sum_{i,j} w_{ij} E_{ij}}",
        r"\alpha = 1 - \frac{D_o}{D_e}",
        r"\begin{bmatrix} 75 & 10 \\ 5 & 10 \end{bmatrix}",
    ],
)
def test_formula_chapter4_equations_compile_tex_free(latex_expr: str) -> None:
    eq = lk.Formula(latex_expr)
    assert len(eq.submobjects) > 0
    assert eq.width > 0
    assert eq.height > 0


def test_formula_labeled_groups_select_and_color_map() -> None:
    eq = lk.Formula(
        r"{{ \kappa : k }} = \frac{{{ P_o - P_e : num }}}{{{ 1 - P_e : den }}}",
        color_map={"k": lk._C.YELLOW, "num": lk._C.BLUE, "den": lk._C.TEAL},
    )
    assert len(eq.select("k")) >= 1
    assert len(eq.select("num")) >= 1
    assert len(eq.select("den")) >= 1
    eq.select("num").set_color(lk._C.GREEN)


def test_morph_formula_with_key_map() -> None:
    eq1 = lk.Formula(r"{{ \kappa : k }} = \frac{{{ P_o - P_e : num }}}{{{ 1 - P_e : den }}}")
    eq2 = lk.Formula(r"{{ \kappa : k }} = \frac{{{ 0.85 - 0.71 : vals }}}{{{ 1 - 0.71 : den }}}")
    anim = lk.morph_formula(eq1, eq2, key_map={"num": "vals"})
    assert anim is not None
    assert len(anim.animations) >= 2


def test_typst_dark_ink_auto_guard() -> None:
    prose = lk.SafeTypstProse(
        '#text(fill: black)[PASS] and #text(fill: rgb("#000000"))[OK]',
        color="#000000",
    )
    assert len(prose.submobjects) > 0
    colors = {str(s.color).lower() for s in prose.submobjects}
    assert "#010101" in colors
    assert "#ffffff" not in colors


# ---------------------------------------------------------------------------
# All 10 Safe* Wrappers Instantiate Zero-TeX
# ---------------------------------------------------------------------------


def test_all_ten_safe_wrappers_instantiate_without_latex() -> None:
    dec = lk.SafeDecimal(0.85, num_decimal_places=2, unit=" %")
    dec.set_value(0.91)
    assert abs(dec.get_value() - 0.91) < 1e-6

    iv = lk.SafeInteger(75, unit=" traces")
    assert iv.get_value() == 75

    nl = lk.SafeNumberLine(x_range=[-0.2, 1.0, 0.2], length=9.0, include_numbers=True)
    band = nl.add_band(0.6, 0.8, lk._C.GREEN, label="Substantial")
    assert len(band) == 2

    ax = lk.SafeAxes(x_range=[0, 1, 0.25], y_range=[0, 1, 0.25], x_length=6.0, y_length=3.5)
    curve = ax.plot(lambda x: x * x, color=lk._C.BLUE)
    xl = ax.get_x_axis_label("Skew")
    yl = ax.get_y_axis_label(r"\kappa", is_math=True)
    gl = ax.get_graph_label(curve, label="f(x)")
    tl = ax.get_T_label(0.5, curve, label="0.5")
    assert all(m.width > 0 for m in (xl, yl, gl, tl))

    var = lk.SafeVariable(0.48, r"\kappa", num_decimal_places=2)
    var.tracker.set_value(0.82)
    var.value.set_value(var.tracker.get_value())
    assert abs(var.value.get_value() - 0.82) < 1e-6

    mat = lk.SafeMatrix([[75, 10], [5, 10]])
    assert mat.get_entry(0, 0).width > 0
    assert mat.cell_rect(1, 1).width > 0

    bl = lk.SafeBraceLabel(mat, "Confusion Matrix")
    assert bl.brace.width > 0 and bl.label.width > 0

    bc = lk.SafeBarChart([0.85, 0.71, 0.48], bar_names=["Po", "Pe", "k"], y_range=[0, 1, 0.2])
    bar_lbls = bc.get_bar_labels()
    assert len(bc.bars) == 3 and len(bar_lbls) == 3

    ss = lk.SafeSampleSpace(height=3.5, width=3.5)
    ss.add_title("Chance Agreement")
    ss.divide_horizontally([0.8, 0.2], colors=[lk._C.BLUE, lk._C.RED])
    braces = ss.get_side_braces_and_labels(["Pass", "Fail"])
    ss.add_braces_and_labels()
    assert len(braces) == 2

    title = lk.SafeTitle("Skewed-Label Trap")
    bullets = lk.SafeBullets("First point", "Second point")
    dot = lk.SafeLabeledDot("A")
    graph = lk.SafeGraph(["A", "B", "C"], [("A", "B"), ("B", "C")])
    assert all(m.width > 0 for m in (title, bullets, dot, graph))


# ---------------------------------------------------------------------------
# AnchorOverlayCard Exact 4-Corner Affine Projection & LANCZOS Guard
# ---------------------------------------------------------------------------


def test_anchor_overlay_card_affine_projection_and_lanczos_guard(tmp_path: Path) -> None:
    png_path = tmp_path / "demo_card.png"
    anc_path = tmp_path / "demo_card.anchors.json"
    Image.new("RGBA", (1200, 600), (13, 17, 23, 255)).save(png_path)
    anc_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "asset_id": "demo_card",
                "producer": "html_card",
                "spec_hash": "sha256:" + "1" * 64,
                "canvas_px": {
                    "width": 400,
                    "height": 200,
                    "dpr": 3,
                    "physical_width": 1200,
                    "physical_height": 600,
                },
                "anchors": {
                    "box_a": {"x": 0.2, "y": 0.25, "w": 0.3, "h": 0.4},
                },
                "routes": {
                    "loop_back_fail": [[0.1, 0.2], [0.8, 0.2], [0.8, 0.9]],
                },
            }
        ),
        encoding="utf-8",
    )

    card = lk.AnchorOverlayCard(png_path, anc_path, zone=lk.MAIN_STAGE)

    # Runtime LANCZOS ban
    with pytest.raises(ValueError, match="LANCZOS"):
        card.set_resampling_algorithm("lanczos")
    with pytest.raises(ValueError, match="LANCZOS"):
        card.set_resampling_algorithm("antialias")
    with pytest.raises(ValueError, match="LANCZOS"):
        card.set_resampling_algorithm(Image.Resampling.LANCZOS)

    # Verify exact 4-corner affine math across scale, shift, to_edge, and rotation
    for transform_fn in (
        lambda c: c.scale(0.65),
        lambda c: c.shift(LEFT * 2.0 + UP * 0.5),
        lambda c: c.to_edge(RIGHT),
        lambda c: c.rotate(15 * DEGREES),
    ):
        transform_fn(card)
        p_ul, p_ur, p_dl, p_dr = card.points[0], card.points[1], card.points[2], card.points[3]
        assert np.linalg.norm(card.point_at(0.0, 0.0) - p_ul) < 1e-6
        assert np.linalg.norm(card.point_at(1.0, 0.0) - p_ur) < 1e-6
        assert np.linalg.norm(card.point_at(0.0, 1.0) - p_dl) < 1e-6
        assert np.linalg.norm(card.point_at(1.0, 1.0) - p_dr) < 1e-6

        rect = card.anchor_rect("box_a", buff=0.0)
        expected_center = card.point_at(0.2 + 0.15, 0.25 + 0.20)
        assert np.linalg.norm(rect.get_center() - expected_center) < 1e-6

        spot = card.spotlight("box_a")
        assert len(spot) >= 2
        assert getattr(spot, "_ctl_is_dim_mask", False) is True

        route = card.route_mobject("loop_back_fail")
        assert np.linalg.norm(route.get_start() - card.point_at(0.1, 0.2)) < 1e-6
        assert np.linalg.norm(route.get_end() - card.point_at(0.8, 0.9)) < 1e-6

    # Grouping and swap safety
    grp = lk.card_group(card, lk.ProseText("label"))
    assert isinstance(grp, Group)
    card2 = lk.AnchorOverlayCard(png_path, anc_path, zone=lk.MAIN_STAGE)
    swap = lk.swap_cards(card, card2)
    assert isinstance(swap, FadeTransform)


# ---------------------------------------------------------------------------
# SafeZone, fit_in_zone() & AudioTimeline Quantization
# ---------------------------------------------------------------------------


def test_fit_in_zone_legibility_floor() -> None:
    tiny_zone = lk.SafeZone("TINY", -0.4, 0.4, -0.15, 0.15)
    txt = lk.ProseText("A very long sentence that shrinks below floor", font_size=36)
    with pytest.raises(lk.LayoutLegibilityError):
        lk.fit_in_zone(txt, tiny_zone, buff=0.02, min_height_floor=0.22, strict=True)


def test_audio_timeline_quantization_and_overrun_ledger() -> None:
    manifest = {
        "schema_version": "1.0",
        "scene_id": "scene_03_skewed_trap_kappa",
        "fps": 30,
        "sample_rate": 24000,
        "total_frames": 180,
        "total_scene_duration_s": 6.0,
        "beats": [
            {
                "beat_id": "s03_b01",
                "tts_chunk_id": "s03_chunk_01",
                "audio_file": "03_audio/scene_03_skewed_trap_kappa/abc.wav",
                "timeline_start_s": 0.0,
                "speech_start_s": 0.0,
                "speech_end_s": 4.5,
                "visual_hold_s": 1.5,
                "timeline_end_s": 6.0,
                "spoken_text": "hello",
                "caption_text": "hello",
                "cues": {"c1": 1.0, "c2": 3.0},
            }
        ],
    }

    # Draft 15 fps quantization
    tl_draft = lk.AudioTimeline(None, manifest, fps=15)
    assert abs(tl_draft.snap(1.03) - round(1.03 * 15) / 15) < 1e-9

    # Final 30 fps quantization + cue miss + overrun detection
    tl = lk.AudioTimeline(None, manifest, fps=30)
    tl.begin_beat("s03_b01")
    assert abs(tl.span("c1", "c2") - 2.0) < 1e-6
    tl.wait_until("c1")
    # Simulate running past c2 and beyond beat end
    tl._virtual_time = 6.5
    tl.wait_until("c2")
    tl.finish_beat("s03_b01")

    payload = tl.to_actual_beat_offsets_dict()
    validated = ActualBeatOffsets.model_validate(payload)
    assert validated.fps == 30
    assert validated.has_overrun is True
    assert validated.max_overrun_s >= 0.49
    assert len(validated.beats[0].cue_misses) == 1
    assert validated.beats[0].cue_misses[0]["cue_id"] == "c2"


def test_zoomed_card_verify_frame_and_caption_safe_zoom(tmp_path: Path) -> None:
    png_path = tmp_path / "zoom_card.png"
    anc_path = tmp_path / "zoom_card.anchors.json"
    Image.new("RGBA", (1400, 900), (13, 17, 23, 255)).save(png_path)
    anc_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "asset_id": "zoom_card",
                "producer": "d2_diagram",
                "spec_hash": "sha256:" + "2" * 64,
                "canvas_px": {
                    "width": 700,
                    "height": 450,
                    "dpr": 2,
                    "physical_width": 1400,
                    "physical_height": 900,
                },
                "anchors": {
                    "top_lane": {"x": 0.05, "y": 0.10, "w": 0.55, "h": 0.22},
                },
                "routes": {},
            }
        ),
        encoding="utf-8",
    )

    scene = lk.LectureScene()
    scene.setup()
    card = lk.AnchorOverlayCard(png_path, anc_path, zone=lk.MAIN_STAGE)
    offscreen_lbl = lk.ProseText("Far Above").move_to(np.array([0.0, 5.0, 0.0]))
    scene.add(card, offscreen_lbl)

    # Zoom camera frame tightly onto top_lane (simulating MovingCameraScene zoom)
    zoom_anim = card.camera_zoom_to("top_lane", scene.camera.frame, pad_factor=1.2).build()
    target_frame = zoom_anim.target_mobject
    assert target_frame.width < config.frame_width
    # Camera center shifted slightly below anchor center so anchor stays above caption band
    anchor_center = card.point_at(0.05 + 0.275, 0.10 + 0.11)
    assert target_frame.get_center()[1] < anchor_center[1]

    scene.camera.frame.set(width=target_frame.width).move_to(target_frame.get_center())
    violations = scene.verify_frame("zoomed_check")
    assert violations == [], f"Unexpected violations during zoomed AnchorOverlayCard: {violations}"


# ---------------------------------------------------------------------------
# v1.0.0 Slice A Regressions: P0-1, P0-2, P1-1, P1-4
# ---------------------------------------------------------------------------


def test_formula_eleven_labeled_groups_and_color_map_g10() -> None:
    """P0-1: >= 11 labeled groups must not corrupt CTLGRP10 via CTLGRP1 prefix match."""
    latex_expr = " + ".join(rf"{{{{ x_{i} : g{i} }}}}" for i in range(11)) + r" + \frac{1}{2}"
    typst_out = lk.translate_formula_to_typst(latex_expr)
    assert "CTLGRP" not in typst_out
    assert "g1 }}0" not in typst_out
    assert ": g10 }}" in typst_out

    plain_expr = " + ".join(f"{{{{ x_{i} : g{i} }}}}" for i in range(12))
    plain_typst = lk.translate_formula_to_typst(plain_expr)
    assert "CTLGRP" not in plain_typst
    assert ": g10 }}" in plain_typst
    assert ": g11 }}" in plain_typst

    eq = lk.Formula(
        latex_expr,
        color_map={"g1": lk._C.BLUE, "g10": lk._C.YELLOW},
    )
    assert len(eq.select("g1")) >= 1
    assert len(eq.select("g10")) >= 1
    g10_colors = {str(m.color).lower() for m in eq.select("g10")}
    assert lk._C.YELLOW.lower() in g10_colors


def test_morph_formula_zero_ghosting_during_mid_animation_frames() -> None:
    """P0-2: _FormulaMorphGroup must remove eq1 at animation start so it never ghosts."""
    from manim import Scene, tempconfig

    mid_frame_eq1_present: list[bool] = []
    mid_frame_mobject_counts: list[int] = []

    class _MorphProbeScene(Scene):
        def construct(self) -> None:
            self.eq1 = lk.Formula(r"{{ \kappa : k }} = {{ P_o - P_e : num }}")
            self.eq2 = lk.Formula(r"{{ \kappa : k }} = {{ 0.85 - 0.71 : vals }}")
            self.add(self.eq1)
            assert self.eq1 in self.mobjects
            self.play(lk.morph_formula(self.eq1, self.eq2, key_map={"num": "vals"}, run_time=0.4))
            assert self.eq1 not in self.mobjects
            assert self.eq2 in self.mobjects

        def update_to_time(self, t: float) -> None:
            super().update_to_time(t)
            if hasattr(self, "eq1"):
                mid_frame_eq1_present.append(self.eq1 in self.mobjects)
                mid_frame_mobject_counts.append(len(self.mobjects))

    with tempconfig(
        {
            "write_to_movie": False,
            "disable_caching": True,
            "frame_rate": 15,
            "pixel_height": 180,
            "pixel_width": 320,
        }
    ):
        probe = _MorphProbeScene()
        probe.render()

    assert len(mid_frame_eq1_present) >= 4
    assert not any(mid_frame_eq1_present), (
        f"eq1 ghosted in scene.mobjects during morph_formula frames: {mid_frame_eq1_present}"
    )
    assert all(c > 0 for c in mid_frame_mobject_counts)


def test_anchor_overlay_card_trace_route_arc_length_lock_and_lifecycle(tmp_path: Path) -> None:
    """P1-1: AnchorOverlayCard.trace_route locks dot to tip (0.000 error) and introduces both."""
    from manim import Scene, tempconfig

    png_path = tmp_path / "l_route_card.png"
    anc_path = tmp_path / "l_route_card.anchors.json"
    # Square 1000x1000 card so normalized u/v increments map 1:1 to world x/y distances
    Image.new("RGBA", (1000, 1000), (13, 17, 23, 255)).save(png_path)
    anc_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "asset_id": "l_route_card",
                "producer": "d2_diagram",
                "spec_hash": "sha256:" + "3" * 64,
                "canvas_px": {
                    "width": 500,
                    "height": 500,
                    "dpr": 2,
                    "physical_width": 1000,
                    "physical_height": 1000,
                },
                "anchors": {},
                "routes": {
                    # Unequal 1:5 orthogonal L-route with duplicate start vertex to test dedup
                    "unequal_l": [[0.1, 0.1], [0.1, 0.1], [0.2, 0.1], [0.2, 0.6]],
                    "degenerate": [[0.5, 0.5], [0.5, 0.5]],
                },
            }
        ),
        encoding="utf-8",
    )

    card = lk.AnchorOverlayCard(png_path, anc_path, zone=lk.MAIN_STAGE)
    with pytest.raises(KeyError, match="Unknown route"):
        card.trace_route("missing_edge")
    with pytest.raises(ValueError, match=">= 2 distinct points"):
        card.trace_route("degenerate")

    route, dot, anim = card.trace_route(
        "unequal_l",
        color=lk._C.RED,
        dot_color=lk._C.YELLOW,
        stroke_width=4.5,
        dot_radius=0.10,
        run_time=0.4,
    )
    assert getattr(route, "_ctl_ignore_overlap", False) is True
    assert getattr(dot, "_ctl_ignore_overlap", False) is True
    assert getattr(route, "_ctl_parent_card", None) is card
    assert getattr(dot, "_ctl_parent_card", None) is card
    assert dot.z_index > route.z_index > card.z_index

    p0 = card.point_at(0.1, 0.1)
    p1 = card.point_at(0.2, 0.1)
    p2 = card.point_at(0.2, 0.6)

    # Verify exact 0.000000 dot-to-tip lock and constant arc-length speed across unequal legs
    anim.begin()
    max_err = 0.0
    for alpha in (0.0, 0.05, 1.0 / 6.0, 0.25, 0.5, 0.75, 0.95, 1.0):
        anim.interpolate(alpha)
        tip = route.get_end()
        err = float(np.linalg.norm(dot.get_center() - tip))
        max_err = max(max_err, err)
        if abs(alpha - 1.0 / 6.0) < 1e-9:
            assert float(np.linalg.norm(dot.get_center() - p1)) < 1e-6
        if abs(alpha - 0.5) < 1e-9:
            expected_mid = p1 + 0.4 * (p2 - p1)
            assert float(np.linalg.norm(dot.get_center() - expected_mid)) < 1e-6
    assert max_err < 1e-6, f"Dot detached from route tip by {max_err}"

    # Verify exact 90-degree corner vertex preserved at alpha=1.0 (zero chamfering)
    assert float(np.linalg.norm(route.get_start() - p0)) < 1e-6
    assert float(np.linalg.norm(route.get_end() - p2)) < 1e-6
    corner_dists = [float(np.linalg.norm(pt - p1)) for pt in route.points]
    assert min(corner_dists) < 1e-6, "90-degree corner vertex was chamfered!"

    # Verify introducer=True lifecycle inside a real Scene.render() without prior self.add()
    class _TracePlayScene(Scene):
        def construct(self) -> None:
            sc_card = lk.AnchorOverlayCard(png_path, anc_path, zone=lk.MAIN_STAGE)
            self.add(sc_card)
            self.tr_route, self.tr_dot, tr_anim = sc_card.trace_route(
                "unequal_l", color=lk._C.RED, dot_color=lk._C.YELLOW, run_time=0.25
            )
            self.play(tr_anim)
            assert self.tr_route in self.mobjects
            assert self.tr_dot in self.mobjects

    with tempconfig(
        {
            "write_to_movie": False,
            "disable_caching": True,
            "frame_rate": 15,
            "pixel_height": 180,
            "pixel_width": 320,
        }
    ):
        trace_scene = _TracePlayScene()
        trace_scene.render()


def test_lecture_scene_relative_ctl_scene_dir_load_card(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-4: Relative CTL_SCENE_DIR='.' or 'scene_01' must resolve cleanly without IndexError."""
    scene_dir = tmp_path / "04_scenes" / "scene_01_rel"
    assets_dir = scene_dir / "assets"
    assets_dir.mkdir(parents=True)
    png_path = assets_dir / "rel_card.png"
    anc_path = assets_dir / "rel_card.anchors.json"
    Image.new("RGBA", (600, 400), (13, 17, 23, 255)).save(png_path)
    anc_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "asset_id": "rel_card",
                "producer": "html_card",
                "spec_hash": "sha256:" + "4" * 64,
                "canvas_px": {
                    "width": 300,
                    "height": 200,
                    "dpr": 2,
                    "physical_width": 600,
                    "physical_height": 400,
                },
                "anchors": {"box_a": {"x": 0.1, "y": 0.1, "w": 0.4, "h": 0.4}},
                "routes": {},
            }
        ),
        encoding="utf-8",
    )
    (assets_dir / "asset_index.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "scene_id": "scene_01_rel",
                "assets_bundle_hash": "sha256:" + "5" * 64,
                "assets": {
                    "rel_card": {
                        "asset_id": "rel_card",
                        "png_path": "04_scenes/scene_01_rel/assets/rel_card.png",
                        "anchors_path": "04_scenes/scene_01_rel/assets/rel_card.anchors.json",
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    # Case 1: CTL_SCENE_DIR="." from inside scene_dir
    monkeypatch.chdir(scene_dir)
    monkeypatch.setenv("CTL_SCENE_DIR", ".")
    sc1 = lk.LectureScene()
    sc1.setup()
    assert sc1.scene_dir.is_absolute()
    assert sc1.scene_dir == scene_dir.resolve()
    card1 = sc1.load_card("rel_card")
    assert card1.width > 0
    assert "box_a" in card1.anchors

    # Case 2: CTL_SCENE_DIR="scene_01_rel" from 04_scenes parent
    monkeypatch.chdir(scene_dir.parent)
    monkeypatch.setenv("CTL_SCENE_DIR", "scene_01_rel")
    sc2 = lk.LectureScene()
    sc2.setup()
    assert sc2.scene_dir == scene_dir.resolve()
    card2 = sc2.load_card("rel_card")
    assert card2.width > 0
    assert "box_a" in card2.anchors
