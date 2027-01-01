"""Tests for SHA-256 DAG hashing & all 6 surgical invalidation scenarios in schemas.py."""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import schemas

TS = datetime(2026, 12, 30, 0, 0, 0, tzinfo=UTC)


def _make_scene(
    scene_id: str,
    scene_index: int,
    act: str,
    beats: list[dict],
    assets: list[dict] | None = None,
) -> schemas.StoryboardScene:
    return schemas.StoryboardScene.model_validate(
        {
            "scene_id": scene_id,
            "scene_index": scene_index,
            "act": act,
            "title": f"Scene {scene_index}",
            "chapter_marker_label": f"{scene_index}. Scene {scene_index}",
            "music_mood": "curiosity",
            "visual_modality": "manim_card" if assets else "manim",
            "estimated_duration_sec": 60.0,
            "introduces_formalism": scene_index == 3,
            "new_technical_terms": [],
            "active_palette_keys": ["P_o"],
            "source_grounding": {"blocks": ["blk_001"], "source_pages": [10]},
            "canvas_entry_state": "Empty black stage",
            "canvas_exit_state": "Final frame",
            "assets": assets or [],
            "audio_manifest_ref": f"03_audio/{scene_id}_audio_manifest.json",
            "beats": beats,
        }
    )


def _make_beat(
    beat_id: str,
    chunk_id: str,
    spoken: str,
    caption: str,
    hold_s: float = 1.0,
    style_cue: str = "exposition",
) -> dict:
    return {
        "beat_id": beat_id,
        "tts_chunk_id": chunk_id,
        "pedagogical_intent": "Explain concept",
        "audio_track": {
            "spoken_text": spoken,
            "caption_text": caption,
            "style_cue": style_cue,
            "visual_hold_s": hold_s,
            "pause_and_ponder": hold_s >= 3.0,
            "estimated_speech_sec": 10.0,
        },
        "visual_track": {
            "layout_zones": {"bottom_caption_safe_zone": "RESERVED_EMPTY"},
            "on_screen_text_max_words": 10,
            "active_equation_lines": 0,
            "display_latex": [],
            "asset_refs": [],
            "visual_events": [{"trigger": "beat_start", "action": "Fade in"}],
        },
    }


def _build_four_scene_state() -> tuple[
    schemas.ProjectManifest,
    dict[str, schemas.StoryboardScene],
    dict[str, str],
    schemas.WorkspaceDagSnapshot,
]:
    """Construct a clean, fully cached 4-scene lecture workspace + matching snapshot."""
    s1 = _make_scene(
        "scene_01_hook",
        1,
        "act1_hook",
        [
            _make_beat(
                "s01_b01",
                "s01_chunk_01",
                'Here is a concrete puzzle. <anchor id="spot_a"/> Watch both raters.',
                "Here is a concrete puzzle. Watch both raters.",
                hold_s=3.0,
                style_cue="puzzle",
            )
        ],
        assets=[
            {
                "asset_id": "trace_card",
                "producer": "html_card",
                "template": "trace_review_card",
                "spec": {"title": "Sample Trace", "verdict": "PASS"},
                "expected_anchors": ["rater_a"],
                "expected_routes": [],
            },
            {
                "asset_id": "legend_card",
                "producer": "html_card",
                "template": "comparison_card",
                "spec": {"title": "Legend"},
                "expected_anchors": ["row_1"],
                "expected_routes": [],
            },
        ],
    )
    s2 = _make_scene(
        "scene_02_workflow",
        2,
        "act3_visual_discovery",
        [
            _make_beat(
                "s02_b01",
                "s02_chunk_01",
                'First we map the workflow. <anchor id="zoom_p1"/> Then we inspect the loop.',
                "First we map the workflow. Then we inspect the loop.",
                hold_s=1.5,
            )
        ],
    )
    s3 = _make_scene(
        "scene_03_kappa",
        3,
        "act4_formalism_reveal",
        [
            _make_beat(
                "s03_b01",
                "s03_chunk_01",
                "Observed agreement measures raw matches across the table.",
                "Observed agreement measures raw matches across the table.",
                hold_s=1.0,
            ),
            _make_beat(
                "s03_b02",
                "s03_chunk_02",
                "Chance agreement captures what biased coins produce on average.",
                "Chance agreement captures what biased coins produce on average.",
                hold_s=1.5,
                style_cue="wonder",
            ),
        ],
        assets=[
            {
                "asset_id": "kappa_heatmap",
                "producer": "mpl_chart",
                "spec": {"chart_type": "heatmap", "cells": [[75, 10], [5, 10]]},
                "expected_anchors": ["cell_0_0"],
            }
        ],
    )
    s4 = _make_scene(
        "scene_04_synthesis",
        4,
        "act7_synthesis_callback",
        [
            _make_beat(
                "s04_b01",
                "s04_chunk_01",
                "Putting the pieces together resolves our opening puzzle cleanly.",
                "Putting the pieces together resolves our opening puzzle cleanly.",
                hold_s=1.5,
                style_cue="recap",
            )
        ],
    )

    scenes_by_id = {s.scene_id: s for s in (s1, s2, s3, s4)}
    kit_sha = schemas.canonical_sha256({"lecture_kit": "v1"})
    template_sha = schemas.canonical_sha256({"template": "v1"})
    fonts_sha = schemas.canonical_sha256({"fonts": "v1"})
    palette = {"P_o": {"hex": "#8DD4A0", "color_name": "GREEN"}}
    code_shas = {sid: schemas.canonical_sha256({"scene_py": sid, "rev": 1}) for sid in scenes_by_id}

    prep_hash = schemas.compute_prep_input_hash(
        [
            ("inputs/raw/photo-1.jpg", schemas.canonical_sha256({"photo": 1})),
            ("inputs/raw/photo-4.jpg", schemas.canonical_sha256({"photo": 4, "rev": 1})),
        ]
    )
    ing_hash = schemas.compute_ingestion_input_hash(schemas.canonical_sha256({"prep_report": 1}))
    sb_hash = schemas.compute_storyboard_input_hash(
        knowledge_sha256=schemas.canonical_sha256({"knowledge": 1}),
        outline_sha256=schemas.canonical_sha256({"outline": 1}),
        book_memory_sha256=schemas.canonical_sha256({"book_mem": 1}),
    )

    manifest_scenes: dict[str, schemas.SceneManifestEntry] = {}
    snap_scenes: dict[str, schemas.SceneDagSnapshot] = {}
    mp4_hashes: list[tuple[str, str | None]] = []
    am_hashes: list[tuple[str, str | None]] = []
    off_hashes: list[tuple[str, str | None]] = []

    for sid, scene in scenes_by_id.items():
        chunk_hashes, audio_in_hash = schemas.compute_storyboard_scene_chunk_hashes(
            scene, model="gemini-3.8-flash-tts", voice_id="Charon"
        )
        audio_manifest_hash = schemas.canonical_sha256({"audio_manifest": sid, "h": audio_in_hash})
        asset_hashes = {
            a.asset_id: schemas.compute_asset_spec_hash(
                a, template_sha256=template_sha, symbol_palette=palette, fonts_sha256=fonts_sha
            )
            for a in scene.assets
        }
        bundle_hash = schemas.compute_assets_bundle_hash(asset_hashes)
        code_hash = schemas.compute_scene_code_hash(code_shas[sid], kit_sha)
        render_in_hash = schemas.compute_render_input_hash(
            code_sha256=code_shas[sid],
            lecture_kit_sha256=kit_sha,
            audio_manifest_sha256=audio_manifest_hash,
            assets_bundle_sha256=bundle_hash,
        )
        mp4_sha = schemas.canonical_sha256({"mp4": sid, "r": render_in_hash})
        off_sha = schemas.canonical_sha256({"offsets": sid})

        manifest_scenes[sid] = schemas.SceneManifestEntry(
            scene_id=sid,
            scene_index=scene.scene_index,
            status="final_rendered",
            audio_input_hash=audio_in_hash,
            tts_chunks={
                cid: schemas.TtsChunkRecord(
                    tts_chunk_id=cid,
                    chunk_hash=ch,
                    wav_path=f"03_audio/{sid}/{schemas.short_hash(ch)}.wav",
                    qa_json_path=f"03_audio/{sid}/{schemas.short_hash(ch)}.qa.json",
                    qa_passed=True,
                )
                for cid, ch in chunk_hashes.items()
            },
            audio_manifest_path=scene.audio_manifest_ref,
            audio_manifest_hash=audio_manifest_hash,
            assets={
                aid: schemas.AssetCacheRecord(
                    asset_id=aid,
                    producer=next(a.producer for a in scene.assets if a.asset_id == aid),
                    spec_hash=ah,
                    png_path=f"04_scenes/{sid}/assets/{aid}.png",
                    anchors_path=f"04_scenes/{sid}/assets/{aid}.anchors.json",
                    status="done",
                )
                for aid, ah in asset_hashes.items()
            },
            assets_bundle_hash=bundle_hash,
            code_path=f"04_scenes/{sid}/scene.py",
            code_hash=code_hash,
            render_input_hash=render_in_hash,
            final_mp4_path=f"04_scenes/{sid}/final_1080p30.mp4",
            final_render_hash=render_in_hash,
            final_mp4_sha256=mp4_sha,
            geometry_passed=True,
            vlm_qa_passed=True,
        )
        snap_scenes[sid] = schemas.SceneDagSnapshot(
            scene_id=sid,
            chunk_hashes=chunk_hashes,
            audio_input_hash=audio_in_hash,
            asset_spec_hashes=asset_hashes,
            assets_bundle_hash=bundle_hash,
            code_hash=code_hash,
            render_input_hash=render_in_hash,
        )
        mp4_hashes.append((sid, mp4_sha))
        am_hashes.append((sid, audio_manifest_hash))
        off_hashes.append((sid, off_sha))

    music_cfg_hash = schemas.canonical_sha256({"music_enabled": True, "stems": "v1"})
    asm_final_hash = schemas.compute_assembly_input_hash(
        scene_mp4_hashes=mp4_hashes,
        audio_manifest_hashes=am_hashes,
        beat_offset_hashes=off_hashes,
        music_cfg_hash=music_cfg_hash,
        target_lufs=-14.0,
    )

    manifest = schemas.ProjectManifest(
        book_id="open_stats_primer",
        chapter_id="ch02_agreement",
        chapter_title="Measuring Rater Agreement",
        created_at=TS,
        updated_at=TS,
        stages=schemas.StageStates(
            prep=schemas.StageRecord(status="done", input_hash=prep_hash),
            ingestion=schemas.StageRecord(status="done", input_hash=ing_hash),
            storyboard=schemas.StageRecord(status="done", input_hash=sb_hash),
            assembly_final=schemas.StageRecord(status="done", input_hash=asm_final_hash),
        ),
        scenes=manifest_scenes,
    )

    snapshot = schemas.WorkspaceDagSnapshot(
        prep_input_hash=prep_hash,
        ingestion_input_hash=ing_hash,
        storyboard_input_hash=sb_hash,
        scenes=snap_scenes,
        assembly_final_input_hash=asm_final_hash,
    )
    return manifest, scenes_by_id, code_shas, snapshot


def test_clean_workspace_has_zero_stale_nodes() -> None:
    manifest, _, _, snapshot = _build_four_scene_state()
    plan = schemas.plan_dag_invalidation(manifest, snapshot)

    assert not plan.prep_stale
    assert not plan.ingestion_stale
    assert not plan.storyboard_stale
    assert not plan.assembly_final_stale
    assert plan.stale_scene_ids == []
    assert all(inv.is_clean for inv in plan.scenes.values())


def test_surgical_case_1_edit_one_narration_sentence_in_scene3_chunk2() -> None:
    """Case 1: Editing 1 sentence in Scene 3 Chunk 2 leaves Chunk 1, assets & Scenes 1,2,4 clean."""
    manifest, scenes_by_id, _, snapshot = _build_four_scene_state()

    s3_edited = scenes_by_id["scene_03_kappa"].model_copy(deep=True)
    s3_edited.beats[
        1
    ].audio_track.spoken_text = (
        "Chance agreement captures what independent biased coins produce on average."
    )
    new_chunks, new_audio_hash = schemas.compute_storyboard_scene_chunk_hashes(
        s3_edited, model="gemini-3.8-flash-tts", voice_id="Charon"
    )
    snap2 = snapshot.model_copy(deep=True)
    snap2.scenes["scene_03_kappa"].chunk_hashes = new_chunks
    snap2.scenes["scene_03_kappa"].audio_input_hash = new_audio_hash

    plan = schemas.plan_dag_invalidation(manifest, snap2)

    assert plan.stale_scene_ids == ["scene_03_kappa"]
    s3_inv = plan.scenes["scene_03_kappa"]
    assert s3_inv.stale_tts_chunks == ["s03_chunk_02"]  # s03_chunk_01 untouched!
    assert s3_inv.audio_manifest_stale is True
    assert s3_inv.stale_assets == []  # kappa_heatmap untouched!
    assert s3_inv.render_stale is True
    assert plan.assembly_final_stale is True

    # Untouched scenes stay 100% cache-valid
    for untouched in ("scene_01_hook", "scene_02_workflow", "scene_04_synthesis"):
        assert plan.scenes[untouched].is_clean

    updated = schemas.apply_invalidation_plan(manifest, plan)
    assert updated.scenes["scene_03_kappa"].tts_chunks["s03_chunk_01"].qa_passed is True
    assert updated.scenes["scene_03_kappa"].tts_chunks["s03_chunk_02"].qa_passed is False
    assert updated.scenes["scene_03_kappa"].assets["kappa_heatmap"].status == "done"
    assert updated.scenes["scene_01_hook"].status == "final_rendered"
    assert updated.stages.assembly_final.status == "stale"


def test_surgical_case_2_tweak_visual_hold_and_anchor_only_zero_tts_calls() -> None:
    """Case 2: Tweaking visual_hold_s & moving <anchor/> incurs ZERO TTS calls."""
    manifest, scenes_by_id, _, snapshot = _build_four_scene_state()

    s2_edited = scenes_by_id["scene_02_workflow"].model_copy(deep=True)
    # Move <anchor/> to a different word AND change visual_hold_s (words unchanged!)
    s2_edited.beats[
        0
    ].audio_track.spoken_text = (
        'First we map the workflow. Then we <anchor id="zoom_p1"/> inspect the loop.'
    )
    s2_edited.beats[0].audio_track.visual_hold_s = 2.5

    new_chunks, new_audio_hash = schemas.compute_storyboard_scene_chunk_hashes(
        s2_edited, model="gemini-3.8-flash-tts", voice_id="Charon"
    )
    assert new_chunks == snapshot.scenes["scene_02_workflow"].chunk_hashes

    snap2 = snapshot.model_copy(deep=True)
    snap2.scenes["scene_02_workflow"].chunk_hashes = new_chunks
    snap2.scenes["scene_02_workflow"].audio_input_hash = new_audio_hash

    plan = schemas.plan_dag_invalidation(manifest, snap2)
    assert plan.stale_scene_ids == ["scene_02_workflow"]
    s2_inv = plan.scenes["scene_02_workflow"]
    assert s2_inv.stale_tts_chunks == []  # ZERO TTS API calls!
    assert s2_inv.audio_manifest_stale is True
    assert s2_inv.stale_assets == []
    assert s2_inv.render_stale is True
    assert plan.assembly_final_stale is True

    for untouched in ("scene_01_hook", "scene_03_kappa", "scene_04_synthesis"):
        assert plan.scenes[untouched].is_clean


def test_surgical_case_3_fix_one_asset_label_in_scene1() -> None:
    """Case 3: Editing 1 HTML card in Scene 1 invalidates ONLY that asset, Scene 1 render & asm."""
    manifest, scenes_by_id, _, snapshot = _build_four_scene_state()

    s1_edited = scenes_by_id["scene_01_hook"].model_copy(deep=True)
    s1_edited.assets[0].spec["verdict"] = "FAIL"

    template_sha = schemas.canonical_sha256({"template": "v1"})
    fonts_sha = schemas.canonical_sha256({"fonts": "v1"})
    palette = {"P_o": {"hex": "#8DD4A0", "color_name": "GREEN"}}
    new_asset_hashes = {
        a.asset_id: schemas.compute_asset_spec_hash(
            a, template_sha256=template_sha, symbol_palette=palette, fonts_sha256=fonts_sha
        )
        for a in s1_edited.assets
    }
    snap2 = snapshot.model_copy(deep=True)
    snap2.scenes["scene_01_hook"].asset_spec_hashes = new_asset_hashes
    snap2.scenes["scene_01_hook"].assets_bundle_hash = schemas.compute_assets_bundle_hash(
        new_asset_hashes
    )

    plan = schemas.plan_dag_invalidation(manifest, snap2)
    assert plan.stale_scene_ids == ["scene_01_hook"]
    s1_inv = plan.scenes["scene_01_hook"]
    assert s1_inv.stale_tts_chunks == []  # ZERO TTS calls!
    assert s1_inv.audio_manifest_stale is False
    assert s1_inv.stale_assets == ["trace_card"]  # legend_card untouched!
    assert s1_inv.render_stale is True
    assert plan.assembly_final_stale is True

    for untouched in ("scene_02_workflow", "scene_03_kappa", "scene_04_synthesis"):
        assert plan.scenes[untouched].is_clean

    updated = schemas.apply_invalidation_plan(manifest, plan)
    assert updated.scenes["scene_01_hook"].assets["trace_card"].status == "stale"
    assert updated.scenes["scene_01_hook"].assets["legend_card"].status == "done"


def test_surgical_case_4_edit_scene4_code_only() -> None:
    """Case 4: Editing scene_04/scene.py invalidates ONLY Scene 4 render & assembly."""
    manifest, _, _, snapshot = _build_four_scene_state()

    kit_sha = schemas.canonical_sha256({"lecture_kit": "v1"})
    new_s4_py_sha = schemas.canonical_sha256({"scene_py": "scene_04_synthesis", "rev": 2})

    snap2 = snapshot.model_copy(deep=True)
    snap2.scenes["scene_04_synthesis"].code_hash = schemas.compute_scene_code_hash(
        new_s4_py_sha, kit_sha
    )

    plan = schemas.plan_dag_invalidation(manifest, snap2)
    assert plan.stale_scene_ids == ["scene_04_synthesis"]
    s4_inv = plan.scenes["scene_04_synthesis"]
    assert s4_inv.stale_tts_chunks == []
    assert s4_inv.audio_manifest_stale is False
    assert s4_inv.stale_assets == []
    assert s4_inv.render_stale is True
    assert plan.assembly_final_stale is True

    for untouched in ("scene_01_hook", "scene_02_workflow", "scene_03_kappa"):
        assert plan.scenes[untouched].is_clean


def test_surgical_case_5_toggle_no_music_invalidates_assembly_only() -> None:
    """Case 5: Toggling --no-music invalidates ONLY assemble_final (0 TTS/assets/renders)."""
    manifest, _, _, snapshot = _build_four_scene_state()

    snap2 = snapshot.model_copy(deep=True)
    new_music_hash = schemas.canonical_sha256({"music_enabled": False})
    snap2.assembly_final_input_hash = schemas.compute_assembly_input_hash(
        scene_mp4_hashes=[(sid, e.final_mp4_sha256) for sid, e in manifest.scenes.items()],
        audio_manifest_hashes=[(sid, e.audio_manifest_hash) for sid, e in manifest.scenes.items()],
        beat_offset_hashes=[
            (sid, schemas.canonical_sha256({"offsets": sid})) for sid in manifest.scenes
        ],
        music_cfg_hash=new_music_hash,
        target_lufs=-14.0,
    )

    plan = schemas.plan_dag_invalidation(manifest, snap2)
    assert plan.assembly_final_stale is True
    assert plan.stale_scene_ids == []
    assert not plan.prep_stale
    assert not plan.ingestion_stale
    assert not plan.storyboard_stale


def test_surgical_case_6_retake_blurry_photo_invalidates_prep_to_storyboard() -> None:
    """Case 6: Retaking photo-4.jpg at CP-0 invalidates prep -> ingestion -> storyboard."""
    manifest, _, _, snapshot = _build_four_scene_state()

    snap2 = snapshot.model_copy(deep=True)
    snap2.prep_input_hash = schemas.compute_prep_input_hash(
        [
            ("inputs/raw/photo-1.jpg", schemas.canonical_sha256({"photo": 1})),
            ("inputs/raw/photo-4.jpg", schemas.canonical_sha256({"photo": 4, "rev": 2})),
        ]
    )

    plan = schemas.plan_dag_invalidation(manifest, snap2)
    assert plan.prep_stale is True
    assert plan.ingestion_stale is True
    assert plan.storyboard_stale is True
    # Downstream scene hashes haven't changed until storyboard is regenerated
    assert plan.stale_scene_ids == []

    updated = schemas.apply_invalidation_plan(manifest, plan)
    assert updated.stages.prep.status == "stale"
    assert updated.stages.ingestion.status == "stale"
    assert updated.stages.storyboard.status == "stale"
    assert updated.scenes["scene_01_hook"].status == "final_rendered"


def test_atomic_manifest_persistence_roundtrip_after_invalidation(tmp_path: Path) -> None:
    manifest, _, _, snapshot = _build_four_scene_state()
    snap2 = snapshot.model_copy(deep=True)
    snap2.scenes["scene_04_synthesis"].code_hash = schemas.canonical_sha256({"changed": True})

    plan = schemas.plan_dag_invalidation(manifest, snap2)
    updated = schemas.apply_invalidation_plan(manifest, plan)

    saved = schemas.save_project_manifest(updated, tmp_path / "project.json")
    reloaded = schemas.load_project_manifest(saved)
    assert reloaded == updated
    assert reloaded.scenes["scene_04_synthesis"].status == "stale"
    assert reloaded.scenes["scene_01_hook"].status == "final_rendered"
    assert list(tmp_path.glob("*.tmp.*")) == []
