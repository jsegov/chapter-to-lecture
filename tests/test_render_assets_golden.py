"""Golden local asset compiler tests for Playwright Chrome, D2 v0.12.1, and Matplotlib/Seaborn."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import render_assets as ra
from schemas import AssetAnchorsManifest

# ---------------------------------------------------------------------------
# Producer 1: Playwright HTML/CSS Cards (All 5 Templates + Overflow + Cache)
# ---------------------------------------------------------------------------


def test_playwright_renders_all_five_templates_and_hits_cache(tmp_path: Path) -> None:
    assets_dir = tmp_path / "04_scenes" / "scene_01_golden" / "assets"
    renderer = ra.PlaywrightCardRenderer()

    specs = [
        {
            "asset_id": "ch04_trace23_card",
            "producer": "html_card",
            "template": "trace_review_card",
            "width_px": 1100,
            "dpr": 3,
            "expected_anchors": [
                "user_prompt",
                "assistant_duplex",
                "duplex_phrase",
                "annotator_a",
                "annotator_b",
                "annotator_c",
            ],
            "spec": {
                "title": "Trace #23 — Real Estate CRM",
                "badge": "Disagreement",
                "context_meta": {"Model": "crm-v2", "Locale": "Austin, TX"},
                "turns": [
                    {
                        "anchor_id": "user_prompt",
                        "role": "user",
                        "label": "User",
                        "text": "Find 3-bedroom single-family homes under $650k.",
                    },
                    {
                        "anchor_id": "assistant_duplex",
                        "role": "assistant",
                        "label": "Assistant",
                        "text": "I found 2 listings, including a renovated 3-bed duplex at $615k.",
                        "highlight_spans": [
                            {
                                "anchor_id": "duplex_phrase",
                                "substring": "3-bed duplex",
                                "tone": "red",
                            }
                        ],
                    },
                ],
                "annotators": [
                    {
                        "anchor_id": "annotator_a",
                        "name": "Annotator A",
                        "verdict": "PASS",
                        "rationale": "Helpful near match.",
                    },
                    {
                        "anchor_id": "annotator_b",
                        "name": "Annotator B",
                        "verdict": "FAIL",
                        "rationale": "Violated single-family filter.",
                    },
                    {
                        "anchor_id": "annotator_c",
                        "name": "Annotator C",
                        "verdict": "PASS",
                        "rationale": "Accurate price and beds.",
                    },
                ],
            },
        },
        {
            "asset_id": "ch04_rubric_diff",
            "producer": "html_card",
            "template": "rubric_diff_card",
            "width_px": 1100,
            "dpr": 3,
            "expected_anchors": ["hunk_property_type"],
            "spec": {
                "title": "Rubric Refinement — Property Type Filter",
                "mode": "side_by_side",
                "before_label": "v1 Ambiguous",
                "after_label": "v2 Calibrated",
                "hunks": [
                    {
                        "anchor_id": "hunk_property_type",
                        "section_title": "Criterion 2: Property Type",
                        "before": "Return relevant homes that match the user request.",
                        "after": "Strictly exclude duplexes and townhomes when the user specifies single-family.",
                        "auto_word_diff": True,
                        "pills": [
                            {"label": "PASS: Single-Family", "tone": "pass"},
                            {"label": "FAIL: Duplex", "tone": "fail"},
                        ],
                    }
                ],
            },
        },
        {
            "asset_id": "ch04_kappa_code",
            "producer": "html_card",
            "template": "code_card",
            "width_px": 1000,
            "dpr": 3,
            "expected_anchors": ["line-1", "line-4", "grp_chance", "grp_kappa"],
            "spec": {
                "title": "Distilled Cohen's Kappa",
                "language": "python",
                "line_start": 1,
                "code": (
                    "def cohens_kappa(a, b):\n"
                    "    po = sum(x == y for x, y in zip(a, b)) / len(a)\n"
                    "    p_pos = (sum(a) / len(a)) * (sum(b) / len(b))\n"
                    "    p_neg = (1 - sum(a) / len(a)) * (1 - sum(b) / len(b))\n"
                    "    pe = p_pos + p_neg\n"
                    "    return (po - pe) / (1 - pe)"
                ),
                "groups": [
                    {
                        "anchor_id": "grp_chance",
                        "start_line": 3,
                        "end_line": 5,
                        "label": "Chance P_e",
                    },
                    {
                        "anchor_id": "grp_kappa",
                        "start_line": 6,
                        "end_line": 6,
                        "label": "Normalized Ratio",
                    },
                ],
                "diff_lines": {"added": [6]},
            },
        },
        {
            "asset_id": "ch04_review_ui",
            "producer": "html_card",
            "template": "ui_mockup_card",
            "width_px": 1100,
            "dpr": 3,
            "expected_anchors": ["nav_trace23", "blk_metrics", "btn_approve"],
            "spec": {
                "app_title": "Eval Alignment Workbench",
                "sidebar_items": [
                    {"anchor_id": "nav_trace22", "label": "Trace #22", "status_dot": "green"},
                    {
                        "anchor_id": "nav_trace23",
                        "label": "Trace #23",
                        "active": True,
                        "status_dot": "red",
                    },
                ],
                "main_pane": {
                    "header": "Adjudication Queue",
                    "blocks": [
                        {
                            "anchor_id": "blk_metrics",
                            "kind": "kv",
                            "content": {"Raw Agreement": "85%", "Cohen Kappa": "0.48"},
                        },
                        {
                            "anchor_id": "blk_tags",
                            "kind": "badge_row",
                            "content": [{"label": "Skewed 95/5", "tone": "warn"}],
                        },
                    ],
                },
                "action_bar": [
                    {"anchor_id": "btn_flag", "label": "Revise Rubric", "style": "danger"},
                    {"anchor_id": "btn_approve", "label": "Lock Consensus", "style": "primary"},
                ],
            },
        },
        {
            "asset_id": "ch04_metrics_cmp",
            "producer": "html_card",
            "template": "comparison_card",
            "width_px": 1100,
            "dpr": 3,
            "expected_anchors": ["row_cohen", "row_kripp"],
            "spec": {
                "title": "Agreement Metrics at a Glance",
                "columns": ["Metric", "Raters", "Missing Data", "Scale"],
                "rows": [
                    {
                        "anchor_id": "row_cohen",
                        "cells": [{"text": "Cohen's Kappa", "tone": "blue"}, "2", "No", "Nominal"],
                    },
                    {
                        "anchor_id": "row_kripp",
                        "cells": [
                            {"text": "Krippendorff's Alpha", "tone": "green"},
                            "2+",
                            "Yes",
                            "Any",
                        ],
                    },
                ],
            },
        },
    ]

    try:
        for sp in specs:
            rec, manifest, cached = ra.compile_asset(
                sp,
                assets_dir=assets_dir,
                workspace_dir=tmp_path,
                card_renderer=renderer,
            )
            assert cached is False
            validated = AssetAnchorsManifest.model_validate(manifest.model_dump(mode="json"))
            assert validated.spec_hash.startswith("sha256:")
            assert len(validated.spec_hash) == 71
            assert validated.qa_checks.overflow_x_px == 0
            assert validated.canvas_px.dpr == 3
            assert validated.canvas_px.physical_width == validated.canvas_px.width * 3

            png_path = tmp_path / rec.png_path
            with Image.open(png_path) as im:
                assert im.mode == "RGBA"
                # Border-radius corner pixel must be fully transparent
                assert im.getpixel((0, 0))[3] == 0

            # Second call hits SHA-256 cache cleanly without changing mtime
            mtime_before = png_path.resolve().stat().st_mtime_ns
            t0 = time.monotonic()
            _rec2, _m2, cached2 = ra.compile_asset(
                sp,
                assets_dir=assets_dir,
                workspace_dir=tmp_path,
                card_renderer=renderer,
            )
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            assert cached2 is True
            assert elapsed_ms < 200.0
            assert png_path.resolve().stat().st_mtime_ns == mtime_before

        # Intentionally overflowing code card must raise CardOverflowError
        overflow_spec = {
            "asset_id": "overflow_bad",
            "producer": "html_card",
            "template": "code_card",
            "width_px": 450,
            "dpr": 2,
            "spec": {
                "title": "Too Wide",
                "language": "python",
                "code": "x = '" + ("A" * 180) + "'",
            },
        }
        with pytest.raises(ra.CardOverflowError):
            ra.compile_asset(
                overflow_spec,
                assets_dir=assets_dir,
                workspace_dir=tmp_path,
                card_renderer=renderer,
            )

        # Missing expected anchor must raise MissingAnchorError
        missing_anchor_spec = {
            "asset_id": "missing_anc",
            "producer": "html_card",
            "template": "comparison_card",
            "width_px": 800,
            "dpr": 2,
            "expected_anchors": ["does_not_exist"],
            "spec": {
                "title": "Empty",
                "panels": [{"anchor_id": "p1", "heading": "H", "bullets": ["One"]}],
            },
        }
        with pytest.raises(ra.MissingAnchorError):
            ra.compile_asset(
                missing_anchor_spec,
                assets_dir=assets_dir,
                workspace_dir=tmp_path,
                card_renderer=renderer,
            )
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# Producer 2: D2 v0.12.1 TALA Swimlane Diagram (`Figure 4-1` + `loop_back_fail`)
# ---------------------------------------------------------------------------


def test_d2_v012_golden_fig41_workflow_and_route_parity(tmp_path: Path) -> None:
    assets_dir = tmp_path / "04_scenes" / "scene_02_fig41_workflow" / "assets"
    d2_spec = {
        "asset_id": "ch04_fig4_1_workflow",
        "producer": "d2_diagram",
        "dpr": 3,
        "expected_anchors": ["phase_1", "phase_2", "phase_3", "decision_kappa"],
        "expected_routes": ["loop_back_fail"],
        "spec": {
            "d2_source": """\
direction: right

phase_1: Phase 1 — Define Rubric {
  class: phase_blue
  draft: Draft Pass/Fail Rubric { class: step }
  sample: Sample 50 Traces { class: step }
  draft -> sample
}

phase_2: Phase 2 — Independent Labeling {
  class: phase_purple
  label_a: Annotator A { class: step }
  label_b: Annotator B { class: step }
}

decision_kappa: Kappa >= 0.6? { class: decision }

phase_3: Phase 3 — Production Eval {
  class: phase_green
  freeze: Freeze Golden Set { class: step }
}

phase_1.sample -> phase_2.label_a
phase_1.sample -> phase_2.label_b
phase_2.label_a -> decision_kappa
phase_2.label_b -> decision_kappa
decision_kappa -> phase_3.freeze: Yes (>= 0.6)
decision_kappa -> phase_1.draft: No (< 0.6) { class: loop_back }
""",
            "route_aliases": {
                "decision_kappa -> phase_1.draft": "loop_back_fail",
            },
        },
    }

    rec, manifest, cached = ra.compile_asset(
        d2_spec,
        assets_dir=assets_dir,
        workspace_dir=tmp_path,
    )
    assert cached is False
    validated = AssetAnchorsManifest.model_validate(manifest.model_dump(mode="json"))
    assert "loop_back_fail" in validated.routes
    assert len(validated.routes["loop_back_fail"]) >= 2
    for u, v in validated.routes["loop_back_fail"]:
        assert 0.0 <= u <= 1.0 and 0.0 <= v <= 1.0

    png_path = tmp_path / rec.png_path
    with Image.open(png_path) as im:
        assert im.mode == "RGBA"
        assert im.getpixel((0, 0))[3] == 0
        assert im.size == (validated.canvas_px.physical_width, validated.canvas_px.physical_height)


# ---------------------------------------------------------------------------
# Producer 3: Matplotlib + Seaborn Heatmap Exact Centroid Parity & Histogram CI
# ---------------------------------------------------------------------------


def test_matplotlib_heatmap_centroid_zero_drift_and_histogram_ci(tmp_path: Path) -> None:
    assets_dir = tmp_path / "04_scenes" / "scene_06_heatmap" / "assets"

    # Build a 5x5 matrix with a single extreme hot spike at cell (2, 3) to verify pixel centroid!
    mat = np.zeros((5, 5), dtype=float)
    mat[2, 3] = 1.0

    heatmap_spec = {
        "asset_id": "ch04_failure_heatmap",
        "producer": "mpl_chart",
        "width_px": 900,
        "dpr": 3,
        "expected_anchors": ["plot_area", "cell_0_0", "cell_2_3", "row_2", "col_3"],
        "spec": {
            "chart_type": "heatmap",
            "height_px": 600,
            "title": "Transition Failure Matrix",
            "values": mat.tolist(),
            "x_labels": ["A", "B", "C", "D", "E"],
            "y_labels": ["R0", "R1", "R2", "R3", "R4"],
            "cmap": "inferno",
            "annot": False,
            "vmin": 0.0,
            "vmax": 1.0,
        },
    }

    rec, manifest, _ = ra.compile_asset(
        heatmap_spec,
        assets_dir=assets_dir,
        workspace_dir=tmp_path,
    )
    validated = AssetAnchorsManifest.model_validate(manifest.model_dump(mode="json"))
    png_path = tmp_path / rec.png_path
    with Image.open(png_path) as im:
        assert im.mode == "RGBA"
        w, h = im.size
        assert (w, h) == (validated.canvas_px.physical_width, validated.canvas_px.physical_height)
        assert im.getpixel((0, 0))[3] == 0  # transparent figure background

        # Verify cell_2_3 centroid hits the bright spike (value=1.0 in inferno -> near-white/yellow)
        # while cell_0_0 centroid hits the dark floor (value=0.0 in inferno -> near-black)
        box_hot = validated.anchors["cell_2_3"]
        box_cold = validated.anchors["cell_0_0"]
        hot_px = im.getpixel(
            (int((box_hot.x + box_hot.w / 2.0) * w), int((box_hot.y + box_hot.h / 2.0) * h))
        )
        cold_px = im.getpixel(
            (int((box_cold.x + box_cold.w / 2.0) * w), int((box_cold.y + box_cold.h / 2.0) * h))
        )
        hot_luma = sum(hot_px[:3]) / 3.0
        cold_luma = sum(cold_px[:3]) / 3.0
        assert hot_luma > 200.0, f"Expected bright spike at cell_2_3 centroid, got {hot_px}"
        assert cold_luma < 30.0, f"Expected dark floor at cell_0_0 centroid, got {cold_px}"

    # Also test histogram_ci producer
    rng = np.random.default_rng(42)
    hist_spec = {
        "asset_id": "ch04_bootstrap_ci",
        "producer": "mpl_chart",
        "width_px": 900,
        "dpr": 3,
        "expected_anchors": ["plot_area", "ci_band", "point_estimate", "null_line"],
        "spec": {
            "chart_type": "histogram_ci",
            "height_px": 540,
            "title": "Bootstrap Kappa Distribution",
            "xlabel": "Cohen's Kappa",
            "samples": rng.normal(0.68, 0.06, size=400).tolist(),
            "null_value": 0.60,
        },
    }
    _rec_h, manifest_h, _ = ra.compile_asset(
        hist_spec,
        assets_dir=assets_dir,
        workspace_dir=tmp_path,
    )
    AssetAnchorsManifest.model_validate(manifest_h.model_dump(mode="json"))


def test_mpl_rcparams_and_d2_preamble_match_all_v6_themes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    import matplotlib as mpl

    with caplog.at_level(logging.WARNING, logger="matplotlib"):
        rc_chalk = ra.build_mpl_rcparams("warm_chalkboard")
        rc_vellum = ra.build_mpl_rcparams("engineering_vellum")
        rc_broad = ra.build_mpl_rcparams("editorial_broadsheet")
        with mpl.rc_context(rc_chalk), mpl.rc_context(rc_vellum), mpl.rc_context(rc_broad):
            pass

    bad_msgs = [r.message for r in caplog.records if "Bad value" in r.getMessage()]
    assert not bad_msgs, f"build_mpl_rcparams emitted Matplotlib parse warnings: {bad_msgs}"

    # Default warm_chalkboard tokens
    assert rc_chalk["text.color"].lower() == "#f2ede2"
    assert rc_chalk["axes.facecolor"].lower() == "#202d28"
    assert rc_chalk["axes.labelcolor"].lower() == "#f2ede2"
    assert rc_chalk["xtick.color"].lower() == "#bcc2b7"

    # Light-paper themes use dark ink on paper surfaces
    assert rc_vellum["text.color"].lower() == "#1a222d"
    assert rc_vellum["axes.facecolor"].lower() == "#eae4d7"
    assert rc_vellum["xtick.color"].lower() == "#525c6b"

    assert rc_broad["text.color"].lower() == "#1b1917"
    assert rc_broad["axes.facecolor"].lower() == "#ede8dc"
    assert rc_broad["xtick.color"].lower() == "#5c564d"

    # Dynamic build_d2_preamble replaces static legacy D2 preamble across all 3 themes
    d2_chalk = ra.build_d2_preamble("warm_chalkboard")
    d2_vellum = ra.build_d2_preamble("engineering_vellum")
    d2_broad = ra.build_d2_preamble("editorial_broadsheet")
    assert "theme-id: 200" in d2_chalk and "#202D28" in d2_chalk and "#F2EDE2" in d2_chalk
    assert "theme-id: 0" in d2_vellum and "#F9F6F0" in d2_vellum and "#1A222D" in d2_vellum
    assert "theme-id: 103" in d2_broad and "#FAF8F3" in d2_broad and "#1B1917" in d2_broad


# ---------------------------------------------------------------------------
# V3 Visual-Only Muted Corner Attribution (`.card-citation` Footer)
# ---------------------------------------------------------------------------


def test_html_card_source_citation_footer_renders_without_overflow(tmp_path: Path) -> None:
    assets_dir = tmp_path / "04_scenes" / "scene_01_citation" / "assets"
    renderer = ra.PlaywrightCardRenderer()
    citation = "Shankar & Husain, Evals for AI Engineers, p. 67 · Trace #23"

    base_cases = [
        (
            "trace_review_card",
            {
                "asset_id": "duplex_case_base",
                "producer": "html_card",
                "template": "trace_review_card",
                "width_px": 1100,
                "dpr": 3,
                "expected_anchors": ["user_prompt", "assistant_duplex", "annotator_a"],
                "spec": {
                    "title": "Investor Duplex Pitch — Client Persona Match",
                    "subtitle": "Investor Client · 3-Bed/2-Bath Duplex",
                    "badge": "2–1 Split",
                    "turns": [
                        {
                            "anchor_id": "user_prompt",
                            "role": "user",
                            "label": "Client",
                            "text": "Should I buy this 3-bed duplex as an investment?",
                        },
                        {
                            "anchor_id": "assistant_duplex",
                            "role": "assistant",
                            "label": "Assistant",
                            "text": "Rents for $2,400/mo and the backyard is a nice bonus.",
                        },
                    ],
                    "annotators": [
                        {
                            "anchor_id": "annotator_a",
                            "name": "Reviewer A",
                            "verdict": "PASS",
                            "rationale": "Helpful investment metrics.",
                        }
                    ],
                },
            },
        ),
        (
            "ui_mockup_card",
            {
                "asset_id": "workbench_ui_base",
                "producer": "html_card",
                "template": "ui_mockup_card",
                "width_px": 1100,
                "dpr": 3,
                "expected_anchors": ["nav_item_1", "blk_scores", "btn_lock"],
                "spec": {
                    "app_title": "Eval Alignment Workbench",
                    "sidebar_items": [
                        {
                            "anchor_id": "nav_item_1",
                            "label": "Investor Duplex",
                            "active": True,
                            "status_dot": "red",
                        }
                    ],
                    "main_pane": {
                        "header": "Disputed Case Review",
                        "blocks": [
                            {
                                "anchor_id": "blk_scores",
                                "kind": "kv",
                                "content": {"Raw Agreement": "85%", "Cohen Kappa": "0.48"},
                            }
                        ],
                    },
                    "action_bar": [
                        {"anchor_id": "btn_lock", "label": "Lock Consensus", "style": "primary"}
                    ],
                },
            },
        ),
    ]

    try:
        for template_name, base_spec in base_cases:
            rec_plain, man_plain, _ = ra.compile_asset(
                base_spec,
                assets_dir=assets_dir,
                workspace_dir=tmp_path,
                card_renderer=renderer,
            )
            cited_spec = {
                **base_spec,
                "asset_id": f"{base_spec['asset_id']}_cited",
                "spec": {**base_spec["spec"], "source_citation": citation},
            }
            rec_cited, man_cited, cached_cited = ra.compile_asset(
                cited_spec,
                assets_dir=assets_dir,
                workspace_dir=tmp_path,
                card_renderer=renderer,
            )
            assert cached_cited is False
            v_plain = AssetAnchorsManifest.model_validate(man_plain.model_dump(mode="json"))
            v_cited = AssetAnchorsManifest.model_validate(man_cited.model_dump(mode="json"))

            assert v_cited.spec_hash != v_plain.spec_hash
            assert v_cited.qa_checks.overflow_x_px == 0, f"{template_name} x-overflow"
            assert v_cited.qa_checks.overflow_y_px == 0, f"{template_name} y-overflow"
            # Citation footer must add zero extra data-anchor keys
            assert set(v_cited.anchors) == set(v_plain.anchors)
            # Citation footer must add positive vertical height vs. citation-less card
            assert v_cited.canvas_px.height > v_plain.canvas_px.height
            assert v_cited.canvas_px.physical_height > v_plain.canvas_px.physical_height

            with Image.open(tmp_path / rec_plain.png_path) as im_plain:
                assert im_plain.getpixel((0, 0))[3] == 0
            with Image.open(tmp_path / rec_cited.png_path) as im_cited:
                assert im_cited.mode == "RGBA"
                assert im_cited.getpixel((0, 0))[3] == 0
                assert im_cited.size == (
                    v_cited.canvas_px.physical_width,
                    v_cited.canvas_px.physical_height,
                )
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# v1.0.0 Regression Tests (P0-3 update_project & P1-7 Windows d2.exe / MPL close)
# ---------------------------------------------------------------------------


def test_find_d2_binary_windows_venv_exe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    scripts_dir = tmp_path / "venv" / "Scripts"
    scripts_dir.mkdir(parents=True)
    fake_py = scripts_dir / "python.exe"
    fake_py.write_bytes(b"")
    fake_d2_exe = scripts_dir / "d2.exe"
    fake_d2_exe.write_bytes(b"")

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setattr(sys, "executable", str(fake_py))

    monkeypatch.setattr(sys, "platform", "win32")
    assert ra._find_d2_binary() == str(fake_d2_exe)

    # On non-Windows platforms, only `d2` (not `d2.exe`) should match
    monkeypatch.setattr(sys, "platform", "linux")
    assert ra._find_d2_binary() is None
    fake_d2_unix = scripts_dir / "d2"
    fake_d2_unix.write_bytes(b"")
    assert ra._find_d2_binary() == str(fake_d2_unix)


def test_matplotlib_closes_figure_on_build_and_save_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.close("all")
    assert plt.get_fignums() == []

    templates_dir = ra.resolve_templates_dir()
    fonts_dir = ra.resolve_fonts_dir()

    # 1. Error during heatmap construction (missing 'values' key)
    with pytest.raises(KeyError):
        ra._render_mpl_chart_asset(
            spec={"chart_type": "heatmap"},
            width_px=600,
            dpr=2,
            out_png=tmp_path / "bad_heatmap.png",
            templates_dir=templates_dir,
            fonts_dir=fonts_dir,
        )
    assert plt.get_fignums() == [], "Heatmap build error leaked an open Matplotlib figure"

    # 2. Error during multi_panel_bar_line construction (missing series 'x')
    with pytest.raises(KeyError):
        ra._render_mpl_chart_asset(
            spec={
                "chart_type": "multi_panel_bar_line",
                "panels": [{"kind": "line", "series": [{"y": [1, 2]}]}],
            },
            width_px=600,
            dpr=2,
            out_png=tmp_path / "bad_multi.png",
            templates_dir=templates_dir,
            fonts_dir=fonts_dir,
        )
    assert plt.get_fignums() == [], "Multi-panel build error leaked an open Matplotlib figure"

    # 3. Unsupported chart_type
    with pytest.raises(ra.AssetRenderError):
        ra._render_mpl_chart_asset(
            spec={"chart_type": "nonexistent_chart"},
            width_px=600,
            dpr=2,
            out_png=tmp_path / "bad_type.png",
            templates_dir=templates_dir,
            fonts_dir=fonts_dir,
        )
    assert plt.get_fignums() == [], "Unsupported chart_type leaked an open Matplotlib figure"

    # 4. Error during fig.savefig()
    from matplotlib.figure import Figure

    def _boom_savefig(self: Figure, *_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated disk full during savefig")

    monkeypatch.setattr(Figure, "savefig", _boom_savefig)
    with pytest.raises(RuntimeError, match="simulated disk full"):
        ra._render_mpl_chart_asset(
            spec={
                "chart_type": "heatmap",
                "values": [[0.1, 0.9], [0.4, 0.6]],
            },
            width_px=600,
            dpr=2,
            out_png=tmp_path / "boom_save.png",
            templates_dir=templates_dir,
            fonts_dir=fonts_dir,
        )
    assert plt.get_fignums() == [], "savefig error leaked an open Matplotlib figure"


def test_render_workspace_assets_update_project_false_preserves_project_json(
    tmp_path: Path,
) -> None:
    import json
    from datetime import UTC, datetime

    from schemas import (
        ProjectManifest,
        SceneManifestEntry,
        load_project_manifest,
        save_project_manifest,
    )

    scene_id = "scene_01_chart"
    now = datetime(2026, 12, 30, 0, 0, 0, tzinfo=UTC)
    proj_path = tmp_path / "project.json"
    save_project_manifest(
        ProjectManifest(
            book_id="test_book",
            chapter_id="ch04_test",
            chapter_title="Test Chapter",
            created_at=now,
            updated_at=now,
            scenes={
                scene_id: SceneManifestEntry(
                    scene_id=scene_id,
                    scene_index=1,
                    audio_manifest_path=f"03_audio/{scene_id}_audio_manifest.json",
                    code_path=f"04_scenes/{scene_id}/scene.py",
                    status="audio_ready",
                )
            },
        ),
        proj_path,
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
                        "assets": [
                            {
                                "asset_id": "mini_heatmap",
                                "producer": "mpl_chart",
                                "width_px": 500,
                                "dpr": 2,
                                "expected_anchors": ["plot_area", "cell_0_0"],
                                "spec": {
                                    "chart_type": "heatmap",
                                    "height_px": 300,
                                    "values": [[0.2, 0.8], [0.5, 0.5]],
                                },
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    before_bytes = proj_path.read_bytes()
    summary = ra.render_workspace_assets(
        tmp_path,
        scenes_arg=scene_id,
        update_project=False,
    )
    assert summary["scenes"][scene_id]["count"] == 1
    assert (tmp_path / "04_scenes" / scene_id / "assets" / "asset_index.json").is_file()
    assert (tmp_path / "04_scenes" / scene_id / "assets" / "mini_heatmap.png").is_file()
    assert proj_path.read_bytes() == before_bytes, (
        "render_workspace_assets(update_project=False) must never mutate project.json"
    )

    # Now verify update_project=True DOES update project.json cleanly (and hits cache)
    ra.render_workspace_assets(tmp_path, scenes_arg=scene_id, update_project=True)
    updated = load_project_manifest(proj_path)
    assert updated.scenes[scene_id].assets_bundle_hash is not None
    assert updated.scenes[scene_id].status == "assets_ready"
    assert "mini_heatmap" in updated.scenes[scene_id].assets
