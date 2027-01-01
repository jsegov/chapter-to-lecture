"""Phase 2 Wave 2-B offline tests for Computed-Truth runtime & linters.

Covers:
  - ``lecture_kit.py``: ``LectureScene.load_experiment()`` (SHA-256 verification,
    ``experiment_refs.json`` atomic write on ``tear_down()``, tamper & assertion guards)
    and ``mount_video_slot(apply_book_lut=..., strip_audio=...)`` (allowed in silence,
    rejected over active spoken narration, optional ``ambient_clips`` sidecar).
  - ``lint_storyboard.py``: Rules ``L16a``–``L16d`` (artifact SHA-256 + ``llm_simulated_raters``
    epistemic disclosure, <=35% demo runtime cap WARNING / ERROR w/ ``--strict``,
    orphan ``experiment_ref`` guard, ``omni_video`` ``strip_audio: false`` zero-narration-overlap)
    and ``L11`` domain-level world-map visual outro allowance vs ``Chapter 5`` / ``next video`` bans.
  - ``lint_scene.py``: 100% Python stdlib purity guard and Rule ``CTL021`` (live API/network,
    subprocess, file writes, raw experiment reads, unseeded RNG, ``depth_parallax_px > 6``,
    ``mount_video_slot(..., strip_audio=False)`` over narration, clean ``load_experiment()`` pass).
"""

from __future__ import annotations

import ast
import copy
import json
import os
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from manim import config, tempconfig
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
TESTS_DIR = REPO_ROOT / "tests"
LINT_SCENE_PY = SCRIPTS_DIR / "lint_scene.py"

for _p in (SCRIPTS_DIR, TESTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import lecture_kit as lk
import lint_scene
import lint_storyboard
from run_experiments import ExperimentIntegrityError
from schemas import (
    ExperimentArtifact,
    ExperimentAssertion,
    ExperimentRefsManifest,
    SfxEventManifest,
    VideoOverlayManifest,
    compute_experiment_artifact_sha256,
    save_json_atomic,
)
from test_lint_storyboard import _make_clean_storyboard, _prose_with_words
from test_lint_storyboard import _setup_workspace as _write_sb_workspace


@pytest.fixture(autouse=True)
def _isolate_manim_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep Manim temp media isolated and TeX stripped from PATH."""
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


# ---------------------------------------------------------------------------
# Fixtures & Builders
# ---------------------------------------------------------------------------


def _write_experiment_artifact(
    workspace: Path,
    exp_id: str,
    *,
    source_type: str = "deterministic_python_sim",
    epistemic_disclosure_required: bool = False,
    disclosure_note: str | None = None,
    assertions_passed: bool = True,
    metrics: dict[str, Any] | None = None,
) -> tuple[Path, ExperimentArtifact]:
    """Write a valid SHA-256 frozen ExperimentArtifact under ``02_pedagogy/experiments/``."""
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "exp_id": exp_id,
        "title": f"Experiment {exp_id}",
        "hypothesis": "Verify empirical agreement behavior under skew.",
        "domain": "cs_ml_engineering",
        "source_type": source_type,
        "epistemic_disclosure_required": epistemic_disclosure_required
        or source_type == "llm_simulated_raters",
        "disclosure_note": disclosure_note
        or (
            "Simulated multi-model LLM raters used for empirical demonstration; not human annotators."
            if source_type == "llm_simulated_raters"
            else None
        ),
        "script_path": f"02_pedagogy/experiments/{exp_id}.py",
        "script_sha256": "sha256:" + "a" * 64,
        "seed": 42,
        "parameters": {"n_traces": 50},
        "metrics": metrics or {"kappa": 0.43, "raw_agreement": 0.80},
        "traces": [{"trace_id": "T01", "verdict": "SPLIT"}],
        "series": {"skew": [0.5, 0.8, 0.95], "kappa": [0.81, 0.52, 0.25]},
        "summary_tables": [],
        "sanity_assertions": [
            ExperimentAssertion(
                name="kappa_in_bounds",
                passed=assertions_passed,
                expected="-1.0 <= kappa <= 1.0",
                actual="0.43" if assertions_passed else "nan",
            ).model_dump(mode="json")
        ],
        "created_at": datetime(2027, 1, 1, tzinfo=UTC).isoformat(),
    }
    payload["artifact_sha256"] = compute_experiment_artifact_sha256(payload)
    artifact = ExperimentArtifact.model_validate(payload)
    out_path = workspace / "02_pedagogy" / "experiments" / f"{exp_id}.json"
    save_json_atomic(out_path, artifact)
    return out_path, artifact


def _write_audio_manifest_with_silence(workspace: Path, scene_id: str) -> Path:
    """Create an audio manifest with silent cold open [0, 3s], speech [3, 8s], silent hold [8, 10s]."""
    manifest = {
        "schema_version": "1.0",
        "scene_id": scene_id,
        "fps": 30,
        "sample_rate": 24000,
        "total_frames": 300,
        "total_scene_duration_s": 10.0,
        "beats": [
            {
                "beat_id": "s01_b01",
                "tts_chunk_id": "s01_chunk_01",
                "audio_file": f"03_audio/{scene_id}/c1.wav",
                "timeline_start_s": 0.0,
                "speech_start_s": 0.0,
                "speech_end_s": 0.0,
                "visual_hold_s": 3.0,
                "timeline_end_s": 3.0,
                "spoken_text": "",
                "caption_text": "",
                "cues": {"cold_open": 0.0},
                "words": [],
            },
            {
                "beat_id": "s01_b02",
                "tts_chunk_id": "s01_chunk_01",
                "audio_file": f"03_audio/{scene_id}/c1.wav",
                "timeline_start_s": 3.0,
                "speech_start_s": 3.0,
                "speech_end_s": 8.0,
                "visual_hold_s": 2.0,
                "timeline_end_s": 10.0,
                "spoken_text": "Watch how agreement collapses under skew.",
                "caption_text": "Watch how agreement collapses under skew.",
                "cues": {"mid_speech": 5.0, "post_speech_hold": 8.0},
                "words": [
                    {"word": "Watch", "start_s": 3.1, "end_s": 3.6},
                    {"word": "how", "start_s": 3.7, "end_s": 4.0},
                    {"word": "agreement", "start_s": 4.1, "end_s": 5.2},
                    {"word": "collapses", "start_s": 5.3, "end_s": 6.4},
                    {"word": "under", "start_s": 6.5, "end_s": 7.1},
                    {"word": "skew.", "start_s": 7.2, "end_s": 7.9},
                ],
            },
        ],
    }
    path = workspace / "03_audio" / f"{scene_id}_audio_manifest.json"
    save_json_atomic(path, manifest)
    return path


def _write_video_asset(
    scene_dir: Path,
    asset_id: str,
    *,
    producer: str = "omni_video",
    with_ambient_wav: bool = False,
) -> Path:
    assets_dir = scene_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (1280, 720), (6, 9, 15, 255)).save(assets_dir / f"{asset_id}.png")
    mp4 = assets_dir / f"{asset_id}.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    if with_ambient_wav:
        (assets_dir / f"{asset_id}_ambient.wav").write_bytes(b"RIFF\x24\x00\x00\x00WAVE")
    (assets_dir / f"{asset_id}.anchors.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "asset_id": asset_id,
                "producer": producer,
                "spec_hash": "sha256:" + "b" * 64,
                "canvas_px": {
                    "width": 1280,
                    "height": 720,
                    "dpr": 1,
                    "physical_width": 1280,
                    "physical_height": 720,
                },
                "anchors": {},
                "routes": {},
                "mp4_path": f"04_scenes/{scene_dir.name}/assets/{asset_id}.mp4",
            }
        ),
        encoding="utf-8",
    )
    return mp4


# ---------------------------------------------------------------------------
# 1. LectureScene.load_experiment() & experiment_refs.json
# ---------------------------------------------------------------------------


def test_load_experiment_happy_path_writes_experiment_refs_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ch04_eval"
    scene_id = "scene_02_computed_truth"
    scene_dir = ws / "04_scenes" / scene_id
    scene_dir.mkdir(parents=True)

    _, art = _write_experiment_artifact(ws, "skew_paradox_sim", metrics={"kappa": 0.25})
    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))

    with tempconfig({"frame_rate": 30, "pixel_width": 1920, "pixel_height": 1080}):
        sc = lk.LectureScene()
        sc.setup()

        loaded = sc.load_experiment("skew_paradox_sim")
        assert loaded["exp_id"] == "skew_paradox_sim"
        assert loaded["metrics"]["kappa"] == pytest.approx(0.25)
        assert loaded["artifact_sha256"] == art.artifact_sha256
        assert len(sc._experiment_refs) == 1
        assert sc._loaded_experiments == [("skew_paradox_sim", art.artifact_sha256)]

        # Calling load_experiment twice deduplicates cleanly
        loaded_again = sc.load_experiment("02_pedagogy/experiments/skew_paradox_sim.json")
        assert loaded_again["artifact_sha256"] == art.artifact_sha256
        assert len(sc._experiment_refs) == 1

        sc.tear_down()

    refs_path = scene_dir / "experiment_refs.json"
    assert refs_path.is_file()
    manifest = ExperimentRefsManifest.model_validate_json(refs_path.read_text(encoding="utf-8"))
    assert manifest.scene_id == scene_id
    assert len(manifest.experiments) == 1
    assert manifest.experiments[0].exp_id == "skew_paradox_sim"
    assert manifest.experiments[0].artifact_path == "02_pedagogy/experiments/skew_paradox_sim.json"
    assert manifest.experiments[0].artifact_sha256 == art.artifact_sha256


def test_load_experiment_rejects_tampered_sha_failed_assertions_and_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ch04_tamper"
    scene_dir = ws / "04_scenes" / "scene_02_tamper"
    scene_dir.mkdir(parents=True)
    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))

    # 1. Tampered metric breaks artifact_sha256
    art_path, _ = _write_experiment_artifact(ws, "tampered_exp")
    raw = json.loads(art_path.read_text(encoding="utf-8"))
    raw["metrics"]["kappa"] = 0.99  # tampered without re-signing
    art_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")

    # 2. Failed sanity assertion rejected when require_assertions_passed=True
    _write_experiment_artifact(ws, "failed_assert_exp", assertions_passed=False)

    sc = lk.LectureScene()
    sc.setup()

    with pytest.raises(ExperimentIntegrityError, match="SHA-256"):
        sc.load_experiment("tampered_exp")

    with pytest.raises(ValueError, match="failed sanity assertions"):
        sc.load_experiment("failed_assert_exp")

    # Explicit opt-out require_assertions_passed=False allows reading for inspection
    loaded_failed = sc.load_experiment("failed_assert_exp", require_assertions_passed=False)
    assert loaded_failed["exp_id"] == "failed_assert_exp"

    # Missing file raises FileNotFoundError
    with pytest.raises(FileNotFoundError):
        sc.load_experiment("does_not_exist")


# ---------------------------------------------------------------------------
# 2. LectureScene.mount_video_slot(apply_book_lut=..., strip_audio=...)
# ---------------------------------------------------------------------------


def test_mount_video_slot_apply_book_lut_and_strip_audio_silence_vs_narration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ch04_omni_slot"
    scene_id = "scene_01_cold_open"
    scene_dir = ws / "04_scenes" / scene_id
    scene_dir.mkdir(parents=True)
    manifest_path = _write_audio_manifest_with_silence(ws, scene_id)
    _write_video_asset(scene_dir, "cold_open_omni", producer="omni_video", with_ambient_wav=True)
    _write_video_asset(scene_dir, "html_demo", producer="html_motion")

    monkeypatch.setenv("CTL_SCENE_DIR", str(scene_dir))
    monkeypatch.setenv("CTL_AUDIO_MANIFEST", str(manifest_path))

    # Draft mode ALSO enforces strip_audio=False narration overlap guard
    monkeypatch.setenv("CTL_RENDER_QUALITY", "draft")
    with tempconfig({"frame_rate": 15, "pixel_width": 854, "pixel_height": 480}):
        sc_draft = lk.LectureScene()
        sc_draft.setup()
        # Overlaps speech [3.0, 8.0] -> ValueError even in draft mode!
        with pytest.raises(ValueError, match="overlaps active spoken narration"):
            sc_draft.mount_video_slot(
                "cold_open_omni",
                zone=lk.FULL_BLEED,
                duration_s=3.5,
                start_s=0.0,
                strip_audio=False,
                bezel=False,
            )
        # Fits cleanly in silent cold open [0.0, 3.0] -> ALLOWED!
        sc_draft.mount_video_slot(
            "cold_open_omni",
            zone=lk.FULL_BLEED,
            duration_s=3.0,
            start_s=0.0,
            strip_audio=False,
            bezel=False,
        )

    # Final mode writes apply_book_lut & strip_audio into video_overlays.json + ambient_clips
    monkeypatch.setenv("CTL_RENDER_QUALITY", "final")
    with tempconfig({"frame_rate": 30, "pixel_width": 1920, "pixel_height": 1080}):
        sc_final = lk.LectureScene()
        sc_final.setup()

        # 1. Silent cold open [0.0, 3.0] with explicit apply_book_lut=True, strip_audio=False -> PASS
        sc_final.mount_video_slot(
            "cold_open_omni",
            zone=lk.FULL_BLEED,
            duration_s=3.0,
            start_s=0.0,
            apply_book_lut=True,
            strip_audio=False,
            bezel=False,
            register_as="omni_cold",
        )
        # 2. Pure post-speech silent hold [8.0, 10.0] via start_cue with auto apply_book_lut -> PASS
        sc_final.mount_video_slot(
            "cold_open_omni",
            zone=lk.FULL_BLEED,
            duration_s=2.0,
            start_cue="post_speech_hold",
            strip_audio=False,
            bezel=False,
            register_as="omni_hold",
        )
        # 3. Over spoken narration [4.0, 6.0] with default strip_audio=True -> PASS (html_motion -> LUT False)
        sc_final.mount_video_slot(
            "html_demo",
            zone=lk.MAIN_STAGE,
            duration_s=2.0,
            start_s=4.0,
            bezel=False,
            register_as="html_narrated",
        )
        # 4. Over spoken narration [4.0, 6.0] with strip_audio=False -> REJECTED!
        with pytest.raises(ValueError, match="s01_b02"):
            sc_final.mount_video_slot(
                "cold_open_omni",
                zone=lk.FULL_BLEED,
                duration_s=2.0,
                start_s=4.0,
                strip_audio=False,
                bezel=False,
            )
        # 5. Via mid_speech cue (t=5.0) with strip_audio=False -> REJECTED!
        with pytest.raises(ValueError, match="overlaps active spoken narration"):
            sc_final.mount_video_slot(
                "cold_open_omni",
                zone=lk.FULL_BLEED,
                duration_s=1.0,
                start_cue="mid_speech",
                strip_audio=False,
                bezel=False,
            )

        sc_final.tear_down()

    ov_manifest = VideoOverlayManifest.model_validate_json(
        (scene_dir / "video_overlays.json").read_text(encoding="utf-8")
    )
    assert len(ov_manifest.overlays) == 3
    ov_cold, ov_hold, ov_html = ov_manifest.overlays
    assert ov_cold.apply_book_lut is True
    assert ov_cold.strip_audio is False
    assert ov_hold.apply_book_lut is True  # auto-enabled for producer == "omni_video"
    assert ov_hold.strip_audio is False
    assert ov_html.apply_book_lut is False  # untouched CSS tokens for html_motion
    assert ov_html.strip_audio is True

    sfx_manifest = SfxEventManifest.model_validate_json(
        (scene_dir / "sfx_events.json").read_text(encoding="utf-8")
    )
    assert len(sfx_manifest.ambient_clips) == 2
    assert sfx_manifest.ambient_clips[0].wav_path.endswith("cold_open_omni_ambient.wav")


# ---------------------------------------------------------------------------
# 3. lint_storyboard.py Rules L16a–L16d
# ---------------------------------------------------------------------------


def test_l16a_artifact_integrity_and_simulated_rater_disclosure(tmp_path: Path) -> None:
    # 1. Valid deterministic_python_sim bound on scene + beat + asset -> 0 L16 errors
    sb_ok = _make_clean_storyboard()
    sb_ok["scenes"][1]["experiment_ref"] = "skew_sim"
    sb_ok["scenes"][1]["beats"][0]["visual_track"]["experiment_ref"] = "skew_sim"
    sb_ok["scenes"][1]["assets"] = [
        {
            "asset_id": "sim_replay",
            "producer": "html_motion",
            "template": "sim_playground_canvas",
            "data_ref": "experiments/skew_sim.json",
            "spec": {"title": "Skew Sweep"},
        }
    ]
    sb_ok["scenes"][1]["beats"][0]["visual_track"]["asset_refs"] = ["sim_replay"]
    ws_ok = _write_sb_workspace(tmp_path / "l16a_ok", sb_ok)
    _write_experiment_artifact(ws_ok, "skew_sim", source_type="deterministic_python_sim")
    rep_ok = lint_storyboard.lint_storyboard_data(sb_ok, workspace=ws_ok)
    assert not [f for f in rep_ok.findings if f.rule_id == "L16"], rep_ok.findings

    # 2. Missing experiment artifact -> L16a ERROR
    ws_missing = _write_sb_workspace(tmp_path / "l16a_missing", sb_ok)
    rep_missing = lint_storyboard.lint_storyboard_data(sb_ok, workspace=ws_missing)
    assert any(
        f.rule_id == "L16"
        and f.severity == "ERROR"
        and "[L16a]" in f.message
        and "not found" in f.message
        for f in rep_missing.findings
    )

    # 3. Tampered SHA-256 artifact -> L16a ERROR
    ws_tamper = _write_sb_workspace(tmp_path / "l16a_tamper", sb_ok)
    art_path, _ = _write_experiment_artifact(ws_tamper, "skew_sim")
    raw = json.loads(art_path.read_text(encoding="utf-8"))
    raw["metrics"]["kappa"] = 0.999
    art_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    rep_tamper = lint_storyboard.lint_storyboard_data(sb_ok, workspace=ws_tamper)
    assert any(
        f.rule_id == "L16"
        and f.severity == "ERROR"
        and "[L16a]" in f.message
        and "SHA-256" in f.message
        for f in rep_tamper.findings
    )

    # 4. Failed sanity assertion -> L16a ERROR
    ws_fail_assert = _write_sb_workspace(tmp_path / "l16a_fail_assert", sb_ok)
    _write_experiment_artifact(ws_fail_assert, "skew_sim", assertions_passed=False)
    rep_fa = lint_storyboard.lint_storyboard_data(sb_ok, workspace=ws_fail_assert)
    assert any(
        f.rule_id == "L16"
        and f.severity == "ERROR"
        and "[L16a]" in f.message
        and "assertion" in f.message.lower()
        for f in rep_fa.findings
    )

    # 5. llm_simulated_raters WITHOUT disclosure -> L16a ERROR
    sb_sim = copy.deepcopy(sb_ok)
    ws_sim_nodisc = _write_sb_workspace(tmp_path / "l16a_nodisc", sb_sim)
    _write_experiment_artifact(ws_sim_nodisc, "skew_sim", source_type="llm_simulated_raters")
    rep_nodisc = lint_storyboard.lint_storyboard_data(sb_sim, workspace=ws_sim_nodisc)
    assert any(
        f.rule_id == "L16"
        and f.severity == "ERROR"
        and "[L16a]" in f.message
        and "disclosure" in f.message.lower()
        for f in rep_nodisc.findings
    )

    # 6. llm_simulated_raters WITH deceptive human-annotator claim -> L16a ERROR
    sb_deceptive = copy.deepcopy(sb_sim)
    sb_deceptive["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = (
        'Three human annotators graded these fifty simulated traces <anchor id="coin_flip"/> '
        + _prose_with_words(40)
    )
    ws_dec = _write_sb_workspace(tmp_path / "l16a_deceptive", sb_deceptive)
    _write_experiment_artifact(ws_dec, "skew_sim", source_type="llm_simulated_raters")
    rep_dec = lint_storyboard.lint_storyboard_data(sb_deceptive, workspace=ws_dec)
    assert any(
        f.rule_id == "L16"
        and f.severity == "ERROR"
        and "[L16a]" in f.message
        and "falsely claims human annotators" in f.message
        for f in rep_dec.findings
    )

    # 7. llm_simulated_raters WITH transparent disclosure -> 0 L16 errors!
    sb_disclosed = copy.deepcopy(sb_sim)
    sb_disclosed["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = (
        'We ran three simulated LLM models rather than human reviewers <anchor id="coin_flip"/> '
        + _prose_with_words(38)
    )
    ws_disc = _write_sb_workspace(tmp_path / "l16a_disclosed", sb_disclosed)
    _write_experiment_artifact(ws_disc, "skew_sim", source_type="llm_simulated_raters")
    rep_disc = lint_storyboard.lint_storyboard_data(sb_disclosed, workspace=ws_disc)
    assert not [f for f in rep_disc.findings if f.rule_id == "L16"], rep_disc.findings


def test_l16b_computed_truth_runtime_cap_warning_and_strict_error(tmp_path: Path) -> None:
    # 5-scene storyboard has 10 beats (~173.4s). Putting experiment_ref on 4 beats (~68s = ~39% > 35%).
    sb = _make_clean_storyboard()
    for s_idx in (1, 2):
        sb["scenes"][s_idx]["experiment_ref"] = "skew_sim"
        for b in sb["scenes"][s_idx]["beats"]:
            b["visual_track"]["experiment_ref"] = "skew_sim"

    ws = _write_sb_workspace(tmp_path / "l16b_over", sb)
    _write_experiment_artifact(ws, "skew_sim", source_type="deterministic_python_sim")

    rep_warn = lint_storyboard.lint_storyboard_data(sb, workspace=ws, strict=False)
    assert rep_warn.metrics.computed_truth_runtime_ratio > 0.35
    l16b_warn = [f for f in rep_warn.findings if f.rule_id == "L16" and "[L16b]" in f.message]
    assert len(l16b_warn) == 1
    assert l16b_warn[0].severity == "WARNING"

    rep_strict = lint_storyboard.lint_storyboard_data(sb, workspace=ws, strict=True)
    l16b_err = [f for f in rep_strict.findings if f.rule_id == "L16" and "[L16b]" in f.message]
    assert len(l16b_err) == 1
    assert l16b_err[0].severity == "ERROR"
    assert rep_strict.passed is False

    # Reducing to 2 beats (~33.6s = ~19.4% <= 35%) clears L16b cleanly
    sb_ok = copy.deepcopy(sb)
    sb_ok["scenes"][2]["experiment_ref"] = None
    for b in sb_ok["scenes"][2]["beats"]:
        b["visual_track"]["experiment_ref"] = None
    rep_ok = lint_storyboard.lint_storyboard_data(sb_ok, workspace=ws, strict=True)
    assert rep_ok.metrics.computed_truth_runtime_ratio <= 0.35
    assert not [f for f in rep_ok.findings if f.rule_id == "L16" and "[L16b]" in f.message]


def test_l16c_orphaned_scene_experiment_ref_rejected_vs_bound(tmp_path: Path) -> None:
    sb_orphan = _make_clean_storyboard()
    sb_orphan["scenes"][1]["experiment_ref"] = "unused_exp"
    ws = _write_sb_workspace(tmp_path / "l16c", sb_orphan)
    _write_experiment_artifact(ws, "unused_exp", source_type="deterministic_python_sim")

    rep_orphan = lint_storyboard.lint_storyboard_data(sb_orphan, workspace=ws)
    assert any(
        f.rule_id == "L16" and f.severity == "ERROR" and "[L16c]" in f.message
        for f in rep_orphan.findings
    )

    # Binding via an asset data_ref resolves L16c
    sb_asset_bound = copy.deepcopy(sb_orphan)
    sb_asset_bound["scenes"][1]["assets"] = [
        {
            "asset_id": "exp_panel",
            "producer": "html_motion",
            "template": "eval_harness_replay",
            "spec": {"title": "Replay", "data_ref": "02_pedagogy/experiments/unused_exp.json"},
        }
    ]
    rep_asset = lint_storyboard.lint_storyboard_data(sb_asset_bound, workspace=ws)
    assert not [f for f in rep_asset.findings if f.rule_id == "L16" and "[L16c]" in f.message]

    # Binding via beat.visual_track.experiment_ref also resolves L16c
    sb_beat_bound = copy.deepcopy(sb_orphan)
    sb_beat_bound["scenes"][1]["beats"][0]["visual_track"]["experiment_ref"] = "unused_exp"
    rep_beat = lint_storyboard.lint_storyboard_data(sb_beat_bound, workspace=ws)
    assert not [f for f in rep_beat.findings if f.rule_id == "L16" and "[L16c]" in f.message]


def test_l16d_omni_video_strip_audio_false_zero_narration_overlap(tmp_path: Path) -> None:
    # 1. strip_audio=False on a narrated beat -> L16d ERROR
    sb_bad = _make_clean_storyboard()
    sb_bad["scenes"][1]["assets"] = [
        {
            "asset_id": "omni_morph",
            "producer": "omni_video",
            "spec": {"omni_mode": "first_last_interp", "duration_s": 3.0, "strip_audio": False},
        }
    ]
    sb_bad["scenes"][1]["beats"][0]["visual_track"]["asset_refs"] = ["omni_morph"]
    ws = _write_sb_workspace(tmp_path / "l16d", sb_bad)
    rep_bad = lint_storyboard.lint_storyboard_data(sb_bad, workspace=ws)
    assert any(
        f.rule_id == "L16"
        and f.severity == "ERROR"
        and "[L16d]" in f.message
        and f.beat_id == "s02_b01"
        for f in rep_bad.findings
    )

    # 2. Default strip_audio=True on a narrated beat -> 0 L16d errors
    sb_muted = copy.deepcopy(sb_bad)
    sb_muted["scenes"][1]["assets"][0]["spec"]["strip_audio"] = True
    rep_muted = lint_storyboard.lint_storyboard_data(sb_muted, workspace=ws)
    assert not [f for f in rep_muted.findings if f.rule_id == "L16" and "[L16d]" in f.message]

    # 3. strip_audio=False on a silent cold-open beat (spoken_text == "") -> 0 L16d errors!
    sb_silent = copy.deepcopy(sb_bad)
    sb_silent["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = ""
    sb_silent["scenes"][1]["beats"][0]["audio_track"]["caption_text"] = ""
    sb_silent["scenes"][1]["beats"][0]["visual_track"]["visual_events"] = [
        {
            "trigger": "beat_start",
            "action": "Play cold-open ambient morph",
            "target_asset": "omni_morph",
        }
    ]
    rep_silent = lint_storyboard.lint_storyboard_data(sb_silent, workspace=ws)
    assert not [f for f in rep_silent.findings if f.rule_id == "L16" and "[L16d]" in f.message]

    # 4. strip_audio=False triggered at speech_end fitting inside visual_hold_s -> 0 L16d errors!
    sb_hold = copy.deepcopy(sb_bad)
    sb_hold["scenes"][1]["beats"][0]["audio_track"]["visual_hold_s"] = 3.0
    sb_hold["scenes"][1]["beats"][0]["visual_track"]["visual_events"].append(
        {
            "trigger": "speech_end",
            "action": "Play silent-hold stinger",
            "target_asset": "omni_morph",
            "duration_hint_sec": 2.5,
        }
    )
    rep_hold = lint_storyboard.lint_storyboard_data(sb_hold, workspace=ws)
    assert not [f for f in rep_hold.findings if f.rule_id == "L16" and "[L16d]" in f.message]

    # 5. Explicit start_s/duration_s overlapping speech -> L16d ERROR
    sb_explicit = copy.deepcopy(sb_bad)
    sb_explicit["scenes"][1]["assets"][0]["spec"]["start_s"] = 2.0
    rep_exp = lint_storyboard.lint_storyboard_data(sb_explicit, workspace=ws)
    assert any(
        f.rule_id == "L16" and f.severity == "ERROR" and "[L16d]" in f.message
        for f in rep_exp.findings
    )


# ---------------------------------------------------------------------------
# 4. lint_storyboard.py Rule L11 Domain-Level World-Map Outro Clarification
# ---------------------------------------------------------------------------


def test_l11_allows_domain_world_map_outro_and_bans_chapter_and_next_video(tmp_path: Path) -> None:
    # 1. Domain-framed Act 7 world-map visual outro passes L11 with 0 leaks!
    sb_domain = _make_clean_storyboard()
    outro_scene = sb_domain["scenes"][-1]
    outro_scene["assets"] = [
        {
            "asset_id": "world_outro_flyout",
            "producer": "html_motion",
            "template": "world_map_flyin",
            "spec": {
                "title": "Evaluation Campus",
                "outro_label": "Automated Judges",
                "districts": [
                    {
                        "district_id": "alignment_plaza",
                        "label": "Alignment Plaza",
                        "stage_tag": "HUMAN ALIGNMENT",
                        "chapter_id": "ch04_alignment",  # internal linkage only
                    },
                    {
                        "district_id": "measure_foundry",
                        "label": "Measure Foundry · Automated Judges",
                        "stage_tag": "AUTOMATED JUDGES",
                        "chapter_id": "ch05_judges",  # internal linkage only
                    },
                ],
            },
        }
    ]
    outro_scene["web_scene_spec"] = {
        "title": "Discipline World Map",
        "districts": [
            {
                "district_id": "measure_foundry",
                "label": "Automated Judges Tower",
                "stage_tag": "NEXT FRONTIER · AUTOMATED JUDGES",
                "chapter_id": "ch05_judges",
            }
        ],
    }
    outro_scene["beats"][1]["visual_track"]["asset_refs"] = ["world_outro_flyout"]
    outro_scene["beats"][1]["visual_track"]["layout_zones"]["main_stage"] = (
        "Pull out over world map, lighting up Automated Judges tower along the skyway"
    )
    outro_prose = (
        "That closes our reliability yardstick cleanly and opens up the next engineering "
        "puzzle: how do we calibrate an automated judge against that human yardstick at scale?"
    )
    outro_scene["beats"][1]["audio_track"]["spoken_text"] = outro_prose
    outro_scene["beats"][1]["audio_track"]["caption_text"] = outro_prose

    ws_domain = _write_sb_workspace(tmp_path / "l11_domain_ok", sb_domain)
    rep_domain = lint_storyboard.lint_storyboard_data(sb_domain, workspace=ws_domain)
    assert rep_domain.metrics.standalone_leak_count == 0, rep_domain.findings
    assert not [f for f in rep_domain.findings if f.rule_id == "L11"]

    # 2. Strict ERROR bans on "Chapter 5", "next video", "next chapter", "see the book", "Further Reading"
    for case_name, mutator, expected_substr in (
        (
            "spoken_next_video",
            lambda s: s["scenes"][-1]["beats"][1]["audio_track"].update(
                {
                    "spoken_text": _prose_with_words(30)
                    + " Tune into the next video to learn about automated judges.",
                    "caption_text": "Tune into the next video to learn about automated judges.",
                }
            ),
            "next video",
        ),
        (
            "spoken_chapter_5",
            lambda s: s["scenes"][-1]["beats"][1]["audio_track"].update(
                {
                    "spoken_text": _prose_with_words(30) + " Chapter 5 covers automated judges.",
                    "caption_text": "Chapter 5 covers automated judges.",
                }
            ),
            "Chapter 5",
        ),
        (
            "spoken_next_chapter",
            lambda s: s["scenes"][-1]["beats"][1]["audio_track"].update(
                {
                    "spoken_text": _prose_with_words(30)
                    + " We explore judges in the next chapter.",
                    "caption_text": "We explore judges in the next chapter.",
                }
            ),
            "next chapter",
        ),
        (
            "spoken_see_the_book",
            lambda s: s["scenes"][-1]["beats"][1]["audio_track"].update(
                {
                    "spoken_text": _prose_with_words(30) + " See the book for full derivations.",
                    "caption_text": "See the book for full derivations.",
                }
            ),
            "See the book",
        ),
        (
            "spoken_further_reading",
            lambda s: s["scenes"][-1]["beats"][1]["audio_track"].update(
                {
                    "spoken_text": _prose_with_words(30)
                    + " Pause on Further Reading for references.",
                    "caption_text": "Pause on Further Reading for references.",
                }
            ),
            "Further Reading",
        ),
        (
            "world_map_district_chapter_5_leak",
            lambda s: s["scenes"][-1]["assets"][0]["spec"]["districts"][1].update(
                {"label": "Chapter 5: Automated Judges"}
            ),
            "Chapter 5",
        ),
        (
            "world_map_web_spec_next_video_leak",
            lambda s: s["scenes"][-1]["web_scene_spec"]["districts"][0].update(
                {"stage_tag": "NEXT VIDEO · AUTOMATED JUDGES"}
            ),
            "NEXT VIDEO",
        ),
    ):
        sb_bad = copy.deepcopy(sb_domain)
        mutator(sb_bad)
        ws_bad = _write_sb_workspace(tmp_path / f"l11_{case_name}", sb_bad)
        rep_bad = lint_storyboard.lint_storyboard_data(sb_bad, workspace=ws_bad)
        l11_errs = [f for f in rep_bad.findings if f.rule_id == "L11" and f.severity == "ERROR"]
        assert any(expected_substr.lower() in f.message.lower() for f in l11_errs), (
            f"Expected L11 ERROR containing {expected_substr!r} for {case_name}; got {l11_errs}"
        )


# ---------------------------------------------------------------------------
# 5. lint_scene.py Rule CTL021 & 100% Stdlib Guard
# ---------------------------------------------------------------------------


def test_lint_scene_remains_100_percent_stdlib() -> None:
    stdlib = sys.stdlib_module_names
    for script_path, allowed_local in (
        (LINT_SCENE_PY, {"ctl_tokens"}),
        (SCRIPTS_DIR / "ctl_tokens.py", set()),
    ):
        tree = ast.parse(script_path.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        non_stdlib = imported - stdlib - allowed_local
        assert not non_stdlib, (
            f"{script_path.name} must stay 100% Python stdlib; found: {non_stdlib}"
        )


@pytest.mark.parametrize(
    "snippet",
    [
        "import google.genai\n",
        "from google import genai\nclient = genai.Client()\n",
        "from google.genai import Client\nc = Client()\n",
        "client = genai.Client()\n",
        "import urllib.request\nurllib.request.urlopen('https://example.com')\n",
        "from urllib.request import urlopen\nurlopen('https://example.com')\n",
        "import requests\nrequests.get('https://example.com')\n",
        "import httpx\nhttpx.get('https://example.com')\n",
        "import subprocess\nsubprocess.run(['python', 'x.py'])\n",
        "from subprocess import Popen\nPopen(['ls'])\n",
        "subprocess.run(['echo', 'hi'])\n",
        "subprocess.Popen(['echo', 'hi'])\n",
        "open('out.json', 'w')\n",
        "Path('out.json').open('w')\n",
        "Path('out.json').write_text('{}')\n",
        "Path('out.bin').write_bytes(b'123')\n",
        "open('02_pedagogy/experiments/skew.json')\n",
        "Path('02_pedagogy/experiments/skew.json').read_text()\n",
        "(ws / '02_pedagogy' / 'experiments' / 'skew.json').read_text()\n",
        "import random\nx = random.random()\n",
        "import numpy as np\nx = np.random.rand(5)\n",
        "import numpy as np\nrng = np.random.default_rng()\n",
        "d = self.load_diorama('iso', depth_parallax_px=12)\n",
        "depth_parallax_px = -10\n",
    ],
)
def test_ctl021_read_only_scene_guard_catches_violations(snippet: str) -> None:
    rep = lint_scene.lint_source(snippet)
    ctl021 = [d for d in rep.diagnostics if d.rule_id == "CTL021" and d.severity == "ERROR"]
    assert ctl021, f"Expected CTL021 ERROR for snippet:\n{snippet}\nGot: {rep.diagnostics}"


def test_ctl021_passes_clean_load_experiment_and_seeded_rng() -> None:
    clean_src = """\
import numpy as np
from manim import FadeIn
from lecture_kit import FULL_BLEED, LectureScene, ProseText

class CleanComputedTruthScene(LectureScene):
    def construct(self):
        exp = self.load_experiment("skew_paradox_sim")
        rng = np.random.default_rng(42)
        jitter = float(rng.normal(0.0, 0.01))
        depth_parallax_px = 4
        lbl = ProseText(f"Kappa {exp['metrics']['kappa']:.2f}", font="Inter")
        self.mount_video_slot(
            "omni_clip",
            duration_s=3.0,
            bezel=False,
            zone=FULL_BLEED,
            strip_audio=True,
        )
        self.play(FadeIn(lbl))
"""
    rep = lint_scene.lint_source(clean_src)
    assert not [d for d in rep.diagnostics if d.rule_id == "CTL021"], rep.diagnostics
    assert rep.error_count == 0, rep.diagnostics


def test_ctl021_static_mount_video_slot_strip_audio_false_detection(tmp_path: Path) -> None:
    ws = tmp_path / "ctl021_audio"
    scene_id = "scene_01_audio_guard"
    manifest_path = _write_audio_manifest_with_silence(ws, scene_id)
    scene_path = ws / "04_scenes" / scene_id / "scene.py"
    scene_path.parent.mkdir(parents=True)

    # 1. strip_audio=False inside narrated beat s01_b02 -> CTL021 ERROR
    bad_beat_src = """\
from lecture_kit import FULL_BLEED, LectureScene
class S(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b02")
        self.mount_video_slot("omni_clip", duration_s=2.0, zone=FULL_BLEED, bezel=False, strip_audio=False)
        self.timeline.finish_beat("s01_b02")
"""
    rep_bad_beat = lint_scene.lint_source(
        bad_beat_src, path=scene_path, audio_manifest=manifest_path
    )
    assert any(
        d.rule_id == "CTL021" and d.severity == "ERROR" and "strip_audio=False" in d.message
        for d in rep_bad_beat.diagnostics
    ), rep_bad_beat.diagnostics

    # 2. strip_audio=False with explicit start_s overlapping speech [3, 8] -> CTL021 ERROR
    bad_span_src = """\
from lecture_kit import FULL_BLEED, LectureScene
class S(LectureScene):
    def construct(self):
        self.mount_video_slot("omni_clip", duration_s=2.0, start_s=4.0, zone=FULL_BLEED, bezel=False, strip_audio=False)
"""
    rep_bad_span = lint_scene.lint_source(
        bad_span_src, path=scene_path, audio_manifest=manifest_path
    )
    assert any(
        d.rule_id == "CTL021" and d.severity == "ERROR" and "overlaps spoken narration" in d.message
        for d in rep_bad_span.diagnostics
    ), rep_bad_span.diagnostics

    # 3. strip_audio=False inside silent cold-open beat s01_b01 AND silent hold [8, 10] -> 0 CTL021 issues!
    clean_silent_src = """\
from lecture_kit import FULL_BLEED, LectureScene
class S(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        self.mount_video_slot("omni_clip", duration_s=3.0, start_s=0.0, zone=FULL_BLEED, bezel=False, strip_audio=False)
        self.timeline.finish_beat("s01_b01")
        self.mount_video_slot("omni_clip", duration_s=2.0, start_cue="post_speech_hold", zone=FULL_BLEED, bezel=False, strip_audio=False)
"""
    rep_clean = lint_scene.lint_source(
        clean_silent_src, path=scene_path, audio_manifest=manifest_path
    )
    assert not [d for d in rep_clean.diagnostics if d.rule_id == "CTL021"], rep_clean.diagnostics

    # 4. strip_audio=False inside begin_beat(...) without audio manifest -> CTL021 WARNING
    rep_warn = lint_scene.lint_source(bad_beat_src)
    assert any(
        d.rule_id == "CTL021" and d.severity == "WARNING" and "strip_audio=False" in d.message
        for d in rep_warn.diagnostics
    ), rep_warn.diagnostics
