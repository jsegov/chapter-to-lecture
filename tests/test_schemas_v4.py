"""Comprehensive tests for V4 Pydantic schemas & backward-compatible DAG hash extensions."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
SCHEMAS_PY = SCRIPTS_DIR / "schemas.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import schemas

SHA_1 = "sha256:" + "1" * 64
SHA_2 = "sha256:" + "2" * 64
SHA_3 = "sha256:" + "3" * 64
SHA_4 = "sha256:" + "4" * 64
SAMPLE_TS = datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------


def _make_reference_plates() -> dict[str, dict[str, Any]]:
    return {
        "ref_world_campus": {
            "plate_id": "ref_world_campus",
            "path": "visual_bible/ref_world_campus.png",
            "sha256": SHA_1,
            "role": "Master Warm Chalkboard architectural campus anchor",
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


def _make_visual_bible_dict(*, approved: bool = False) -> dict[str, Any]:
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
        "approved": approved,
        "model_id": "gemini-nano-banana-3",
        "created_at": SAMPLE_TS.isoformat(),
        "updated_at": None,
        "visual_bible_sha256": digest,
    }


def _make_video_overlays_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "scene_id": "scene_01_team_eval_and_duplex",
        "fps": 30,
        "resolution": [1920, 1080],
        "overlays": [
            {
                "asset_id": "act1_stinger",
                "mp4_path": "04_scenes/scene_01_team_eval_and_duplex/assets/act1_stinger.mp4",
                "start_frame": 0,
                "end_frame": 90,
                "rect_px": [120, 90, 1680, 900],
                "corner_radius_px": 18,
                "fade_in_frames": 8,
                "fade_out_frames": 8,
                "apply_saturation_grade": False,
                "strip_audio": True,
            }
        ],
    }


def _make_sfx_events_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "scene_id": "scene_01_team_eval_and_duplex",
        "fps": 30,
        "events": [
            {"frame": 15, "cue_name": "whoosh_in", "volume_db": -3.0, "beat_id": "s01_b01"},
            {"frame": 180, "cue_name": "pop_reveal", "volume_db": 0.0, "beat_id": "s01_b02"},
            {"frame": 420, "cue_name": "chime_ponder", "volume_db": -6.0, "beat_id": "s01_b03"},
        ],
    }


# ---------------------------------------------------------------------------
# 1. New Enums, Expanded Modalities/Producers & Backward-Compat Defaults
# ---------------------------------------------------------------------------


def test_v4_enums_and_expanded_producers() -> None:
    assert schemas.ReferencePlateEntry is schemas.ReferencePlateRecord

    # New AssetProducers & HtmlMotionTemplate accepted on AssetSpec
    for producer, tmpl in [
        ("editorial_plate", None),
        ("icon_emblem", None),
        ("html_motion", "act_stinger"),
        ("html_motion", "animated_code_diff"),
    ]:
        spec = schemas.AssetSpec(
            asset_id="test_v4_asset",
            producer=producer,  # type: ignore[arg-type]
            template=tmpl,
            spec={"prompt": "Chalkboard prism"},
        )
        assert spec.producer == producer

    # New VisualModalities accepted on StoryboardScene
    for modality in ("manim_editorial", "manim_motion"):
        scene = schemas.StoryboardScene(
            scene_id="scene_01_editorial_hook",
            scene_index=1,
            act="act1_hook",
            title="Editorial Hook",
            chapter_marker_label="1. Hook",
            visual_modality=modality,  # type: ignore[arg-type]
            estimated_duration_sec=45.0,
            active_palette_keys=["P_o"],
            source_grounding=schemas.SourceGrounding(source_pages=[1]),
            canvas_entry_state="Warm chalkboard canvas",
            canvas_exit_state="Editorial plate revealed",
            audio_manifest_ref="03_audio/scene_01_editorial_hook_audio_manifest.json",
            beats=[
                schemas.StoryboardBeat(
                    beat_id="s01_b01",
                    tts_chunk_id="s01_chunk_01",
                    pedagogical_intent="Hook",
                    audio_track=schemas.BeatAudioTrack(
                        spoken_text="Watch this.",
                        caption_text="Watch this.",
                        estimated_speech_sec=2.0,
                    ),
                    visual_track=schemas.BeatVisualTrack(
                        on_screen_text_max_words=6,
                        visual_events=[schemas.VisualEvent(trigger="beat_start", action="Show")],
                    ),
                )
            ],
        )
        assert scene.visual_modality == modality


def test_project_config_v4_defaults_and_constraints() -> None:
    cfg = schemas.ProjectConfig()
    assert cfg.visual_tier == "editorial_standard"
    assert cfg.enable_ambient_canvas is True
    assert cfg.enable_bloom is False
    assert cfg.enable_sfx is True
    assert cfg.scene_edge_fade_s == pytest.approx(0.25)
    assert cfg.saturation_boost == pytest.approx(1.00)
    assert cfg.theme_id == "warm_chalkboard"

    # Backward-compatible load from legacy v1.0 config dict (no V4/V6 fields)
    legacy = schemas.ProjectConfig.model_validate(
        {
            "fps": 30,
            "resolution": [1920, 1080],
            "figure_policy": "redraw_first",
            "math_engine": "typst",
            "card_renderer": "playwright",
            "tts_model": "gemini-3.8-flash-tts",
            "tts_mode": "standard",
            "saturation_boost": 1.30,
            "target_lufs": -14.0,
            "music_enabled": True,
        }
    )
    assert legacy.theme_id == "warm_chalkboard"
    assert legacy.saturation_boost == pytest.approx(1.30)
    assert legacy.model_copy(update={"saturation_boost": 1.00}) == cfg

    # Bounds & literal validation
    with pytest.raises(ValidationError):
        schemas.ProjectConfig(scene_edge_fade_s=-0.1)
    with pytest.raises(ValidationError):
        schemas.ProjectConfig(scene_edge_fade_s=1.5)
    with pytest.raises(ValidationError):
        schemas.ProjectConfig(visual_tier="photoreal_invalid")  # type: ignore[arg-type]


def test_extended_existing_models_accept_v4_fields_and_preserve_v1_defaults() -> None:
    # BookMemory.visual_bible_ref
    bm = schemas.BookMemory(book_id="open_stats", book_title="Open Stats")
    assert bm.visual_bible_ref is None
    bm.visual_bible_ref = "visual_bible.json"
    assert bm.visual_bible_ref == "visual_bible.json"

    # AssetCacheRecord V4 fields
    rec = schemas.AssetCacheRecord(
        asset_id="duplex_cutaway",
        producer="editorial_plate",
        spec_hash=SHA_1,
        png_path="04_scenes/scene_01_hook/assets/duplex_cutaway.png",
        anchors_path="04_scenes/scene_01_hook/assets/duplex_cutaway.anchors.json",
        visual_bible_sha256=SHA_2,
        mp4_path="04_scenes/scene_01_hook/assets/duplex_cutaway.mp4",
        mp4_sha256=SHA_3,
        layers={"layer_0": "04_scenes/scene_01_hook/assets/duplex_cutaway_layer_0.png"},
        layer_paths=["04_scenes/scene_01_hook/assets/duplex_cutaway_layer_0.png"],
        qa_json_path="04_scenes/scene_01_hook/assets/duplex_cutaway.qa.json",
        fallback_used=False,
    )
    assert rec.visual_bible_sha256 == SHA_2
    assert rec.layers["layer_0"].endswith("_layer_0.png")

    # AssetAnchorsManifest V4 fields
    anchors = schemas.AssetAnchorsManifest(
        asset_id="duplex_cutaway",
        producer="editorial_plate",
        spec_hash=SHA_1,
        canvas_px=schemas.CanvasPx(
            width=1440, height=1080, dpr=2, physical_width=2880, physical_height=2160
        ),
        layers={"layer_0": "04_scenes/scene_01_hook/assets/duplex_cutaway_layer_0.png"},
        mp4_path=None,
        duration_s=3.5,
        frame_count=105,
        fallback_used=True,
        cohesion_score=4.5,
        gate_b5_metrics={"post_gamut_share": 0.91, "post_mean_luma": 0.24},
    )
    assert anchors.fallback_used is True
    assert anchors.gate_b5_metrics["post_gamut_share"] == pytest.approx(0.91)

    # TelemetrySummary V4 counters
    tel = schemas.TelemetrySummary()
    assert tel.genmedia_images_generated == 0
    assert tel.genmedia_layers_billed == 0
    assert tel.genmedia_vlm_qa_calls == 0
    assert tel.genmedia_estimated_usd == 0.0


# ---------------------------------------------------------------------------
# 2. BookVisualBible & compute_visual_bible_sha256
# ---------------------------------------------------------------------------


def test_book_visual_bible_round_trip_and_approval_hash_stability(tmp_path: Path) -> None:
    payload = _make_visual_bible_dict(approved=False)
    bible = schemas.BookVisualBible.model_validate(payload)
    assert bible.approved is False
    assert bible.aesthetic_preset == "warm_chalkboard"
    assert len(bible.reference_plates) == 4

    # Save & load round-trip (file path and directory path)
    saved = schemas.save_visual_bible(bible, tmp_path / "visual_bible.json")
    assert schemas.load_visual_bible(saved) == bible
    assert schemas.load_visual_bible(tmp_path) == bible

    # Flipping `approved` and timestamps must NEVER alter compute_visual_bible_sha256
    bible_approved = bible.model_copy(
        update={
            "approved": True,
            "created_at": SAMPLE_TS + timedelta(days=5),
            "updated_at": SAMPLE_TS + timedelta(days=6),
        }
    )
    h_unapproved = schemas.compute_visual_bible_sha256(
        aesthetic_preset=bible.aesthetic_preset,
        palette_hex=bible.palette_hex,
        style_lock=bible.style_lock,
        reference_plates=bible.reference_plates,
        model_id=bible.model_id,
    )
    h_approved = schemas.compute_visual_bible_sha256(
        aesthetic_preset=bible_approved.aesthetic_preset,
        palette_hex=bible_approved.palette_hex,
        style_lock=bible_approved.style_lock,
        reference_plates=bible_approved.reference_plates,
        model_id=bible_approved.model_id,
    )
    assert h_unapproved == h_approved == bible.visual_bible_sha256

    # Changing a single plate sha256 DOES change compute_visual_bible_sha256
    modified_plates = dict(bible.reference_plates)
    modified_plates["ref_metaphor_object"] = modified_plates["ref_metaphor_object"].model_copy(
        update={"sha256": "sha256:" + "f" * 64}
    )
    h_changed = schemas.compute_visual_bible_sha256(
        aesthetic_preset=bible.aesthetic_preset,
        palette_hex=bible.palette_hex,
        style_lock=bible.style_lock,
        reference_plates=modified_plates,
        model_id=bible.model_id,
    )
    assert h_changed != h_unapproved


def test_book_visual_bible_validation_errors() -> None:
    # Missing required plate
    bad_missing = _make_visual_bible_dict()
    del bad_missing["reference_plates"]["ref_backdrop_texture"]
    with pytest.raises(ValidationError, match="missing required reference plates"):
        schemas.BookVisualBible.model_validate(bad_missing)

    # Mismatched dict key vs plate_id
    bad_mismatch = _make_visual_bible_dict()
    bad_mismatch["reference_plates"]["ref_world_campus"]["plate_id"] = "ref_metaphor_object"
    with pytest.raises(ValidationError, match="plate_id mismatch"):
        schemas.BookVisualBible.model_validate(bad_mismatch)

    # Removed legacy preset rejected with remediation command
    bad_legacy_preset = _make_visual_bible_dict()
    bad_legacy_preset["aesthetic_preset"] = "obsidian_" + "isometric_minimal"
    with pytest.raises(ValidationError, match="--init-book --theme warm_chalkboard --force"):
        schemas.BookVisualBible.model_validate(bad_legacy_preset)

    # Removed legacy plate ID rejected with remediation command
    bad_legacy_plate = _make_visual_bible_dict()
    legacy_pid = "ref_" + "world_isometric"
    bad_legacy_plate["reference_plates"][legacy_pid] = {
        **bad_legacy_plate["reference_plates"].pop("ref_world_campus"),
        "plate_id": legacy_pid,
    }
    with pytest.raises(ValidationError, match="--init-book --theme warm_chalkboard --force"):
        schemas.BookVisualBible.model_validate(bad_legacy_plate)

    # Extra key rejected (StrictModel)
    bad_extra = _make_visual_bible_dict()
    bad_extra["unknown_key"] = True
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        schemas.BookVisualBible.model_validate(bad_extra)


# ---------------------------------------------------------------------------
# 3. VideoOverlayManifest & SfxEventManifest
# ---------------------------------------------------------------------------


def test_video_overlay_manifest_round_trip_and_bounds() -> None:
    payload = _make_video_overlays_dict()
    manifest = schemas.VideoOverlayManifest.model_validate(payload)
    assert manifest.fps == 30
    assert manifest.resolution == (1920, 1080)
    assert manifest.overlays[0].corner_radius_px == 18
    assert schemas.VideoOverlayManifest.model_validate_json(manifest.model_dump_json()) == manifest

    # Supports draft fps=15 and corner_radius_px up to 200
    draft_m = schemas.VideoOverlayManifest.model_validate(
        {
            **payload,
            "fps": 15,
            "resolution": [854, 480],
            "overlays": [{**payload["overlays"][0], "corner_radius_px": 200}],
        }
    )
    assert draft_m.fps == 15
    assert draft_m.overlays[0].corner_radius_px == 200

    # Rejects end_frame <= start_frame
    with pytest.raises(ValidationError, match="end_frame"):
        schemas.VideoOverlaySpec.model_validate(
            {**payload["overlays"][0], "start_frame": 90, "end_frame": 90}
        )

    # Rejects negative x/y or non-positive w/h
    for bad_rect in [(-1, 0, 100, 100), (0, -5, 100, 100), (0, 0, 0, 100), (0, 0, 100, -10)]:
        with pytest.raises(ValidationError, match="rect_px"):
            schemas.VideoOverlaySpec.model_validate({**payload["overlays"][0], "rect_px": bad_rect})


def test_sfx_event_manifest_round_trip_and_validation() -> None:
    payload = _make_sfx_events_dict()
    manifest = schemas.SfxEventManifest.model_validate(payload)
    assert len(manifest.events) == 3
    assert manifest.events[0].beat_id == "s01_b01"
    assert schemas.SfxEventManifest.model_validate_json(manifest.model_dump_json()) == manifest

    # Supports draft fps=15 and all 8 canonical cue names
    all_cues = [
        "whoosh_in",
        "whoosh_out",
        "tick_soft",
        "pop_reveal",
        "bloom_formula",
        "chime_ponder",
        "thud_alert",
        "lock_click",
    ]
    draft_sfx = schemas.SfxEventManifest(
        scene_id="scene_01_team_eval_and_duplex",
        fps=15,
        events=[schemas.SfxEvent(frame=i * 10, cue_name=cue) for i, cue in enumerate(all_cues)],  # type: ignore[arg-type]
    )
    assert draft_sfx.fps == 15
    assert len(draft_sfx.events) == 8

    # Rejects unknown cue name and out-of-range volume_db
    with pytest.raises(ValidationError):
        schemas.SfxEvent(frame=10, cue_name="airhorn")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        schemas.SfxEvent(frame=10, cue_name="tick_soft", volume_db=-25.0)
    with pytest.raises(ValidationError):
        schemas.SfxEvent(frame=10, cue_name="tick_soft", volume_db=6.5)


# ---------------------------------------------------------------------------
# 4. SCHEMA_REGISTRY & CLI `schemas.py validate`
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "model_cls", "factory"),
    [
        ("visual_bible", schemas.BookVisualBible, _make_visual_bible_dict),
        ("video_overlays", schemas.VideoOverlayManifest, _make_video_overlays_dict),
        ("sfx_events", schemas.SfxEventManifest, _make_sfx_events_dict),
    ],
)
def test_schema_registry_and_cli_validate_v4_kinds(
    kind: str,
    model_cls: type[schemas.StrictModel],
    factory: Any,
    tmp_path: Path,
) -> None:
    assert schemas.SCHEMA_REGISTRY[kind] is model_cls

    artifact = tmp_path / f"{kind}.json"
    artifact.write_text(json.dumps(factory(), indent=2), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(SCHEMAS_PY), "validate", kind, str(artifact), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"CLI failed for {kind}: {proc.stdout} {proc.stderr}"
    report = json.loads(proc.stdout)
    assert report["valid"] is True
    assert report["kind"] == kind
    assert report["errors"] == []


# ---------------------------------------------------------------------------
# 5. Backward-Compatible DAG Hash Extensions (Bit-for-Bit Parity When Omitted)
# ---------------------------------------------------------------------------


def test_compute_asset_spec_hash_backward_compat_and_v4_reactivity() -> None:
    asset = {
        "asset_id": "plate_iso",
        "producer": "editorial_plate",
        "template": None,
        "spec": {"prompt": "Chalkboard prism", "layers": 2},
        "width_px": 1440,
        "dpr": 2,
    }
    legacy_manual = schemas.canonical_sha256(
        {
            "producer": "editorial_plate",
            "template": None,
            "template_sha": SHA_1,
            "spec": {"prompt": "Chalkboard prism", "layers": 2},
            "palette": {},
            "width_px": 1440,
            "dpr": 2,
            "fonts_sha": SHA_2,
        }
    )

    # Omitted or empty/None V4 kwargs produce bit-for-bit identical legacy hash
    h_default = schemas.compute_asset_spec_hash(
        asset, template_sha256=SHA_1, symbol_palette=None, fonts_sha256=SHA_2
    )
    h_explicit_empty = schemas.compute_asset_spec_hash(
        asset,
        template_sha256=SHA_1,
        symbol_palette=None,
        fonts_sha256=SHA_2,
        visual_bible_sha256="",
        saturation_boost=None,
    )
    assert h_default == legacy_manual
    assert h_explicit_empty == legacy_manual

    # Supplying visual_bible_sha256 or saturation_boost reacts cleanly
    h_bible = schemas.compute_asset_spec_hash(
        asset, template_sha256=SHA_1, fonts_sha256=SHA_2, visual_bible_sha256=SHA_3
    )
    h_sat = schemas.compute_asset_spec_hash(
        asset,
        template_sha256=SHA_1,
        fonts_sha256=SHA_2,
        visual_bible_sha256=SHA_3,
        saturation_boost=1.04,
    )
    h_sat2 = schemas.compute_asset_spec_hash(
        asset,
        template_sha256=SHA_1,
        fonts_sha256=SHA_2,
        visual_bible_sha256=SHA_3,
        saturation_boost=1.02,
    )
    assert h_bible != legacy_manual
    assert h_sat != h_bible
    assert h_sat2 != h_sat


def test_compute_render_input_hash_backward_compat_and_v4_reactivity() -> None:
    legacy_manual = schemas.canonical_sha256(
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

    h_default = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
    )
    assert h_default == legacy_manual

    # Symmetric tuple (0.30, 0.30) matches scalar 0.30; asymmetric (0.28, 0.32) differs
    h_scalar = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        enable_ambient_canvas=True,
        enable_bloom=False,
        scene_edge_fade_s=0.30,
        video_overlays_sha256=SHA_1,
    )
    h_sym_tuple = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        enable_ambient_canvas=True,
        enable_bloom=False,
        scene_edge_fade_s=(0.30, 0.30),
        video_overlays_sha256=SHA_1,
    )
    h_asym_tuple = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        enable_ambient_canvas=True,
        enable_bloom=False,
        scene_edge_fade_s=(0.28, 0.32),
        video_overlays_sha256=SHA_1,
    )
    h_bloom_on = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        enable_ambient_canvas=True,
        enable_bloom=True,
        scene_edge_fade_s=0.30,
        video_overlays_sha256=SHA_1,
    )
    assert h_scalar != legacy_manual
    assert h_scalar == h_sym_tuple
    assert h_asym_tuple != h_scalar
    assert h_bloom_on != h_scalar


def test_compute_assembly_input_hash_backward_compat_and_v4_reactivity() -> None:
    scene_mp4s = [("scene_01_hook", SHA_1)]
    manifests = [("scene_01_hook", SHA_2)]
    offsets = [("scene_01_hook", SHA_3)]
    legacy_manual = schemas.canonical_sha256(
        {
            "scene_mp4s": [["scene_01_hook", SHA_1]],
            "manifests": [["scene_01_hook", SHA_2]],
            "offsets": [["scene_01_hook", SHA_3]],
            "music": SHA_4,
            "target_lufs": -14.0,
            "quality": "final",
        }
    )

    h_default = schemas.compute_assembly_input_hash(
        scene_mp4_hashes=scene_mp4s,
        audio_manifest_hashes=manifests,
        beat_offset_hashes=offsets,
        music_cfg_hash=SHA_4,
    )
    assert h_default == legacy_manual

    h_sfx_on = schemas.compute_assembly_input_hash(
        scene_mp4_hashes=scene_mp4s,
        audio_manifest_hashes=manifests,
        beat_offset_hashes=offsets,
        music_cfg_hash=SHA_4,
        sfx_events_hashes=[("scene_01_hook", SHA_1)],
        enable_sfx=True,
    )
    h_sfx_off = schemas.compute_assembly_input_hash(
        scene_mp4_hashes=scene_mp4s,
        audio_manifest_hashes=manifests,
        beat_offset_hashes=offsets,
        music_cfg_hash=SHA_4,
        sfx_events_hashes=[("scene_01_hook", SHA_1)],
        enable_sfx=False,
    )
    assert h_sfx_on != legacy_manual
    assert h_sfx_off != h_sfx_on
