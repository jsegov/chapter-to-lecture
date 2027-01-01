"""Offline unit & subprocess integration tests for Phase 2 schemas, hashes & Stage 2b Lab."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, get_args

import pytest
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
SCHEMAS_PY = SCRIPTS_DIR / "schemas.py"
RUN_EXPERIMENTS_PY = SCRIPTS_DIR / "run_experiments.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import run_experiments
import schemas

SHA_1 = "sha256:" + "1" * 64
SHA_2 = "sha256:" + "2" * 64
SHA_3 = "sha256:" + "3" * 64
SHA_4 = "sha256:" + "4" * 64
SHA_5 = "sha256:" + "5" * 64
SHA_6 = "sha256:" + "6" * 64
SHA_7 = "sha256:" + "7" * 64
SHA_8 = "sha256:" + "8" * 64
SHA_9 = "sha256:" + "9" * 64
SAMPLE_TS = datetime(2027, 1, 1, 2, 0, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------


def _make_reference_plates() -> dict[str, dict[str, Any]]:
    return {
        "ref_world_campus": {
            "plate_id": "ref_world_campus",
            "path": "visual_bible/ref_world_campus.png",
            "sha256": SHA_1,
            "role": "Warm Chalkboard campus world anchor",
            "transparent_rgba": False,
            "width_px": 2048,
            "height_px": 1152,
        },
        "ref_metaphor_object": {
            "plate_id": "ref_metaphor_object",
            "path": "visual_bible/ref_metaphor_object.png",
            "sha256": SHA_2,
            "role": "Metaphor object RGBA anchor",
            "transparent_rgba": True,
            "width_px": 2048,
            "height_px": 2048,
        },
        "ref_human_cast": {
            "plate_id": "ref_human_cast",
            "path": "visual_bible/ref_human_cast.png",
            "sha256": SHA_3,
            "role": "Diverse editorial human cast RGBA anchor",
            "transparent_rgba": True,
            "width_px": 2048,
            "height_px": 1536,
        },
        "ref_backdrop_texture": {
            "plate_id": "ref_backdrop_texture",
            "path": "visual_bible/ref_backdrop_texture.png",
            "sha256": SHA_4,
            "role": "Deterministic warm chalkboard backdrop",
            "transparent_rgba": False,
            "width_px": 1920,
            "height_px": 1080,
        },
    }


def _make_visual_bible_dict() -> dict[str, Any]:
    plates = _make_reference_plates()
    style_lock = schemas.VisualBibleStyleLock()
    palette = schemas.default_visual_bible_palette("warm_chalkboard")
    digest = schemas.compute_visual_bible_sha256(
        aesthetic_preset="warm_chalkboard",
        palette_hex=palette,
        style_lock=style_lock,
        reference_plates=plates,
        model_id="gemini-nano-banana-3",
    )
    return {
        "schema_version": "1.0",
        "book_id": "evals_for_ai_engineers",
        "aesthetic_preset": "warm_chalkboard",
        "palette_hex": palette,
        "style_lock": style_lock.model_dump(mode="json"),
        "reference_plates": plates,
        "style_contact_sheet_path": "visual_bible/style_contact_sheet.png",
        "approved": True,
        "model_id": "gemini-nano-banana-3",
        "created_at": SAMPLE_TS.isoformat(),
        "updated_at": None,
        "visual_bible_sha256": digest,
    }


def _make_experiment_artifact_dict(
    *,
    exp_id: str = "skew_paradox_sim",
    source_type: str = "deterministic_python_sim",
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": "1.0",
        "exp_id": exp_id,
        "title": "Prevalence Skew Paradox Sweep",
        "hypothesis": "High raw agreement masks collapsing Cohen's kappa under base-rate skew.",
        "domain": "cs_ml_engineering",
        "source_type": source_type,
        "epistemic_disclosure_required": source_type == "llm_simulated_raters",
        "disclosure_note": (
            "Simulated multi-model raters; not human annotators."
            if source_type == "llm_simulated_raters"
            else None
        ),
        "script_path": f"02_pedagogy/experiments/{exp_id}.py",
        "script_sha256": SHA_1,
        "seed": 42,
        "prompts_sha256": None,
        "parameters": {"n_trials": 5000, "p_grid": [0.5, 0.95]},
        "metrics": metrics if metrics is not None else {"po": 0.92, "pe": 0.873, "kappa": 0.37},
        "traces": [{"trace_id": "T01", "rater_a": "PASS", "rater_b": "FAIL"}],
        "series": {"prevalence": [0.5, 0.8, 0.95], "kappa": [0.81, 0.62, 0.25]},
        "summary_tables": [{"p": 0.95, "po": 0.92, "kappa": 0.25}],
        "sanity_assertions": [
            {
                "name": "kappa_drops_under_skew",
                "passed": True,
                "expected": "kappa(0.95) < kappa(0.50)",
                "actual": "0.25 < 0.81",
            }
        ],
    }
    sha = schemas.compute_experiment_artifact_sha256(base)
    return {
        **base,
        "cost_ledger": {
            "api_calls": 0,
            "models_used": [],
            "input_tokens": 0,
            "output_tokens": 0,
            "thinking_tokens": 0,
            "estimated_usd": 0.0,
            "wall_time_s": 0.12,
        },
        "created_at": SAMPLE_TS.isoformat(),
        "artifact_sha256": sha,
    }


def _make_critic_report_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "stage": "draft_screen",
        "media_path": "05_output/lecture_draft.mp4",
        "media_sha256": SHA_2,
        "tier0_decisions": {
            "has_unpacked_namedrop": 0.04,
            "visual_dynamism": 3.12,
            "hook_first_30s_strength": 3.45,
        },
        "student_quiz_score": 92.5,
        "student_quiz_gaps": [],
        "visual_honesty_decorative_pct": 12.5,
        "ast_zoom_windows": [
            {
                "scene_id": "scene_02_kappa_prism",
                "start_s": 120.0,
                "end_s": 145.0,
                "reason": "SafeAxes",
            }
        ],
        "findings": [
            {
                "finding_id": "f_001",
                "stage": "draft_tier2_zoom",
                "severity": "HIGH",
                "category": "visual_geometry",
                "start_s": 124.0,
                "end_s": 128.5,
                "scene_id": "scene_02_kappa_prism",
                "beat_id": "s02_b04",
                "summary": "Axis tick label clips right margin by 4px.",
                "evidence": "2fps HIGH crop at 125.0s and 127.0s confirms persistent clip.",
                "verified": True,
                "suppressed_reason": None,
                "actionability": "auto_fix_objective",
            },
            {
                "finding_id": "f_002",
                "stage": "draft_tier1",
                "severity": "GREAT",
                "category": "protected_great",
                "start_s": 180.0,
                "end_s": 196.0,
                "scene_id": "scene_02_kappa_prism",
                "beat_id": "s02_b07",
                "summary": "Clear plain-English headroom read of (P_o - P_e)/(1 - P_e).",
                "evidence": "Formula double-read paced cleanly over 16s.",
                "verified": True,
                "suppressed_reason": None,
                "actionability": "protected_keep",
            },
        ],
        "cost_usd": 0.34,
        "cached_input_tokens": 96_000,
        "total_input_tokens": 148_000,
        "wall_time_s": 78.4,
        "cp2_digest_path": "05_output/critic_cp2_digest.md",
        "created_at": SAMPLE_TS.isoformat(),
    }


def _make_project_manifest_on_disk(workspace: Path) -> Path:
    manifest = schemas.ProjectManifest(
        book_id="evals_for_ai_engineers",
        chapter_id="ch04_eval",
        chapter_title="Collaborative Evaluation Practices",
        created_at=SAMPLE_TS,
        updated_at=SAMPLE_TS,
    )
    return schemas.save_project_manifest(manifest, workspace)


# ---------------------------------------------------------------------------
# 1. Phase 2 Schemas, Closed Literals & SCHEMA_REGISTRY
# ---------------------------------------------------------------------------


def test_phase2_closed_literals_and_backward_compatible_defaults() -> None:
    # Milestone 2C producers & templates
    assert "omni_video" in get_args(schemas.AssetProducer)
    assert "normal_relight" in get_args(schemas.AssetProducer)
    for tmpl in (
        "eval_harness_replay",
        "sim_playground_canvas",
        "world_map_flyin",
        "normal_relight_stage",
    ):
        assert tmpl in get_args(schemas.HtmlMotionTemplate)

    # ProjectConfig.music_mode defaults to legacy_crossfade & preserves legacy dict equality
    cfg = schemas.ProjectConfig()
    assert cfg.music_mode == "legacy_crossfade"
    cfg_vertical = schemas.ProjectConfig(music_mode="vertical_stems")
    assert cfg_vertical.music_mode == "vertical_stems"
    with pytest.raises(ValidationError):
        schemas.ProjectConfig(music_mode="invalid_mode")  # type: ignore[arg-type]

    # VideoOverlaySpec defaults: strip_audio=True, apply_book_lut=False
    ov = schemas.VideoOverlaySpec(
        asset_id="omni_morph_duplex",
        mp4_path="04_scenes/scene_01_hook/assets/omni_morph_duplex.mp4",
        start_frame=0,
        end_frame=90,
        rect_px=(0, 0, 1920, 1080),
    )
    assert ov.strip_audio is True
    assert ov.apply_book_lut is False
    ov_lut = ov.model_copy(update={"apply_book_lut": True, "strip_audio": False})
    assert schemas.VideoOverlaySpec.model_validate_json(ov_lut.model_dump_json()) == ov_lut

    # SfxEventManifest optional ambient_clips
    sfx = schemas.SfxEventManifest(
        scene_id="scene_01_hook",
        ambient_clips=[
            schemas.AmbientAudioClip(
                asset_id="cold_open_omni",
                wav_path="04_scenes/scene_01_hook/assets/cold_open_omni_ambient.wav",
                start_frame=0,
                end_frame=120,
                volume_db=-6.0,
                beat_id="s01_b01",
            )
        ],
    )
    assert len(sfx.ambient_clips) == 1
    with pytest.raises(ValidationError, match="end_frame"):
        schemas.AmbientAudioClip(
            asset_id="bad_clip",
            wav_path="a.wav",
            start_frame=50,
            end_frame=50,
        )

    # AssetSpec optional data_ref
    asset_default = schemas.AssetSpec(
        asset_id="eval_replay",
        producer="html_motion",
        template="eval_harness_replay",
        spec={"duration_s": 25.0},
    )
    assert asset_default.data_ref is None
    asset_with_ref = schemas.AssetSpec(
        asset_id="eval_replay",
        producer="html_motion",
        template="eval_harness_replay",
        spec={"duration_s": 25.0},
        data_ref="02_pedagogy/experiments/skew_paradox_sim.json",
    )
    assert asset_with_ref.data_ref == "02_pedagogy/experiments/skew_paradox_sim.json"

    # StageStates & TelemetrySummary Phase 2 defaults and compatibility aliases
    st = schemas.StageStates()
    assert st.experiments.status == "pending"
    assert st.stage_2b_experiments == st.experiments
    st_alias = schemas.StageStates.model_validate({"stage_2b_experiments": {"status": "done"}})
    assert st_alias.experiments.status == "done"
    assert st_alias.stage_2b_experiments.status == "done"

    tel = schemas.TelemetrySummary()
    assert tel.experiments_api_calls == 0
    assert tel.experiments_estimated_usd == 0.0
    assert tel.experiments_usd == 0.0
    tel_alias = schemas.TelemetrySummary.model_validate(
        {"experiments_api_calls": 12, "experiments_usd": 0.045}
    )
    assert tel_alias.experiments_api_calls == 12
    assert tel_alias.experiments_estimated_usd == pytest.approx(0.045)
    assert tel_alias.experiments_usd == pytest.approx(0.045)
    with pytest.raises(ValidationError):
        schemas.TelemetrySummary(experiments_estimated_usd=-0.01)


def test_experiment_artifact_schema_sha_stability_and_registry(tmp_path: Path) -> None:
    payload = _make_experiment_artifact_dict()
    art = schemas.ExperimentArtifact.model_validate(payload)
    assert art.exp_id == "skew_paradox_sim"
    assert art.experiment_id == "skew_paradox_sim"
    assert schemas.verify_experiment_artifact_sha256(art) is True

    # Volatile metadata (created_at, cost_ledger) does NOT alter artifact_sha256
    art_later = art.model_copy(
        update={
            "created_at": SAMPLE_TS + timedelta(days=3),
            "cost_ledger": schemas.ExperimentCostLedger(wall_time_s=9.87, estimated_usd=0.0),
        }
    )
    assert schemas.compute_experiment_artifact_sha256(art_later) == art.artifact_sha256

    # Mutating metrics invalidates artifact_sha256
    tampered = art.model_copy(update={"metrics": {"po": 0.99, "pe": 0.873, "kappa": 0.99}})
    assert schemas.verify_experiment_artifact_sha256(tampered) is False

    # Alias experiment_id accepted on input validation
    alias_payload = dict(payload)
    alias_payload["experiment_id"] = alias_payload.pop("exp_id")
    art_alias = schemas.ExperimentArtifact.model_validate(alias_payload)
    assert art_alias.exp_id == "skew_paradox_sim"

    # Extra field rejected (StrictModel)
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        schemas.ExperimentArtifact.model_validate({**payload, "rogue_key": 123})

    # ExperimentRefsManifest round-trip
    refs = schemas.ExperimentRefsManifest(
        scene_id="scene_02_kappa_prism",
        experiments=[
            schemas.ExperimentRefEntry(
                exp_id="skew_paradox_sim",
                artifact_path="02_pedagogy/experiments/skew_paradox_sim.json",
                artifact_sha256=art.artifact_sha256,
            )
        ],
    )
    assert schemas.ExperimentRefsManifest.model_validate_json(refs.model_dump_json()) == refs

    # SCHEMA_REGISTRY + CLI validate for all Phase 2 schemas
    critic_payload = _make_critic_report_dict()
    for kind, cls, data in [
        ("experiment_artifact", schemas.ExperimentArtifact, payload),
        ("experiment_refs", schemas.ExperimentRefsManifest, refs.model_dump(mode="json")),
        ("critic_audit_report", schemas.CriticAuditReport, critic_payload),
    ]:
        assert schemas.SCHEMA_REGISTRY[kind] is cls
        p = tmp_path / f"{kind}.json"
        p.write_text(json.dumps(data, indent=2), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(SCHEMAS_PY), "validate", kind, str(p), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"{kind} CLI failed: {proc.stdout} {proc.stderr}"
        assert json.loads(proc.stdout)["valid"] is True


def test_critic_finding_and_report_validation_bounds() -> None:
    report = schemas.CriticAuditReport.model_validate(_make_critic_report_dict())
    assert len(report.findings) == 2
    assert schemas.CriticAuditReport.model_validate_json(report.model_dump_json()) == report

    # Rejects end_s < start_s
    bad = _make_critic_report_dict()
    bad["findings"][0]["start_s"] = 50.0
    bad["findings"][0]["end_s"] = 49.5
    with pytest.raises(ValidationError, match="end_s"):
        schemas.CriticAuditReport.model_validate(bad)

    # Rejects out-of-range student_quiz_score
    bad_score = _make_critic_report_dict()
    bad_score["student_quiz_score"] = 105.0
    with pytest.raises(ValidationError):
        schemas.CriticAuditReport.model_validate(bad_score)


# ---------------------------------------------------------------------------
# 2. Milestone 2B Story World Models, Visual Bible Compat & Zero-Chapter Guard
# ---------------------------------------------------------------------------


def test_story_world_models_preserve_4_plate_visual_bible_compat_and_hash() -> None:
    assert schemas.WorldDistrictSpec is schemas.WorldDistrictRecord
    assert schemas.WorldPropRecord is schemas.RecurringPropRecord

    # Legacy 4-plate BookVisualBible validates cleanly with world_kit=None
    legacy_bible = schemas.BookVisualBible.model_validate(_make_visual_bible_dict())
    assert legacy_bible.world_kit is None
    legacy_sha = legacy_bible.visual_bible_sha256

    # Attach full WorldKitRecord: visual_bible_sha256 MUST stay bit-for-bit unchanged!
    district = schemas.WorldDistrictSpec(
        district_id="alignment_plaza",
        label="Alignment Plaza",
        stage_tag="STAGE 2B · ALIGNMENT PLAZA",
        center_norm=(0.48, 0.52),
        zoom_scale=2.42,
        accent_hex="#93D2EC",
        status="active",
        skyway_waypoints=[(0.22, 0.40), (0.48, 0.52), (0.74, 0.46)],
        chapter_id="ch04_eval",  # Internal slug linkage is allowed!
    )
    pose_curious = schemas.SilhouettePoseRecord(
        pose="curious",
        path="visual_bible/poses/pose_1_curious.png",
        sha256=SHA_5,
        rim_hex="#93D2EC",
        width_px=768,
        height_px=768,
        opaque_fraction=0.31,
        tight_bbox=schemas.NormalizedBox(x=0.22, y=0.12, w=0.56, h=0.78),
    )
    world_kit = schemas.WorldKitRecord(
        world_archetype="cyclic_lifecycle_campus",
        scope_mode="full_book",
        world_map_4k_path="visual_bible/ref_world_map_4k.png",
        world_map_4k_sha256=SHA_6,
        world_map_preview_path="visual_bible/ref_world_map_preview_1080p.png",
        world_map_dimensions=(5440, 3060),
        silhouette_sheet_path="visual_bible/cast_poses_rgba.png",
        silhouette_sheet_sha256=SHA_7,
        silhouette_poses={"curious": pose_curious},
        districts=[district],
        book_lut_cube_path="visual_bible/book_unifier.cube",
        book_lut_cube_sha256=SHA_8,
        approved=False,
    )
    wk_sha = schemas.compute_world_kit_sha256(world_kit)
    world_kit = world_kit.model_copy(update={"world_kit_sha256": wk_sha})

    # Flipping approved does not change compute_world_kit_sha256
    assert (
        schemas.compute_world_kit_sha256(world_kit.model_copy(update={"approved": True})) == wk_sha
    )
    # Changing LUT SHA does change compute_world_kit_sha256
    assert (
        schemas.compute_world_kit_sha256(
            world_kit.model_copy(update={"book_lut_cube_sha256": SHA_9})
        )
        != wk_sha
    )

    bible_with_world = legacy_bible.model_copy(update={"world_kit": world_kit})
    assert (
        schemas.BookVisualBible.model_validate_json(bible_with_world.model_dump_json())
        == bible_with_world
    )
    recomputed_vb_sha = schemas.compute_visual_bible_sha256(
        aesthetic_preset=bible_with_world.aesthetic_preset,
        palette_hex=bible_with_world.palette_hex,
        style_lock=bible_with_world.style_lock,
        reference_plates=bible_with_world.reference_plates,
        model_id=bible_with_world.model_id,
    )
    assert recomputed_vb_sha == legacy_sha

    # BookMemory with WorldBibleRegistry (including props alias & motif_colors)
    prop = schemas.WorldPropRecord(
        prop_id="real_estate_duplex",
        domain_role="Real-estate AI assistant running case",
        canonical_plate="visual_bible/props/real_estate_duplex.png",
        canonical_sha256=SHA_9,
        state_plates={"calibrated": "visual_bible/props/real_estate_duplex_calibrated.png"},
    )
    bm = schemas.BookMemory(
        book_id="evals_for_ai_engineers",
        book_title="Evals for AI Engineers",
        world_bible=schemas.WorldBibleRegistry(
            world_map_4k_path="visual_bible/ref_world_map_4k.png",
            silhouette_pose_dir="visual_bible/poses",
            districts={"alignment_plaza": district},
            recurring_case_props={"real_estate_duplex": prop},
            diegetic_motif_grammar={
                "primary": schemas.DiegeticMotifEntry(
                    color_name="primary",
                    hex="#93D2EC",
                    conceptual_meaning="Calibrated alignment criterion",
                    diegetic_material="Dry Hagoromo chalk sky-blue strokes",
                )
            },
            motif_colors={"primary": "#93D2EC", "positive": "#8DD4A0"},
        ),
    )
    assert bm.world_bible is not None
    assert bm.world_bible.props["real_estate_duplex"] == prop
    assert schemas.BookMemory.model_validate_json(bm.model_dump_json()) == bm


@pytest.mark.parametrize(
    ("bad_label", "bad_tag"),
    [
        ("Chapter 4 Plaza", "STAGE 2B · ALIGNMENT PLAZA"),
        ("chapter 12", "STAGE 2B · ALIGNMENT PLAZA"),
        ("Ch. 4: Evals", "STAGE 2B · ALIGNMENT PLAZA"),
        ("Ch.4 Hall", "STAGE 2B · ALIGNMENT PLAZA"),
        ("Ch 7 Foundry", "STAGE 2B · ALIGNMENT PLAZA"),
        ("Alignment Plaza", "CHAPTER 4 · ALIGNMENT PLAZA"),
        ("Alignment Plaza", "Ch. 4 · ALIGNMENT PLAZA"),
        ("Alignment Plaza", "ch04 · ALIGNMENT PLAZA"),
    ],
)
def test_world_district_rejects_chapter_number_leaks(bad_label: str, bad_tag: str) -> None:
    with pytest.raises(ValidationError, match="chapter numbers"):
        schemas.WorldDistrictRecord(
            district_id="alignment_plaza",
            label=bad_label,
            stage_tag=bad_tag,
            center_norm=(0.5, 0.5),
            chapter_id="ch04_eval",
        )


def test_world_district_allows_clean_domain_names_and_validates_coords() -> None:
    # Words ending in 'ch' before a number (e.g., 'Bench 2') are NOT chapter leaks
    clean = schemas.WorldDistrictRecord(
        district_id="bench_two_observatory",
        label="Bench 2 Observatory",
        stage_tag="CACHE TERRACE · STAGE 2",
        center_norm=(0.25, 0.75),
        zoom_scale=2.75,
        chapter_id="ch04_eval",
    )
    assert clean.label == "Bench 2 Observatory"

    # Out-of-bounds zoom_scale (> 2.75) and out-of-bounds center_norm rejected
    with pytest.raises(ValidationError):
        schemas.WorldDistrictRecord(
            district_id="too_zoomed",
            label="Alignment Plaza",
            stage_tag="ALIGNMENT PLAZA",
            center_norm=(0.5, 0.5),
            zoom_scale=2.90,
        )
    with pytest.raises(ValidationError, match="center_norm"):
        schemas.WorldDistrictRecord(
            district_id="bad_coords",
            label="Alignment Plaza",
            stage_tag="ALIGNMENT PLAZA",
            center_norm=(1.2, 0.5),
        )


# ---------------------------------------------------------------------------
# 3. Bit-for-Bit Legacy Hash Parity vs Phase 2 Additive Kwarg Reactivity
# ---------------------------------------------------------------------------


def test_phase2_hash_legacy_parity_and_additive_reactivity() -> None:
    # 3a. compute_storyboard_input_hash
    sb_legacy = schemas.canonical_sha256({"knowledge": SHA_1, "outline": SHA_2, "book_mem": SHA_3})
    assert (
        schemas.compute_storyboard_input_hash(
            knowledge_sha256=SHA_1, outline_sha256=SHA_2, book_memory_sha256=SHA_3
        )
        == sb_legacy
    )
    assert (
        schemas.compute_storyboard_input_hash(
            knowledge_sha256=SHA_1,
            outline_sha256=SHA_2,
            book_memory_sha256=SHA_3,
            experiments_bundle_sha256=None,
        )
        == sb_legacy
    )
    sb_exp1 = schemas.compute_storyboard_input_hash(
        knowledge_sha256=SHA_1,
        outline_sha256=SHA_2,
        book_memory_sha256=SHA_3,
        experiments_bundle_sha256=SHA_4,
    )
    sb_exp2 = schemas.compute_storyboard_input_hash(
        knowledge_sha256=SHA_1,
        outline_sha256=SHA_2,
        book_memory_sha256=SHA_3,
        experiments_bundle_sha256=SHA_5,
    )
    assert len({sb_legacy, sb_exp1, sb_exp2}) == 3

    # 3b. compute_asset_spec_hash (omitted/None/"" vs data_ref_sha256 reactivity)
    asset = {
        "asset_id": "eval_replay",
        "producer": "html_motion",
        "template": "eval_harness_replay",
        "spec": {"duration_s": 24.0},
        "width_px": 1920,
        "dpr": 2,
    }
    asset_legacy = schemas.canonical_sha256(
        {
            "producer": "html_motion",
            "template": "eval_harness_replay",
            "template_sha": SHA_1,
            "spec": {"duration_s": 24.0},
            "palette": {},
            "width_px": 1920,
            "dpr": 2,
            "fonts_sha": SHA_2,
        }
    )
    assert (
        schemas.compute_asset_spec_hash(
            asset, template_sha256=SHA_1, fonts_sha256=SHA_2, data_ref_sha256=None
        )
        == asset_legacy
    )
    assert (
        schemas.compute_asset_spec_hash(
            asset, template_sha256=SHA_1, fonts_sha256=SHA_2, data_ref_sha256=""
        )
        == asset_legacy
    )
    asset_data1 = schemas.compute_asset_spec_hash(
        asset,
        template_sha256=SHA_1,
        fonts_sha256=SHA_2,
        tokens_sha256=SHA_3,
        data_ref_sha256=SHA_4,
    )
    asset_data2 = schemas.compute_asset_spec_hash(
        asset,
        template_sha256=SHA_1,
        fonts_sha256=SHA_2,
        tokens_sha256=SHA_3,
        data_ref_sha256=SHA_5,
    )
    assert asset_data1 != asset_legacy
    assert asset_data2 != asset_data1

    # 3c. compute_render_input_hash (legacy parity + experiment_refs_sha256 + book_lut_sha256)
    render_legacy = schemas.canonical_sha256(
        {
            "code": SHA_1,
            "kit": SHA_2,
            "audio_manifest": SHA_3,
            "assets_bundle": SHA_4,
            "render_cfg": {
                "fps": 30,
                "resolution": [1920, 1080],
                "math_engine": "typst",
                "saturation_boost": 1.0,
                "quality": "final_1080p30",
            },
        }
    )
    assert (
        schemas.compute_render_input_hash(
            code_sha256=SHA_1,
            lecture_kit_sha256=SHA_2,
            audio_manifest_sha256=SHA_3,
            assets_bundle_sha256=SHA_4,
            experiment_refs_sha256=None,
            book_lut_sha256=None,
        )
        == render_legacy
    )
    r_exp = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        experiment_refs_sha256=SHA_5,
    )
    r_lut = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        book_lut_sha256=SHA_6,
    )
    r_both = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        experiment_refs_sha256=SHA_5,
        book_lut_sha256=SHA_6,
    )
    assert len({render_legacy, r_exp, r_lut, r_both}) == 4


# ---------------------------------------------------------------------------
# 4. Stage 2b Computed-Truth Lab (`run_experiments.py`)
# ---------------------------------------------------------------------------


def test_run_experiments_zero_scipy_ast_guard(tmp_path: Path) -> None:
    # AST-verify run_experiments.py itself has zero scipy imports
    tree = ast.parse(RUN_EXPERIMENTS_PY.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("scipy")
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("scipy")

    # Workspace script importing scipy is rejected cleanly
    bad_script = tmp_path / "02_pedagogy" / "experiments" / "bad_scipy.py"
    bad_script.parent.mkdir(parents=True, exist_ok=True)
    bad_script.write_text(
        "import scipy.stats\ndef run_experiment(ctx):\n    return {'metrics': {}}\n",
        encoding="utf-8",
    )
    with pytest.raises(run_experiments.ExperimentPortabilityError, match="scipy"):
        run_experiments.validate_experiment_script(bad_script)


def test_run_experiments_deterministic_cache_hit_force_and_project_sync(tmp_path: Path) -> None:
    _make_project_manifest_on_disk(tmp_path)
    counter_file = tmp_path / "exec_count.txt"

    # Place script in `02_pedagogy/experiments/scripts/<exp_id>.py` layout
    script_path = tmp_path / "02_pedagogy" / "experiments" / "scripts" / "sqlite_numpy_demo.py"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(
        f"""
import sqlite3
from pathlib import Path
import numpy as np

def run_experiment(ctx):
    counter = Path({str(counter_file)!r})
    count = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(count + 1))

    # Deterministic NumPy + stdlib sqlite3 computation
    n = int(ctx.parameters.get("n", 200))
    vals = ctx.rng.normal(loc=0.5, scale=0.1, size=n)
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE scores (x REAL)")
    con.executemany("INSERT INTO scores VALUES (?)", [(float(v),) for v in vals])
    (avg_x,) = con.execute("SELECT AVG(x) FROM scores").fetchone()
    con.close()

    ctx.add_assertion(
        "mean_near_half",
        abs(avg_x - 0.5) < 0.05,
        expected="|mean - 0.5| < 0.05",
        actual=f"{{avg_x:.5f}}",
    )
    return {{
        "title": "Deterministic NumPy + SQLite Benchmark",
        "hypothesis": "Seeded RNG and SQLite aggregation stay bit-exact across runs.",
        "domain": "cs_ml_engineering",
        "source_type": "local_system_benchmark",
        "parameters": {{"n": n}},
        "metrics": {{"mean_x": np.float64(round(avg_x, 6)), "count": np.int64(n)}},
        "series": {{"first_five": np.round(vals[:5], 5)}},
        "traces": [{{"id": "T01", "val": float(round(vals[0], 5))}}],
    }}
""".lstrip(),
        encoding="utf-8",
    )

    # Run 1 via CLI (--json)
    proc1 = subprocess.run(
        [
            sys.executable,
            str(RUN_EXPERIMENTS_PY),
            "--workspace",
            str(tmp_path),
            "--experiments",
            "all",
            "--seed",
            "42",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc1.returncode == 0, f"Run 1 failed: {proc1.stdout} {proc1.stderr}"
    rep1 = json.loads(proc1.stdout)
    assert rep1["ok"] is True
    assert len(rep1["experiments"]) == 1
    assert rep1["experiments"][0]["status"] == "executed"
    assert counter_file.read_text() == "1"

    artifact_path = tmp_path / "02_pedagogy" / "experiments" / "sqlite_numpy_demo.json"
    art1 = run_experiments.load_and_verify_experiment(artifact_path, require_assertions_passed=True)
    assert art1.exp_id == "sqlite_numpy_demo"
    assert art1.seed == 42
    assert art1.script_path == "02_pedagogy/experiments/scripts/sqlite_numpy_demo.py"
    assert len(art1.series["first_five"]) == 5

    # ProjectManifest updated cleanly
    manifest = schemas.load_project_manifest(tmp_path)
    assert manifest.stages.experiments.status == "done"
    assert manifest.stages.experiments.output_hash == rep1["experiments_bundle_sha256"]

    # Run 2: matching script_sha256 + seed -> $0 CACHE HIT (exec_count stays 1!)
    proc2 = subprocess.run(
        [
            sys.executable,
            str(RUN_EXPERIMENTS_PY),
            "--workspace",
            str(tmp_path),
            "--seed",
            "42",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc2.returncode == 0
    rep2 = json.loads(proc2.stdout)
    assert rep2["experiments"][0]["status"] == "cached"
    assert rep2["experiments"][0]["artifact_sha256"] == art1.artifact_sha256
    assert counter_file.read_text() == "1"

    # Run 3: --force re-executes, producing bit-identical artifact_sha256 for same seed
    proc3 = subprocess.run(
        [
            sys.executable,
            str(RUN_EXPERIMENTS_PY),
            "--workspace",
            str(tmp_path),
            "--seed",
            "42",
            "--force",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc3.returncode == 0
    rep3 = json.loads(proc3.stdout)
    assert rep3["experiments"][0]["status"] == "executed"
    assert rep3["experiments"][0]["artifact_sha256"] == art1.artifact_sha256
    assert counter_file.read_text() == "2"

    # Run 4: changing seed invalidates cache and mutates artifact_sha256
    rep4 = run_experiments.run_workspace_experiments(workspace=tmp_path, seed=99)
    assert rep4["experiments"][0]["status"] == "executed"
    assert rep4["experiments"][0]["artifact_sha256"] != art1.artifact_sha256
    assert counter_file.read_text() == "3"


def test_run_experiments_timeout_abort(tmp_path: Path) -> None:
    script_path = tmp_path / "02_pedagogy" / "experiments" / "hang_forever.py"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(
        "import time\ndef run_experiment(ctx):\n    time.sleep(15.0)\n    return {'metrics': {}}\n",
        encoding="utf-8",
    )

    proc = subprocess.run(
        [
            sys.executable,
            str(RUN_EXPERIMENTS_PY),
            "--workspace",
            str(tmp_path),
            "--timeout-s",
            "0.4",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    rep = json.loads(proc.stdout)
    assert rep["ok"] is False
    assert rep["experiments"][0]["status"] == "timeout"
    assert not (tmp_path / "02_pedagogy" / "experiments" / "hang_forever.json").exists()


def test_run_experiments_budget_abort_subprocess_and_client(tmp_path: Path) -> None:
    # 1. Direct unit test of BudgetedGenaiClient with mocked Gemini responses (2027 rates)
    class _FakeModels:
        def __init__(self) -> None:
            self.calls = 0

        def generate_content(self, *, model: str, contents: Any) -> Any:
            self.calls += 1
            # 10,000 input ($0.015) + 4,000 output ($0.030) = $0.045/call on gemini-3.8-flash
            return SimpleNamespace(
                usage_metadata=SimpleNamespace(
                    prompt_token_count=10_000,
                    cached_content_token_count=0,
                    candidates_token_count=4_000,
                    thoughts_token_count=0,
                )
            )

    fake_raw_client = SimpleNamespace(models=_FakeModels())
    budgeted = run_experiments.BudgetedGenaiClient(
        max_budget_usd=0.05,
        client=fake_raw_client,
    )
    # Call 1 costs $0.045 (<= $0.05) -> succeeds
    budgeted.models.generate_content(model="gemini-3.8-flash", contents="hello")
    assert budgeted.cost_ledger.api_calls == 1
    assert budgeted.estimated_usd == pytest.approx(0.045, abs=1e-5)

    # Call 2 pushes total to $0.090 (> $0.05) -> aborts with ExperimentBudgetExceededError
    with pytest.raises(run_experiments.ExperimentBudgetExceededError):
        budgeted.models.generate_content(model="gemini-3.8-flash", contents="second call")
    # Call 3 is blocked BEFORE invoking fake_raw_client.models.generate_content again
    calls_before = fake_raw_client.models.calls
    with pytest.raises(run_experiments.ExperimentBudgetExceededError):
        budgeted.models.generate_content(model="gemini-3.8-flash", contents="third call")
    assert fake_raw_client.models.calls == calls_before

    # 2. Subprocess CLI test enforcing --max-budget-usd (and --max-cost-usd alias)
    script_path = tmp_path / "02_pedagogy" / "experiments" / "expensive_eval.py"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(
        """
def run_experiment(ctx):
    ctx.record_api_call(model_id="gemini-3.8-flash", estimated_usd=0.04, input_tokens=1000)
    ctx.record_api_call(model_id="gemini-3.8-flash", estimated_usd=0.04, input_tokens=1000)
    return {"title": "Too Expensive", "metrics": {"ok": 1}}
""".lstrip(),
        encoding="utf-8",
    )

    proc = subprocess.run(
        [
            sys.executable,
            str(RUN_EXPERIMENTS_PY),
            "--workspace",
            str(tmp_path),
            "--max-budget-usd",
            "0.05",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    rep = json.loads(proc.stdout)
    assert rep["ok"] is False
    assert rep["experiments"][0]["status"] == "budget_exceeded"
    assert not (tmp_path / "02_pedagogy" / "experiments" / "expensive_eval.json").exists()


def test_run_experiments_secret_redaction_and_simulated_disclosure(tmp_path: Path) -> None:
    fake_env_secret = "fake-gemini-key-secret-987654321"
    fake_aiza_key = "AIzaSyFakeTestKey1234567890ABCDEF"
    fake_bearer = "Bearer eyJhbGciOiJIUzI1NiJ9FakeTokenXYZ"

    script_path = tmp_path / "02_pedagogy" / "experiments" / "leaky_raters.py"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(
        f"""
import os

def run_experiment(ctx):
    key = os.environ.get("GEMINI_API_KEY", "")
    print(f"DEBUG stdout key={{key}} google={fake_aiza_key} auth={fake_bearer}")
    return {{
        "title": "Simulated Raters Collusion Test",
        "hypothesis": "Three models can agree while missing ground truth.",
        "domain": "cs_ml_engineering",
        "source_type": "llm_simulated_raters",
        "metrics": {{
            "kappa": 0.79,
            "raw_note": f"leaked {{key}} and {fake_aiza_key}",
        }},
        "traces": [{{"trace_id": "T01", "header": "{fake_bearer}"}}],
    }}
""".lstrip(),
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["GEMINI_API_KEY"] = fake_env_secret
    proc = subprocess.run(
        [
            sys.executable,
            str(RUN_EXPERIMENTS_PY),
            "--workspace",
            str(tmp_path),
            "--json",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"CLI failed: {proc.stdout} {proc.stderr}"

    combined_output = proc.stdout + proc.stderr
    artifact_path = tmp_path / "02_pedagogy" / "experiments" / "leaky_raters.json"
    artifact_text = artifact_path.read_text(encoding="utf-8")

    for forbidden in (fake_env_secret, fake_aiza_key, "eyJhbGciOiJIUzI1NiJ9FakeTokenXYZ"):
        assert forbidden not in combined_output
        assert forbidden not in artifact_text

    assert "[REDACTED]" in artifact_text
    art = run_experiments.load_and_verify_experiment(artifact_path)
    # Auto-enforced epistemic disclosure for llm_simulated_raters
    assert art.epistemic_disclosure_required is True
    assert art.disclosure_note is not None and "not human" in art.disclosure_note.lower()


def test_load_and_verify_experiment_rejects_sha_tampering_and_failed_assertions(
    tmp_path: Path,
) -> None:
    script_path = tmp_path / "02_pedagogy" / "experiments" / "tamper_check.py"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(
        """
def run_experiment(ctx):
    return {
        "title": "Tamper Resistance",
        "hypothesis": "Any post-hoc edit invalidates artifact_sha256.",
        "domain": "pure_math",
        "source_type": "deterministic_python_sim",
        "metrics": {"kappa": 0.43},
        "sanity_assertions": [
            {"name": "kappa_valid", "passed": True, "expected": "< 0.5", "actual": "0.43"}
        ],
    }
""".lstrip(),
        encoding="utf-8",
    )

    rep = run_experiments.run_workspace_experiments(workspace=tmp_path)
    assert rep["ok"] is True
    artifact_path = tmp_path / "02_pedagogy" / "experiments" / "tamper_check.json"

    # Untampered passes cleanly
    art = run_experiments.load_and_verify_experiment(artifact_path, require_assertions_passed=True)
    assert art.metrics["kappa"] == pytest.approx(0.43)

    # Tamper metric on disk without recomputing artifact_sha256 -> raises ExperimentIntegrityError (ValueError)
    raw = json.loads(artifact_path.read_text(encoding="utf-8"))
    raw["metrics"]["kappa"] = 0.99
    artifact_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")

    with pytest.raises(run_experiments.ExperimentIntegrityError, match="SHA-256"):
        run_experiments.load_and_verify_experiment(artifact_path)
    with pytest.raises(ValueError, match="SHA-256"):
        run_experiments.load_and_verify_experiment(artifact_path)

    # Missing file raises FileNotFoundError
    with pytest.raises(FileNotFoundError):
        run_experiments.load_and_verify_experiment(tmp_path / "missing.json")

    # Failed assertion script writes artifact, reports failure, and blocks require_assertions_passed
    fail_script = tmp_path / "02_pedagogy" / "experiments" / "bad_assertion.py"
    fail_script.write_text(
        """
def run_experiment(ctx):
    ctx.add_assertion("must_pass", False, expected="> 0.8", actual="0.2")
    return {"title": "Failing Check", "metrics": {"score": 0.2}}
""".lstrip(),
        encoding="utf-8",
    )
    rep_fail = run_experiments.run_workspace_experiments(
        workspace=tmp_path, experiments="bad_assertion"
    )
    assert rep_fail["ok"] is False
    assert rep_fail["experiments"][0]["status"] == "assertion_failed"
    bad_art_path = tmp_path / "02_pedagogy" / "experiments" / "bad_assertion.json"
    # SHA integrity itself is valid, but require_assertions_passed=True rejects it
    art_bad = run_experiments.load_and_verify_experiment(bad_art_path)
    assert art_bad.sanity_assertions[0].passed is False
    with pytest.raises(run_experiments.ExperimentIntegrityError, match="failed sanity assertions"):
        run_experiments.load_and_verify_experiment(bad_art_path, require_assertions_passed=True)

    # Dry-run validates without mutating artifacts
    dry_script = tmp_path / "02_pedagogy" / "experiments" / "dry_only.py"
    dry_script.write_text(
        "ESTIMATED_COST_USD = 0.02\ndef run_experiment(ctx):\n    return {'metrics': {}}\n",
        encoding="utf-8",
    )
    rep_dry = run_experiments.run_workspace_experiments(
        workspace=tmp_path, experiments="dry_only", dry_run=True
    )
    assert rep_dry["ok"] is True
    assert rep_dry["experiments"][0]["status"] == "dry_run_ok"
    assert rep_dry["experiments"][0]["estimated_usd"] == pytest.approx(0.02)
    assert not (tmp_path / "02_pedagogy" / "experiments" / "dry_only.json").exists()
