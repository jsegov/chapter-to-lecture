"""Unit & integration tests for V4 render_assets.py Tier 1 templates, colormaps, hashing & GenMedia dispatch."""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import matplotlib
import numpy as np
import pytest
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import genmedia_assets as ga
import render_assets as ra
import schemas
from schemas import (
    AssetAnchorsManifest,
    AssetSpec,
    BookVisualBible,
    ProjectConfig,
    ProjectManifest,
    ReferencePlateRecord,
    SceneManifestEntry,
    compute_visual_bible_sha256,
    file_sha256,
    load_project_manifest,
    save_project_manifest,
    save_visual_bible,
)

# ---------------------------------------------------------------------------
# 1. Lucide icon() Jinja2 Global Tests
# ---------------------------------------------------------------------------


def test_icon_global_renders_inline_svg_markup_and_custom_params() -> None:
    svg_default = ra.render_lucide_svg_icon("users")
    assert isinstance(svg_default, Markup)
    text = str(svg_default)
    assert '<svg class="ctl-icon"' in text
    assert 'width="24"' in text
    assert 'height="24"' in text
    assert 'stroke="currentColor"' in text
    assert 'stroke-width="2"' in text
    assert 'viewBox="0 0 24 24"' in text
    assert "<path " in text
    assert "<circle " in text

    # Custom color, size, stroke_width, and alias normalization
    svg_custom = ra.render_lucide_svg_icon(
        "check_circle", color="#8DD4A0", size=32, stroke_width=2.5
    )
    assert isinstance(svg_custom, Markup)
    root = ET.fromstring(str(svg_custom))
    assert root.tag == "svg"
    assert root.attrib["data-icon"] == "check-circle-2"
    assert root.attrib["width"] == "32"
    assert root.attrib["height"] == "32"
    assert root.attrib["stroke"] == "#8DD4A0"
    assert root.attrib["stroke-width"] == "2.5"


def test_icon_global_all_96_bundled_icons_produce_valid_svg_xml() -> None:
    icons_path = ra.resolve_icons_path()
    manifest = json.loads(icons_path.read_text(encoding="utf-8"))
    icons = manifest["icons"]
    assert len(icons) == 96

    # Verify all 5 reconciled V4 icons explicitly required by v4_plan_verified.md §2.5
    for required_icon in (
        "monitor",
        "anchor",
        "git-commit-horizontal",
        "message-square-warning",
        "git-compare",
    ):
        assert required_icon in icons

    for name in sorted(icons):
        markup = ra.render_lucide_svg_icon(name, color="#F2CF6D", size=20, stroke_width=1.8)
        assert isinstance(markup, Markup)
        root = ET.fromstring(str(markup))
        assert root.tag == "svg"
        assert len(list(root)) >= 1, f"Icon {name!r} rendered zero SVG primitives"


def test_icon_global_unknown_name_raises_helpful_key_error() -> None:
    with pytest.raises(KeyError, match="Unknown Lucide icon"):
        ra.render_lucide_svg_icon("totally-nonexistent-icon-xyz")


def test_icon_global_in_base_card_jinja_environment(tmp_path: Path) -> None:
    """Verify {{ icon(...) }} and {{ render_icon(...) }} work inside templates extending _base_card.html."""
    tpl_dir = ra.resolve_templates_dir()
    custom_tpl_dir = tmp_path / "tpls"
    custom_tpl_dir.mkdir()
    (custom_tpl_dir / "_base_card.html").write_text(
        (tpl_dir / "_base_card.html").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (custom_tpl_dir / "icon_test_card.html").write_text(
        (
            '{% extends "_base_card.html" %}'
            "{% block content %}"
            '<div data-anchor="hdr" style="display:flex;align-items:center;gap:10px;">'
            '{{ icon("git-compare", color="#93D2EC", size=24) }}'
            '{{ render_icon("monitor", color="#8DD4A0", size=18) }}'
            "<span>Icon Card</span>"
            "</div>"
            "{% endblock %}"
        ),
        encoding="utf-8",
    )

    env = Environment(
        loader=FileSystemLoader(str(custom_tpl_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.globals["icon"] = ra.render_lucide_svg_icon
    font_uris = {p.name: p.resolve().as_uri() for p in sorted(ra.resolve_fonts_dir().glob("*.ttf"))}
    rendered = env.get_template("icon_test_card.html").render(
        spec={}, width_px=720, font_uris=font_uris
    )
    assert '<svg class="ctl-icon" data-icon="git-compare"' in rendered
    assert '<svg class="ctl-icon" data-icon="monitor"' in rendered
    # Ensure Markup prevented double-escaping of <svg>
    assert "&lt;svg" not in rendered

    # Render with Playwright and confirm transparent (0, 0) corner invariant holds
    renderer = ra.PlaywrightCardRenderer()
    try:
        out_png = tmp_path / "icon_card.png"
        out = ra._render_html_card_asset(
            template_name="icon_test_card",
            spec={},
            width_px=720,
            dpr=2,
            out_png=out_png,
            expected_anchors=["hdr"],
            renderer=renderer,
            templates_dir=custom_tpl_dir,
            fonts_dir=ra.resolve_fonts_dir(),
        )
        assert "hdr" in out["anchors"]
        with Image.open(out_png) as im:
            assert im.mode == "RGBA"
            assert im.getpixel((0, 0))[3] == 0
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 2. Matplotlib `ctl_warm_chalkboard_seq` / `ctl_theme_seq` Colormap & `masked_hatch` Tests
# ---------------------------------------------------------------------------


def test_ctl_theme_seq_registration_is_idempotent_and_chalk_slate() -> None:
    cmap_name = ra._register_theme_colormap("warm_chalkboard")
    cmap_name_again = ra._register_theme_colormap("warm_chalkboard")  # Must be idempotent
    assert cmap_name == "ctl_warm_chalkboard_seq"
    assert cmap_name_again == "ctl_warm_chalkboard_seq"
    assert "ctl_warm_chalkboard_seq" in matplotlib.colormaps
    assert "ctl_theme_seq" in matplotlib.colormaps

    cmap = matplotlib.colormaps["ctl_warm_chalkboard_seq"]
    lo = cmap(0.0)
    hi = cmap(1.0)
    # Low stop is warm_chalkboard matte heritage slate #19231F -> (25, 35, 31) / 255
    assert abs(lo[0] * 255.0 - 25.0) <= 2.0
    assert abs(lo[1] * 255.0 - 35.0) <= 2.0
    assert abs(lo[2] * 255.0 - 31.0) <= 2.0
    # High stop is butter-ochre chalk #F2CF6D -> (242, 207, 109) / 255
    assert abs(hi[0] * 255.0 - 242.0) <= 3.0
    assert abs(hi[1] * 255.0 - 207.0) <= 3.0
    assert abs(hi[2] * 255.0 - 109.0) <= 3.0


def test_matplotlib_heatmap_defaults_to_ctl_theme_seq_and_supports_masked_hatch(
    tmp_path: Path,
) -> None:
    assets_dir = tmp_path / "04_scenes" / "scene_06_mpl" / "assets"
    mat = np.array(
        [
            [0.0, 0.5, 1.0],
            [0.2, 0.0, 0.8],
            [0.9, 0.4, 0.0],
        ],
        dtype=float,
    )
    mask = np.eye(3, dtype=bool)

    base_spec = {
        "asset_id": "heatmap_unhatched",
        "producer": "mpl_chart",
        "width_px": 720,
        "dpr": 2,
        "expected_anchors": ["plot_area", "cell_0_0", "cell_0_2"],
        "spec": {
            "chart_type": "heatmap",
            "height_px": 480,
            "values": mat.tolist(),
            "mask": mask.tolist(),
            "annot": False,
            "vmin": 0.0,
            "vmax": 1.0,
        },
    }
    hatched_spec = {
        **base_spec,
        "asset_id": "heatmap_hatched",
        "spec": {
            **base_spec["spec"],
            "masked_hatch": True,
            "masked_hatch_pattern": "///",
        },
    }

    rec_base, _man_base, _ = ra.compile_asset(
        base_spec, assets_dir=assets_dir, workspace_dir=tmp_path
    )
    rec_hatch, man_hatch, _ = ra.compile_asset(
        hatched_spec, assets_dir=assets_dir, workspace_dir=tmp_path
    )
    assert rec_base.spec_hash != rec_hatch.spec_hash

    with (
        Image.open(tmp_path / rec_base.png_path) as im_base,
        Image.open(tmp_path / rec_hatch.png_path) as im_hatch,
    ):
        assert im_hatch.mode == "RGBA"
        w, h = im_hatch.size

        # cell_0_2 has value 1.0 -> default ctl_warm_chalkboard_seq butter-ochre peak (#F2CF6D)
        box_peak = man_hatch.anchors["cell_0_2"]
        peak_px = im_hatch.getpixel(
            (int((box_peak.x + box_peak.w / 2.0) * w), int((box_peak.y + box_peak.h / 2.0) * h))
        )
        assert (
            abs(peak_px[0] - 242) <= 10
            and abs(peak_px[1] - 207) <= 10
            and abs(peak_px[2] - 109) <= 10
        ), (
            f"Expected ctl_warm_chalkboard_seq butter-ochre peak (#F2CF6D) at cell_0_2, got {peak_px}"
        )

        # cell_0_0 is masked: hatched version must paint visible diagonal slate hatching inside cell_0_0
        box_masked = man_hatch.anchors["cell_0_0"]
        x0 = int(box_masked.x * w) + 4
        y0 = int(box_masked.y * h) + 4
        x1 = int((box_masked.x + box_masked.w) * w) - 4
        y1 = int((box_masked.y + box_masked.h) * h) - 4
        crop_base = np.asarray(im_base.crop((x0, y0, x1, y1)), dtype=np.float32)
        crop_hatch = np.asarray(im_hatch.crop((x0, y0, x1, y1)), dtype=np.float32)

        assert float(np.abs(crop_hatch - crop_base).mean()) > 1.0, (
            "Expected masked_hatch=True to render visible hatching over masked cell_0_0"
        )
        # Hatched cell has both matte slate fill and diagonal chalk-border stroke
        assert float(crop_hatch[..., :3].std()) > 3.0


# ---------------------------------------------------------------------------
# 3. Helpers for BookVisualBible & Mocked GenMedia Workspace
# ---------------------------------------------------------------------------


def _make_fake_book_visual_bible(
    book_dir: Path, *, palette_override: str | None = None
) -> tuple[BookVisualBible, Path]:
    vb_dir = book_dir / "visual_bible"
    vb_dir.mkdir(parents=True, exist_ok=True)
    plate_specs = [
        ("ref_world_campus", "Warm chalkboard scholarly campus", False, (128, 72)),
        ("ref_metaphor_object", "Isolated seminar balance scale", True, (96, 96)),
        ("ref_human_cast", "Expressive chalk human cast", True, (96, 72)),
        ("ref_backdrop_texture", "Matte heritage slate backdrop", False, (128, 72)),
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
    if palette_override is not None:
        palette["primary"] = palette_override

    style_lock = schemas.VisualBibleStyleLock()
    vb_sha = compute_visual_bible_sha256(
        aesthetic_preset="warm_chalkboard",
        palette_hex=palette,
        style_lock=style_lock,
        reference_plates=plates,
    )
    now = datetime(2026, 12, 31, 0, 0, 0, tzinfo=UTC)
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


def _make_chapter_project(
    workspace: Path,
    *,
    scene_id: str,
    visual_tier: str = "editorial_standard",
    saturation_boost: float = 1.04,
) -> Path:
    now = datetime(2026, 12, 31, 0, 0, 0, tzinfo=UTC)
    manifest = ProjectManifest(
        book_id="test_book",
        chapter_id="ch04_v6",
        chapter_title="V6 Test Chapter",
        created_at=now,
        updated_at=now,
        config=ProjectConfig(
            visual_tier=visual_tier,  # type: ignore[arg-type]
            saturation_boost=saturation_boost,
        ),
        scenes={
            scene_id: SceneManifestEntry(
                scene_id=scene_id,
                scene_index=1,
                audio_manifest_path=f"03_audio/{scene_id}_audio_manifest.json",
                code_path=f"04_scenes/{scene_id}/scene.py",
                status="audio_ready",
            )
        },
    )
    return save_project_manifest(manifest, workspace / "project.json")


# ---------------------------------------------------------------------------
# 4. Shared `expected_asset_spec_hash()` Determinism & Invalidation Tests
# ---------------------------------------------------------------------------


def test_expected_asset_spec_hash_shared_determinism_and_invalidation(tmp_path: Path) -> None:
    book_dir = tmp_path / "book_evals"
    ws = book_dir / "ch04_v6"
    ws.mkdir(parents=True)
    _make_chapter_project(ws, scene_id="scene_01_intro", saturation_boost=1.04)
    bible1, _ = _make_fake_book_visual_bible(book_dir)

    plate_dict = {
        "asset_id": "duplex_plate",
        "producer": "editorial_plate",
        "width_px": 1440,
        "dpr": 2,
        "expected_anchors": ["subject_bounds"],
        "spec": {"prompt": "Warm chalkboard duplex cutaway", "layers": 1},
    }
    plate_model = AssetSpec.model_validate(plate_dict)

    # Identical hash for Pydantic AssetSpec and raw dict, auto-resolved from workspace
    h1_dict = ra.expected_asset_spec_hash(plate_dict, workspace=ws)
    h1_model = ra.expected_asset_spec_hash(plate_model, workspace=ws)
    assert h1_dict == h1_model
    assert h1_dict.startswith("sha256:")

    # Explicit visual_bible_sha256 + saturation_boost matches workspace auto-resolution
    h1_explicit = ra.expected_asset_spec_hash(
        plate_dict,
        visual_bible_sha256=bible1.visual_bible_sha256,
        saturation_boost=1.04,
    )
    assert h1_explicit == h1_dict

    # Changing saturation_boost invalidates editorial_plate hash
    h_sat_changed = ra.expected_asset_spec_hash(
        plate_dict,
        visual_bible_sha256=bible1.visual_bible_sha256,
        saturation_boost=1.14,
    )
    assert h_sat_changed != h1_dict

    # Changing visual_bible.json invalidates editorial_plate hash
    bible2, _ = _make_fake_book_visual_bible(book_dir, palette_override="#7AC4E0")
    assert bible2.visual_bible_sha256 != bible1.visual_bible_sha256
    h_bible_changed = ra.expected_asset_spec_hash(plate_dict, workspace=ws)
    assert h_bible_changed != h1_dict

    # Local Tier 1 assets (html_card, mpl_chart, html_motion) are INVARIANT to visual_bible & saturation_boost
    card_spec = {
        "asset_id": "card_a",
        "producer": "html_card",
        "template": "comparison_card",
        "spec": {"title": "A"},
    }
    motion_spec = {
        "asset_id": "stinger_a",
        "producer": "html_motion",
        "template": "act_stinger",
        "spec": {"title": "Act 1", "duration_s": 1.0},
    }
    assert ra.expected_asset_spec_hash(
        card_spec, visual_bible_sha256=bible1.visual_bible_sha256, saturation_boost=1.04
    ) == ra.expected_asset_spec_hash(
        card_spec, visual_bible_sha256=bible2.visual_bible_sha256, saturation_boost=1.18
    )
    assert ra.expected_asset_spec_hash(
        motion_spec, visual_bible_sha256=bible1.visual_bible_sha256, saturation_boost=1.04
    ) == ra.expected_asset_spec_hash(
        motion_spec, visual_bible_sha256=bible2.visual_bible_sha256, saturation_boost=1.18
    )

    # Modifying lucide_paths.json invalidates html_card & html_motion hashes
    fake_icons = tmp_path / "custom_lucide_paths.json"
    fake_icons.write_text('{"schema_version":"1.0","icons":{}}', encoding="utf-8")
    h_card_default_icons = ra.expected_asset_spec_hash(card_spec)
    h_card_alt_icons = ra.expected_asset_spec_hash(card_spec, icons_path=fake_icons)
    assert h_card_alt_icons != h_card_default_icons

    h_motion_default_icons = ra.expected_asset_spec_hash(motion_spec)
    h_motion_alt_icons = ra.expected_asset_spec_hash(motion_spec, icons_path=fake_icons)
    assert h_motion_alt_icons != h_motion_default_icons


# ---------------------------------------------------------------------------
# 5. GenMedia Dispatch (`editorial_plate`, `icon_emblem`) & V4 CLI Flag Tests
# ---------------------------------------------------------------------------


def test_genmedia_no_genmedia_and_deterministic_pro_fallback_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    book_dir = tmp_path / "book_offline"
    ws = book_dir / "ch04_offline"
    ws.mkdir(parents=True)
    scene_id = "scene_01_intro"
    _make_chapter_project(ws, scene_id=scene_id, visual_tier="editorial_standard")
    _make_fake_book_visual_bible(book_dir)

    sb_path = ws / "02_pedagogy" / "director_storyboard.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_text(
        json.dumps(
            {
                "symbol_palette": {},
                "scenes": [
                    {
                        "scene_id": scene_id,
                        "assets": [
                            {
                                "asset_id": "duplex_cutaway",
                                "producer": "editorial_plate",
                                "width_px": 1440,
                                "dpr": 2,
                                "expected_anchors": ["subject_bounds", "layer_0", "layer_1"],
                                "spec": {
                                    "prompt": "Warm chalkboard duplex cutaway",
                                    "layers": 2,
                                    "fallback_card": {
                                        "icon": "home",
                                        "title": "Duplex Cutaway",
                                        "subtitle": "Deterministic fallback card",
                                    },
                                },
                            },
                            {
                                "asset_id": "balance_emblem",
                                "producer": "icon_emblem",
                                "width_px": 800,
                                "dpr": 2,
                                "expected_anchors": ["subject_bounds"],
                                "spec": {
                                    "prompt": "Chalk seminar balance emblem",
                                    "fallback_card": {
                                        "icon": "sparkles",
                                        "title": "Balance",
                                    },
                                },
                            },
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # 1. CLI --no-genmedia --json produces clean fallback_used=True with exit code 0
    exit_code = ra.main(["--workspace", str(ws), "--scenes", scene_id, "--no-genmedia", "--json"])
    assert exit_code == 0

    assets_dir = ws / "04_scenes" / scene_id / "assets"
    for aid in ("duplex_cutaway", "balance_emblem"):
        png_p = assets_dir / f"{aid}.png"
        anc_p = assets_dir / f"{aid}.anchors.json"
        qa_p = assets_dir / f"{aid}.qa.json"
        assert png_p.is_file()
        assert anc_p.is_file()
        assert qa_p.is_file()
        with Image.open(png_p) as im:
            assert im.mode == "RGBA"
            assert im.size == (64, 64)
        man = AssetAnchorsManifest.model_validate_json(anc_p.read_text(encoding="utf-8"))
        assert man.fallback_used is True
        assert "subject_bounds" in man.anchors
        qa_data = json.loads(qa_p.read_text(encoding="utf-8"))
        assert qa_data["fallback_used"] is True
        assert "--no-genmedia" in qa_data["reason"]

    # Project manifest records fallback_used=True & 0 API cost
    proj = load_project_manifest(ws / "project.json")
    assert proj.scenes[scene_id].assets["duplex_cutaway"].fallback_used is True
    assert proj.scenes[scene_id].assets["balance_emblem"].fallback_used is True
    assert proj.telemetry.genmedia_images_generated == 0
    assert proj.telemetry.estimated_api_cost_usd == 0.0

    # 2. Verify --visual-tier deterministic_pro also produces clean fallback offline
    summary_det = ra.render_workspace_assets(
        ws,
        scenes_arg=scene_id,
        visual_tier="deterministic_pro",
        force=True,
    )
    assert summary_det["visual_tier"] == "deterministic_pro"
    for stat in summary_det["scenes"][scene_id]["assets"]:
        assert stat["fallback_used"] is True


def test_genmedia_dispatch_mocked_multilayer_telemetry_and_offline_cache_hit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    book_dir = tmp_path / "book_mock"
    ws = book_dir / "ch04_mock"
    ws.mkdir(parents=True)
    scene_id = "scene_01_intro"
    _make_chapter_project(
        ws, scene_id=scene_id, visual_tier="editorial_standard", saturation_boost=1.12
    )
    bible, _ = _make_fake_book_visual_bible(book_dir)

    plate_spec = {
        "asset_id": "duplex_multi",
        "producer": "editorial_plate",
        "width_px": 1440,
        "dpr": 2,
        "expected_anchors": ["subject_bounds", "layer_0", "layer_1"],
        "spec": {
            "prompt": "Warm chalkboard duplex cutaway",
            "layers": 2,
            "aspect_ratio": "4:3",
            "image_size": "2K",
        },
    }
    sb_path = ws / "02_pedagogy" / "director_storyboard.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_text(
        json.dumps(
            {
                "symbol_palette": {},
                "scenes": [{"scene_id": scene_id, "assets": [plate_spec]}],
            }
        ),
        encoding="utf-8",
    )

    recorded_calls: list[dict[str, Any]] = []

    def _fake_render_genmedia_asset(**kwargs: Any) -> dict[str, Any]:
        recorded_calls.append(kwargs)
        out_dir = Path(kwargs["out_dir"])
        out_png = Path(kwargs["out_png"])
        sh = str(kwargs["spec_hash_short"])
        aid = str(kwargs["asset_id"])
        ws_dir = Path(kwargs["workspace_dir"])

        # Write composite + 2 versioned layers + stable symlinks + .qa.json
        Image.new("RGBA", (320, 240), (25, 35, 31, 255)).save(out_png, format="PNG")
        layers_map: dict[str, str] = {}
        layer_paths: list[str] = []
        for idx in (0, 1):
            v_layer = out_dir / f"{aid}_{sh}_layer_{idx}.png"
            s_layer = out_dir / f"{aid}_layer_{idx}.png"
            Image.new("RGBA", (320, 240), (25, 35, 31, 255 if idx == 0 else 180)).save(
                v_layer, format="PNG"
            )
            ra._atomic_link_or_copy(v_layer, s_layer)
            rel_layer = s_layer.resolve().relative_to(ws_dir.resolve()).as_posix()
            layers_map[f"layer_{idx}"] = rel_layer
            layer_paths.append(rel_layer)

        v_qa = out_dir / f"{aid}_{sh}.qa.json"
        s_qa = out_dir / f"{aid}.qa.json"
        v_qa.write_text(json.dumps({"passed": True, "fallback_used": False}), encoding="utf-8")
        ra._atomic_link_or_copy(v_qa, s_qa)

        return {
            "canvas_px": {
                "width": 160,
                "height": 120,
                "dpr": 2,
                "physical_width": 320,
                "physical_height": 240,
            },
            "anchors": {
                "subject_bounds": {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8},
                "layer_0": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0},
                "layer_1": {"x": 0.2, "y": 0.2, "w": 0.6, "h": 0.6},
            },
            "routes": {},
            "layers": layers_map,
            "layer_paths": layer_paths,
            "qa_json_path": s_qa.resolve().relative_to(ws_dir.resolve()).as_posix(),
            "fallback_used": False,
            "cohesion_score": 4.6,
            "gate_b5_metrics": {"post_gamut_share": 0.94},
            "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
            "billing": {
                "genmedia_images_generated": 1,
                "genmedia_layers_billed": 2,
                "genmedia_vlm_qa_calls": 0,
                "estimated_api_cost_usd": 0.0604,
            },
        }

    monkeypatch.setattr(ga, "render_genmedia_asset", _fake_render_genmedia_asset)

    # First run: dispatches with batch=True, skip_vlm_qa=True, visual_bible, saturation_boost=1.12
    summary1 = ra.render_workspace_assets(
        ws,
        scenes_arg=scene_id,
        batch=True,
        skip_vlm_qa=True,
    )
    assert len(recorded_calls) == 1
    call_kw = recorded_calls[0]
    assert call_kw["batch"] is True
    assert call_kw["skip_vlm_qa"] is True
    assert call_kw["no_genmedia"] is False
    assert call_kw["saturation_boost"] == pytest.approx(1.12)
    assert call_kw["visual_bible"].visual_bible_sha256 == bible.visual_bible_sha256

    assert summary1["scenes"][scene_id]["assets"][0]["cached"] is False
    assert summary1["genmedia_telemetry"]["genmedia_layers_billed"] == 2

    # Verify spec_hash matches shared expected_asset_spec_hash() identically!
    expected_hash = ra.expected_asset_spec_hash(plate_spec, workspace=ws)
    proj = load_project_manifest(ws / "project.json")
    rec = proj.scenes[scene_id].assets["duplex_multi"]
    assert rec.spec_hash == expected_hash
    assert rec.visual_bible_sha256 == bible.visual_bible_sha256
    assert rec.fallback_used is False
    assert set(rec.layers.keys()) == {"layer_0", "layer_1"}
    assert len(rec.layer_paths) == 2
    assert proj.telemetry.genmedia_images_generated == 1
    assert proj.telemetry.genmedia_layers_billed == 2
    assert proj.telemetry.genmedia_estimated_usd == pytest.approx(0.0604)
    assert proj.telemetry.estimated_api_cost_usd == pytest.approx(0.0604)

    # Second run offline (no GEMINI_API_KEY) hits SHA-256 cache with 0 GenMedia calls!
    summary2 = ra.render_workspace_assets(ws, scenes_arg=scene_id)
    assert len(recorded_calls) == 1
    assert summary2["scenes"][scene_id]["assets"][0]["cached"] is True
    assert summary2["genmedia_telemetry"]["estimated_api_cost_usd"] == 0.0


def test_cli_parser_accepts_all_v4_flags(tmp_path: Path) -> None:
    parser = ra._build_parser()
    vb_path = tmp_path / "visual_bible.json"
    args = parser.parse_args(
        [
            "--workspace",
            str(tmp_path),
            "--scenes",
            "scene_01_a,scene_08_b",
            "--visual-tier",
            "deterministic_pro",
            "--no-genmedia",
            "--batch",
            "--skip-vlm-qa",
            "--visual-bible",
            str(vb_path),
            "--force",
            "--json",
        ]
    )
    assert args.visual_tier == "deterministic_pro"
    assert args.no_genmedia is True
    assert args.batch is True
    assert args.skip_vlm_qa is True
    assert args.visual_bible == vb_path
    assert args.force is True
    assert args.as_json is True
