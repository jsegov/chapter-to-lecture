"""End-to-end headless ManimCE v0.22.1 render_scene.py smoke suite (TeX-free)."""

from __future__ import annotations

import json
import os
import shutil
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

import render_assets as ra
import render_scene as rs
from schemas import (
    ActualBeatOffsets,
    ProjectManifest,
    RenderMeta,
    SceneManifestEntry,
    load_project_manifest,
    save_project_manifest,
)


@pytest.fixture(autouse=True)
def _strip_latex_from_path(monkeypatch: pytest.MonkeyPatch) -> None:
    clean_path = os.pathsep.join(
        p
        for p in os.environ.get("PATH", "").split(os.pathsep)
        if p and not (Path(p) / "latex").exists() and not (Path(p) / "pdflatex").exists()
    )
    monkeypatch.setenv("PATH", clean_path)
    monkeypatch.setenv("CTL_PLUGIN_ROOT", str(REPO_ROOT))
    assert shutil.which("latex") is None


def _write_audio_manifest(workspace: Path, scene_id: str, duration_s: float = 3.0) -> Path:
    mid = round(duration_s / 2.0, 2)
    manifest = {
        "schema_version": "1.0",
        "scene_id": scene_id,
        "fps": 30,
        "sample_rate": 24000,
        "total_frames": round(duration_s * 30),
        "total_scene_duration_s": duration_s,
        "beats": [
            {
                "beat_id": "s01_b01",
                "tts_chunk_id": "s01_chunk_01",
                "audio_file": f"03_audio/{scene_id}/chunk01.wav",
                "timeline_start_s": 0.0,
                "speech_start_s": 0.0,
                "speech_end_s": mid - 0.1,
                "visual_hold_s": 0.1,
                "timeline_end_s": mid,
                "spoken_text": "Look at the diagram and formula.",
                "caption_text": "Look at the diagram and formula.",
                "cues": {"show_card": 0.2},
            },
            {
                "beat_id": "s01_b02",
                "tts_chunk_id": "s01_chunk_02",
                "audio_file": f"03_audio/{scene_id}/chunk02.wav",
                "timeline_start_s": mid,
                "speech_start_s": mid,
                "speech_end_s": duration_s - 0.2,
                "visual_hold_s": 0.2,
                "timeline_end_s": duration_s,
                "spoken_text": "Notice how chance agreement shifts.",
                "caption_text": "Notice how chance agreement shifts.",
                "cues": {"highlight_route": mid + 0.2},
            },
        ],
    }
    out = workspace / "03_audio" / f"{scene_id}_audio_manifest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return out


def _init_project_manifest(workspace: Path, scene_ids: list[str]) -> None:
    now = datetime.now(UTC)
    scenes = {
        sid: SceneManifestEntry(
            scene_id=sid,
            scene_index=idx + 1,
            audio_manifest_path=f"03_audio/{sid}_audio_manifest.json",
            code_path=f"04_scenes/{sid}/scene.py",
        )
        for idx, sid in enumerate(scene_ids)
    }
    manifest = ProjectManifest(
        book_id="test_book",
        chapter_id="ch04_smoke",
        chapter_title="Smoke Chapter",
        created_at=now,
        updated_at=now,
        scenes=scenes,
    )
    save_project_manifest(manifest, workspace / "project.json")


SMOKE_SCENE_CODE = """\
from manim import Create, Dot, FadeIn, LEFT, MoveAlongPath, RIGHT, UP
from lecture_kit import (
    EQUATION_DOCK,
    Formula,
    LEFT_ZONE,
    LectureScene,
    RIGHT_ZONE,
    SafeSampleSpace,
    SafeTitle,
    _C,
    fit_in_zone,
)


class SmokeGoldenScene(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        title = SafeTitle("Smoke Verification")
        card = self.load_card("smoke_flow", zone=LEFT_ZONE)
        eq = Formula(r"{{ \\kappa : k }} = \\frac{{{ P_o - P_e : num }}}{{{ 1 - P_e : den }}}")
        fit_in_zone(eq, EQUATION_DOCK)
        ss = SafeSampleSpace(height=2.2, width=2.2)
        ss.divide_horizontally([0.8, 0.2], colors=[_C.BLUE, _C.RED])
        ss.move_to(RIGHT_ZONE.center + UP * -0.4)

        self.timeline.wait_until("show_card")
        self.play(FadeIn(title), FadeIn(card), FadeIn(ss), Create(eq), run_time=0.6)
        self.timeline.finish_beat("s01_b01")

        self.timeline.begin_beat("s01_b02")
        spot = card.spotlight("phase_1")
        arr = card.arrow_to("phase_1", eq, side=RIGHT, target_side=LEFT, color=_C.YELLOW)
        route = card.route_mobject("loop_back_fail", color=_C.RED)
        dot = Dot(route.get_start(), color=_C.YELLOW, radius=0.08)
        dot._ctl_ignore_overlap = True

        self.timeline.wait_until("highlight_route")
        self.play(FadeIn(spot), Create(arr), FadeIn(dot), run_time=0.4)
        self.play(MoveAlongPath(dot, route), run_time=0.6)
        self.timeline.finish_beat("s01_b02")
"""


def test_render_scene_draft_and_final_stream_contract_and_contact_sheet(tmp_path: Path) -> None:
    scene_id = "scene_01_smoke"
    _init_project_manifest(tmp_path, [scene_id])
    _write_audio_manifest(tmp_path, scene_id, duration_s=3.0)

    # Compile a real D2 asset with route for AnchorOverlayCard
    assets_dir = tmp_path / "04_scenes" / scene_id / "assets"
    rec, _anc, _ = ra.compile_asset(
        {
            "asset_id": "smoke_flow",
            "producer": "d2_diagram",
            "dpr": 2,
            "expected_anchors": ["phase_1", "dec"],
            "expected_routes": ["loop_back_fail"],
            "spec": {
                "d2_source": (
                    "phase_1: Phase 1 { class: phase_blue\n  a: Step A { class: step }\n}\n"
                    "dec: Check { class: decision }\n"
                    "phase_1.a -> dec\n"
                    "dec -> phase_1.a: Retry { class: loop_back }\n"
                ),
                "route_aliases": {"dec -> phase_1.a": "loop_back_fail"},
            },
        },
        assets_dir=assets_dir,
        workspace_dir=tmp_path,
    )
    (assets_dir / "asset_index.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "scene_id": scene_id,
                "assets_bundle_hash": rec.spec_hash,
                "assets": {rec.asset_id: rec.model_dump(mode="json")},
            }
        ),
        encoding="utf-8",
    )

    scene_dir = tmp_path / "04_scenes" / scene_id
    (scene_dir / "scene.py").write_text(SMOKE_SCENE_CODE, encoding="utf-8")

    # 1. Draft render (480p15)
    draft_summary = rs.render_scenes_batch(
        tmp_path, scenes_arg=scene_id, quality="draft", workers=1
    )
    assert draft_summary["ok"] is True, draft_summary
    draft_meta = RenderMeta.model_validate_json(
        (scene_dir / "render_meta.json").read_text(encoding="utf-8")
    )
    assert draft_meta.quality == "draft_480p15"
    assert draft_meta.stream_spec.width == 854
    assert draft_meta.stream_spec.height == 480
    assert draft_meta.stream_spec.fps == 15.0
    assert draft_meta.stream_spec.video_track_timescale == 15000
    assert draft_meta.stream_spec.has_audio is False
    assert draft_meta.geometry_passed is True

    draft_offsets = ActualBeatOffsets.model_validate_json(
        (scene_dir / "actual_beat_offsets.json").read_text(encoding="utf-8")
    )
    assert draft_offsets.fps == 15
    assert draft_offsets.has_overrun is False

    # 2. Final render (1080p30)
    final_summary = rs.render_scenes_batch(
        tmp_path, scenes_arg=scene_id, quality="final", workers=1
    )
    assert final_summary["ok"] is True, final_summary

    # Verify isolated per-tier .manim_media/ directories
    assert (scene_dir / ".manim_media" / "draft_480p15").is_dir()
    assert (scene_dir / ".manim_media" / "final_1080p30").is_dir()

    final_mp4 = scene_dir / "final_1080p30.mp4"
    assert final_mp4.is_file()
    probed = rs.probe_video_stream(final_mp4)
    assert probed.codec == "h264"
    assert probed.profile == "High"
    assert probed.level == 41
    assert (probed.width, probed.height) == (1920, 1080)
    assert probed.fps == 30.0
    assert probed.pix_fmt == "yuv420p"
    assert probed.video_track_timescale == 30000
    assert probed.color_space == "bt709"
    assert probed.has_audio is False
    assert abs(probed.duration_s - 3.0) <= 0.1

    final_meta = RenderMeta.model_validate_json(
        (scene_dir / "render_meta.json").read_text(encoding="utf-8")
    )
    assert final_meta.quality == "final_1080p30"
    assert final_meta.color_graded is True
    assert final_meta.saturation == 1.30
    assert final_meta.geometry_passed is True
    assert final_meta.has_timing_overrun is False

    final_offsets = ActualBeatOffsets.model_validate_json(
        (scene_dir / "actual_beat_offsets.json").read_text(encoding="utf-8")
    )
    assert final_offsets.fps == 30
    assert final_offsets.has_overrun is False

    # Verify 1920x1080 3x3 contact sheet has non-blank tiles
    sheet_path = scene_dir / "qa_contact_sheet.png"
    assert sheet_path.is_file()
    with Image.open(sheet_path) as im:
        assert im.size == (1920, 1080)
        assert im.mode == "RGB"
        arr = np.asarray(im)
        assert float(arr.std()) > 5.0


def test_negative_geometry_catches_caption_intrusion_and_overlap(tmp_path: Path) -> None:
    scene_id = "scene_02_badgeo"
    _init_project_manifest(tmp_path, [scene_id])
    _write_audio_manifest(tmp_path, scene_id, duration_s=1.5)

    scene_dir = tmp_path / "04_scenes" / scene_id
    scene_dir.mkdir(parents=True)
    (scene_dir / "scene.py").write_text(
        """\
import numpy as np
from manim import FadeIn
from lecture_kit import Formula, LectureScene, ProseText


class BadGeoScene(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        low_label = ProseText("Caption Intruder", font_size=30).move_to(np.array([0.0, -3.4, 0.0]))
        eq1 = Formula(r"P_o - P_e").move_to(np.array([0.0, 0.5, 0.0]))
        eq2 = Formula(r"1 - P_e").move_to(np.array([0.0, 0.5, 0.0]))
        self.timeline.wait_until("show_card")
        self.play(FadeIn(low_label), FadeIn(eq1), FadeIn(eq2), run_time=0.4)
        self.timeline.finish_beat("s01_b01")
        self.timeline.begin_beat("s01_b02")
        self.timeline.wait_until("highlight_route")
        self.timeline.finish_beat("s01_b02")
""",
        encoding="utf-8",
    )

    res = rs.render_scenes_batch(tmp_path, scenes_arg=scene_id, quality="draft", workers=1)
    assert res["ok"] is True
    geo = json.loads((scene_dir / "geometry_report.json").read_text(encoding="utf-8"))
    assert geo["passed"] is False
    codes = {v["code"] for v in geo["violations"]}
    assert "CAPTION_ZONE_INTRUSION" in codes
    assert "MOBJECT_OVERLAP" in codes


def test_parallel_workers_atomic_project_merge_and_cache_hit(tmp_path: Path) -> None:
    scene_ids = ["scene_01_alpha", "scene_02_beta"]
    _init_project_manifest(tmp_path, scene_ids)

    simple_scene = """\
from manim import FadeIn
from lecture_kit import LectureScene, MAIN_STAGE, SafeTitle, Formula, fit_in_zone


class SimpleScene(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        t = SafeTitle("Parallel Test")
        eq = Formula(r"\\kappa = 0.72")
        fit_in_zone(eq, MAIN_STAGE)
        self.timeline.wait_until("show_card")
        self.play(FadeIn(t), FadeIn(eq), run_time=0.4)
        self.timeline.finish_beat("s01_b01")
        self.timeline.begin_beat("s01_b02")
        self.timeline.wait_until("highlight_route")
        self.timeline.finish_beat("s01_b02")
"""
    for sid in scene_ids:
        _write_audio_manifest(tmp_path, sid, duration_s=1.5)
        sdir = tmp_path / "04_scenes" / sid
        sdir.mkdir(parents=True)
        (sdir / "scene.py").write_text(simple_scene, encoding="utf-8")

    # Concurrent 2-worker batch render
    batch1 = rs.render_scenes_batch(
        tmp_path,
        scenes_arg=",".join(scene_ids),
        quality="draft",
        workers=2,
    )
    assert batch1["ok"] is True, batch1
    assert all(not r["cached"] for r in batch1["results"])

    # Verify atomic parent merge into project.json
    proj = load_project_manifest(tmp_path / "project.json")
    for sid in scene_ids:
        entry = proj.scenes[sid]
        assert entry.draft_mp4_path == f"04_scenes/{sid}/draft_480p15.mp4"
        assert entry.code_hash is not None and entry.code_hash.startswith("sha256:")
        assert entry.render_input_hash is not None and entry.render_input_hash.startswith("sha256:")
        assert entry.geometry_passed is True

    # Second run must hit scene-level SHA-256 cache
    batch2 = rs.render_scenes_batch(
        tmp_path,
        scenes_arg=",".join(scene_ids),
        quality="draft",
        workers=2,
    )
    assert batch2["ok"] is True
    assert all(r["cached"] is True for r in batch2["results"])
