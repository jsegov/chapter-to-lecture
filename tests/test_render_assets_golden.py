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


def test_mplstyle_parses_cleanly_with_dark_palette(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    import matplotlib as mpl

    style_path = REPO_ROOT / "skills" / "chapter-to-lecture" / "templates" / "3b1b_dark.mplstyle"
    with caplog.at_level(logging.WARNING, logger="matplotlib"):
        rc = mpl.rc_params_from_file(str(style_path), use_default_template=False)

    bad_msgs = [r.message for r in caplog.records if "Bad value" in r.getMessage()]
    assert not bad_msgs, f"3b1b_dark.mplstyle emitted Matplotlib parse warnings: {bad_msgs}"
    assert rc["text.color"].lower() in ("#ffffff", "ffffff")
    assert rc["axes.facecolor"].lower() in ("#0b0e14", "0b0e14")
    assert rc["axes.labelcolor"].lower() in ("#e6edf3", "e6edf3")
    assert rc["xtick.color"].lower() in ("#bbbbbb", "bbbbbb")
