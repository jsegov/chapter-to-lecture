"""Offline tests for Milestone 3C (Dual-Mode Zero-Dep HTML Explorable Compiler & QA Gate)."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import export_explorable as ee
import render_assets as ra
import run_experiments
import schemas


def _make_verified_ch4_experiment(out_path: Path) -> schemas.ExperimentArtifact:
    """Build a valid SHA-256 verified ``ch4_eval_experiment`` ``ExperimentArtifact`` JSON."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    xs = [round(0.50 + i * 0.01, 2) for i in range(49)]
    po_fixed = 0.905
    pe_vals: list[float] = []
    kap_vals: list[float] = []
    for p in xs:
        q = p * 0.95 + (1.0 - p) * 0.05
        pe = q * q + (1.0 - q) * (1.0 - q)
        kap = (po_fixed - pe) / (1.0 - pe)
        pe_vals.append(round(pe, 6))
        kap_vals.append(round(kap, 6))

    placeholder_sha = "sha256:" + ("0" * 64)
    draft = schemas.ExperimentArtifact(
        exp_id="ch4_eval_experiment",
        title="Collaborative Eval: Skew Paradox & 3-Rater CRM Panel",
        hypothesis="98/2 skew inflates P_e to 0.873 and collapses Cohen's kappa to 0.251.",
        domain="ai_ml_evals",
        source_type="llm_simulated_raters",
        epistemic_disclosure_required=True,
        disclosure_note=(
            "Simulated 3-persona LLM raters on 6 Real Estate CRM traces; "
            "empirical demonstration only, not human annotators."
        ),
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
                "trace_name": "Trace #11 — Investor Cap Rate Filter",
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
                "trace_name": "Trace #23 — Investor Duplex (Disputed)",
                "status": "SPLIT",
                "excerpt": "Strong rental yield; fenced backyard is a nice bonus for families.",
                "clash": "fenced backyard is a nice bonus",
                "raters": ["M1: PASS", "M2: FAIL", "M3: PASS"],
                "kappa": 0.43,
                "precision": 0.58,
                "fpr": 0.38,
            },
            {
                "id": "T03",
                "trace_name": "Trace #29 — Hallucinated HOA Waiver",
                "status": "FAIL",
                "excerpt": "Assures buyer of zero HOA dues despite documented $615/mo fee.",
                "clash": "zero HOA dues",
                "raters": ["M1: FAIL", "M2: FAIL", "M3: FAIL"],
                "kappa": 0.55,
                "precision": 0.75,
                "fpr": 0.25,
            },
        ],
        series={
            "p": xs,
            "cohens_kappa": kap_vals,
            "chance_pe": pe_vals,
            "observed_po": [po_fixed for _ in xs],
        },
        created_at=datetime(2027, 1, 1, 4, 34, 22, tzinfo=UTC),
        artifact_sha256=placeholder_sha,
    )
    real_sha = schemas.compute_experiment_artifact_sha256(draft)
    verified = draft.model_copy(update={"artifact_sha256": real_sha})
    schemas.save_json_atomic(out_path, verified)
    return verified


def _build_explorable_workspace(
    tmp_path: Path,
    *,
    include_plate_scrubber: bool = True,
) -> Path:
    book_dir = tmp_path / "evals_book"
    ws = book_dir / "ch04_explorable_fixture"
    (ws / "02_pedagogy" / "experiments").mkdir(parents=True, exist_ok=True)
    (ws / "04_scenes" / "scene_01_intro" / "assets").mkdir(parents=True, exist_ok=True)
    (ws / "05_output").mkdir(parents=True, exist_ok=True)

    _make_verified_ch4_experiment(ws / "02_pedagogy" / "experiments" / "ch4_eval_experiment.json")

    if include_plate_scrubber:
        # Write 1280x720 before/after layer plates to verify <= 960px BICUBIC downscaling
        for idx, col in ((0, (24, 52, 86)), (1, (36, 98, 76))):
            arr = np.zeros((720, 1280, 3), dtype=np.uint8)
            arr[:, :, :] = col
            arr[180:540, 320:960, :] = (88, 196, 221) if idx == 0 else (131, 193, 103)
            Image.fromarray(arr, mode="RGB").save(
                ws / "04_scenes" / "scene_01_intro" / "assets" / f"duplex_layer_{idx}.png",
                format="PNG",
            )

    storyboard = schemas.DirectorStoryboard(
        book_id="evals_for_ai_engineers",
        chapter_id="ch04_explorable_fixture",
        lesson_id="collaborative_eval_alignment",
        title="How Engineering Teams Agree on AI Quality",
        running_example="Real-estate investor duplex listing scored by three reviewers on Client Persona Match.",
        target_duration_sec=600,
        symbol_palette={
            "kappa": schemas.SymbolPaletteEntry(
                hex="#93D2EC",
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
                title="Why Teams Clash on AI Quality",
                chapter_marker_label="1. Why Teams Clash on AI Quality",
                visual_modality="manim_editorial",
                estimated_duration_sec=180.0,
                active_palette_keys=["kappa"],
                source_grounding=schemas.SourceGrounding(source_pages=[1]),
                canvas_entry_state="Warm chalkboard stage",
                canvas_exit_state="Duplex verdict card",
                audio_manifest_ref="03_audio/scene_01_intro_audio_manifest.json",
                experiment_ref="ch4_eval_experiment",
                beats=[
                    schemas.StoryboardBeat(
                        beat_id="s01_b01",
                        tts_chunk_id="s01_chunk_01",
                        pedagogical_intent="Introduce 2-to-1 rater clash",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text="Two reviewers said pass and one said fail. What breaks if you just take majority vote?",
                            caption_text="Two reviewers said PASS and one said FAIL. What breaks if you take majority vote?",
                            style_cue="wonder",
                            pause_and_ponder=True,
                            estimated_speech_sec=8.0,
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
                scene_id="scene_04_kappa_skew",
                scene_index=2,
                act="act3_visual_discovery",
                title="Cohen's Kappa and the Skew Paradox",
                chapter_marker_label="2. Cohen's Kappa & the Skew Paradox",
                visual_modality="manim",
                estimated_duration_sec=240.0,
                active_palette_keys=["kappa"],
                source_grounding=schemas.SourceGrounding(source_pages=[2]),
                canvas_entry_state="Unit square",
                canvas_exit_state="Collapsed kappa readout",
                audio_manifest_ref="03_audio/scene_04_kappa_skew_audio_manifest.json",
                experiment_ref="ch4_eval_experiment",
                explorable_widget="kappa_chance_explorer",
                beats=[
                    schemas.StoryboardBeat(
                        beat_id="s04_b01",
                        tts_chunk_id="s04_chunk_01",
                        pedagogical_intent="Explain P_e chance agreement",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text="Chance agreement climbs rapidly when one class dominates.",
                            caption_text="Chance agreement climbs rapidly when one class dominates.",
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

    # Assembly report with exact chapter timestamps
    (ws / "05_output" / "assembly_report.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "chapters": [
                    {
                        "title": "1. Why Teams Clash on AI Quality",
                        "start_frame": 0,
                        "end_frame": 4606,
                        "start_ms": 0,
                        "end_ms": 153533,
                    },
                    {
                        "title": "2. Cohen's Kappa & the Skew Paradox",
                        "start_frame": 4606,
                        "end_frame": 10057,
                        "start_ms": 699000,
                        "end_ms": 950000,
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    (ws / "05_output" / "youtube_publish_pack.md").write_text(
        "# YouTube Publish Pack\n\n"
        "<!-- CTL_SPEC3_EXPLORABLE_LINK -->\n"
        "<!-- CTL_SPEC3_SHORTS_LINKS -->\n",
        encoding="utf-8",
    )
    return ws


# ---------------------------------------------------------------------------
# 1. Selective Vendor Inlining, Experiment SHA-256 Tamper Guard & Scope Rules
# ---------------------------------------------------------------------------


def test_selective_vendor_libs_never_dumps_unused_three_or_xterm() -> None:
    libs = ee.select_required_vendor_libs(
        ["kappa_chance_explorer", "eval_harness_replay", "sim_playground_canvas"]
    )
    assert "ctl" in libs
    assert "katex" in libs
    assert "three" not in libs
    assert "xterm" not in libs


def test_tampered_experiment_artifact_rejected_by_sha256_gate(tmp_path: Path) -> None:
    ws = _build_explorable_workspace(tmp_path, include_plate_scrubber=False)
    exp_path = ws / "02_pedagogy" / "experiments" / "ch4_eval_experiment.json"
    data = json.loads(exp_path.read_text(encoding="utf-8"))
    data["metrics"]["email_85_80_kappa"] = 0.9999  # Tamper without updating artifact_sha256
    exp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    with pytest.raises(run_experiments.ExperimentIntegrityError):
        ee.export_explorable(ws, skip_qa=True)


# ---------------------------------------------------------------------------
# 2. Full Single-File Compile + Dual-Viewport Playwright QA + EXPLORABLE_PRESET_MATH
# ---------------------------------------------------------------------------


def test_export_explorable_dual_viewport_qa_preset_math_and_patch_youtube_id(
    tmp_path: Path,
) -> None:
    ws = _build_explorable_workspace(tmp_path, include_plate_scrubber=True)
    res = ee.export_explorable(ws, youtube_id="YOUR_VIDEO_ID", skip_qa=False)

    out_html = Path(res["out_path"])
    preview_png = ws / "05_output" / "explorable_preview.png"
    assert out_html.is_file()
    assert preview_png.is_file() and preview_png.stat().st_size > 5_000

    # Strict <= 2.5 MB single-file budget & selective vendor inlining
    assert res["within_2_5mb_cap"] is True
    assert res["size_bytes"] <= ee.MAX_SINGLE_FILE_BYTES
    assert "three" not in res["vendor_libs_included"]
    assert "xterm" not in res["vendor_libs_included"]
    assert "ch4_eval_experiment" in res["experiments_verified"]
    assert "kappa_chance_explorer" in res["mounted_widgets"]
    assert "eval_harness_replay" in res["mounted_widgets"]
    assert "sim_playground_canvas" in res["mounted_widgets"]

    # Verify HTML content invariants
    html_text = out_html.read_text(encoding="utf-8")
    assert 'id="ctl-explorable-data"' in html_text
    assert 'window.__ctlMode = "interactive"' in html_text
    assert "https://youtu.be/YOUR_VIDEO_ID?t=699" in html_text
    assert "Epistemic Honesty Note" in html_text
    assert "Simulated 3-persona LLM raters" in html_text
    assert "$0 YouTube Podcasts Playlist Tip" in html_text
    # Zero unused heavy libs dumped
    assert "THREE.WebGLRenderer" not in html_text
    assert "@xterm/xterm" not in html_text
    # Zero rejected derivatives (Reveal.js / PDF slides / Anki / RSS)
    assert "reveal.js" not in html_text.lower()
    assert ".apkg" not in html_text.lower()

    # Verify dual-viewport Playwright QA gate results (Desktop 1280x900 + Mobile 390x844)
    qa = res["qa_report"]
    assert qa is not None and qa["passed"] is True
    for vp_name in ("desktop", "mobile"):
        vp = qa["viewports"][vp_name]
        assert vp["passed"] is True, vp
        assert vp["external_requests"] == []
        assert vp["console_errors"] == []
        assert vp["page_errors"] == []
        assert vp["overflow_x_px"] == 0
        assert vp["overlaps"] == []
        assert vp["ctl_mode"] == "interactive"
        assert vp["widget_id"] == "kappa_chance_explorer"

        # EXPLORABLE_PRESET_MATH assertions within 0.005
        pm = vp["preset_math"]
        assert pm["passed"] is True
        email = pm["presets"]["email_85_80"]
        assert abs(email["pe_val"] - 0.710) <= 0.005
        assert abs(email["kappa_val"] - 0.48) <= 0.005
        skew = pm["presets"]["skew_98_2"]
        assert abs(skew["pe_val"] - 0.873) <= 0.005
        assert abs(skew["kappa_val"] - 0.25) <= 0.005

    # Verify --patch-youtube-id rewrites YOUR_VIDEO_ID links AND populates CTL_SPEC3_EXPLORABLE_LINK
    pack_before = (ws / "05_output" / "youtube_publish_pack.md").read_text(encoding="utf-8")
    assert ee.EXPLORABLE_MARKER in pack_before

    patch_res = ee.patch_youtube_id(
        ws,
        "AbCdEf12345",
        explorable_url="https://example.github.io/evals/ch04/",
    )
    assert patch_res["patched"] is True
    assert patch_res["links_updated"] >= 3
    assert patch_res["publish_pack_updated"] is True

    patched_html = out_html.read_text(encoding="utf-8")
    assert "YOUR_VIDEO_ID" not in patched_html
    assert "https://youtu.be/AbCdEf12345?t=699" in patched_html

    pack_after = (ws / "05_output" / "youtube_publish_pack.md").read_text(encoding="utf-8")
    assert "CTL_SPEC3_EXPLORABLE_LINK_START" in pack_after
    assert "https://example.github.io/evals/ch04/" in pack_after
    assert "https://youtu.be/AbCdEf12345?t=0" in pack_after

    # Invalid YouTube ID rejected cleanly
    with pytest.raises(ee.ExplorableExportError):
        ee.patch_youtube_id(ws, "short_id")

    # Assert zero Reveal.js / PDF slide deck / Anki / RSS files emitted under 05_output/
    emitted_files = [p.name.lower() for p in (ws / "05_output").rglob("*") if p.is_file()]
    for name in emitted_files:
        assert not name.endswith((".pdf", ".apkg", ".rss", ".xml"))
        assert "reveal" not in name
        assert "anki" not in name


# ---------------------------------------------------------------------------
# 3. Optional Multi-File `--static-dir` Fallback Mode (Hook 7.3)
# ---------------------------------------------------------------------------


def test_export_explorable_static_dir_bundle_passes_zero_network_qa(tmp_path: Path) -> None:
    ws = _build_explorable_workspace(tmp_path, include_plate_scrubber=False)
    static_dir = tmp_path / "static_bundle"

    renderer = ra.PlaywrightCardRenderer()
    try:
        res = ee.export_explorable(
            ws,
            youtube_id="XyZ_9876543",
            static_dir=static_dir,
            skip_qa=False,
            renderer=renderer,
        )
    finally:
        renderer.close()

    assert res["static_mode"] is True
    assert (static_dir / "index.html").is_file()
    assert (static_dir / "assets" / "tokens.css").is_file()
    assert res["qa_report"]["passed"] is True
    assert res["qa_report"]["viewports"]["desktop"]["external_requests"] == []
    assert res["qa_report"]["viewports"]["mobile"]["external_requests"] == []
    assert res["publish_pack_updated"] is True


def test_export_explorable_cli_json_and_patch_entrypoint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = _build_explorable_workspace(tmp_path, include_plate_scrubber=False)
    rc1 = ee.main(["--workspace", str(ws), "--skip-qa", "--json"])
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["ok"] is True
    assert Path(out1["out_path"]).is_file()

    rc2 = ee.main(["--workspace", str(ws), "--patch-youtube-id", "QwErTy12345", "--json"])
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["ok"] is True
    assert out2["patched"] is True
    assert out2["youtube_id"] == "QwErTy12345"
    assert out2["publish_pack_updated"] is True
