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
    assert final_meta.saturation == pytest.approx(1.04)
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


# ---------------------------------------------------------------------------
# v1.0.0 Regression Tests (P0-3 Parent Asset Prebuild & P1-5 Meta/Sidecars/Dedup/Subclasses)
# ---------------------------------------------------------------------------


def test_discover_scene_class_indirect_subclasses(tmp_path: Path) -> None:
    p2 = tmp_path / "two_level.py"
    p2.write_text(
        """\
from lecture_kit import LectureScene

class _SharedBase(LectureScene):
    def helper(self):
        pass

class ConcreteScene(_SharedBase):
    def construct(self):
        pass
""",
        encoding="utf-8",
    )
    assert rs.discover_scene_class(p2) == "ConcreteScene"

    p3 = tmp_path / "three_level.py"
    p3.write_text(
        """\
from lecture_kit import LectureScene

class _Level1(LectureScene):
    pass

class _Level2(_Level1):
    pass

class DeepLectureScene(_Level2):
    def construct(self):
        pass

class _TrailingPrivateHelper(LectureScene):
    pass
""",
        encoding="utf-8",
    )
    assert rs.discover_scene_class(p3) == "DeepLectureScene"

    p_cam = tmp_path / "indirect_camera.py"
    p_cam.write_text(
        """\
from manim import MovingCameraScene

class _CameraBase(MovingCameraScene):
    pass

class DerivedCamScene(_CameraBase):
    def construct(self):
        pass
""",
        encoding="utf-8",
    )
    assert rs.discover_scene_class(p_cam) == "DerivedCamScene"


def test_render_scenes_batch_deduplicates_scene_ids_preserving_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called_sids: list[str] = []

    def _fake_render_single(
        workspace_str: str,
        scene_id: str,
        **_kwargs: object,
    ) -> dict[str, object]:
        called_sids.append(scene_id)
        return {
            "ok": True,
            "scene_id": scene_id,
            "status": "cached",
            "cached": True,
            "render_meta": None,
        }

    monkeypatch.setattr(rs, "render_single_scene", _fake_render_single)
    monkeypatch.setattr(rs, "_prebuild_missing_scene_assets", lambda _ws, _ids: [])
    monkeypatch.setattr(rs, "_merge_render_meta_into_project", lambda _ws, _res: None)

    summary = rs.render_scenes_batch(
        tmp_path,
        scenes_arg="scene_02_beta, scene_01_alpha, scene_02_beta, scene_01_alpha",
        quality="draft",
        workers=1,
    )
    assert summary["ok"] is True
    assert called_sids == ["scene_02_beta", "scene_01_alpha"]
    assert [r["scene_id"] for r in summary["results"]] == ["scene_02_beta", "scene_01_alpha"]


def test_parent_prebuilds_assets_once_and_worker_never_mutates_project_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_ids = ["scene_01_pre", "scene_02_pre"]
    _init_project_manifest(tmp_path, scene_ids)

    sb_path = tmp_path / "02_pedagogy" / "director_storyboard.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_text(
        json.dumps(
            {
                "symbol_palette": {},
                "scenes": [
                    {
                        "scene_id": sid,
                        "assets": [
                            {
                                "asset_id": f"{sid}_hm",
                                "producer": "mpl_chart",
                                "width_px": 450,
                                "dpr": 2,
                                "expected_anchors": ["plot_area"],
                                "spec": {
                                    "chart_type": "heatmap",
                                    "height_px": 300,
                                    "values": [[0.1, 0.9], [0.8, 0.2]],
                                },
                            }
                        ],
                    }
                    for sid in scene_ids
                ],
            }
        ),
        encoding="utf-8",
    )

    minimal_scene = """\
from manim import FadeIn
from lecture_kit import LectureScene, MAIN_STAGE, SafeTitle, fit_in_zone


class MinimalAssetScene(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        t = SafeTitle("Asset Prebuild Test")
        self.timeline.wait_until("show_card")
        self.play(FadeIn(t), run_time=0.3)
        self.timeline.finish_beat("s01_b01")
        self.timeline.begin_beat("s01_b02")
        self.timeline.wait_until("highlight_route")
        self.timeline.finish_beat("s01_b02")
"""
    for sid in scene_ids:
        _write_audio_manifest(tmp_path, sid, duration_s=1.2)
        sdir = tmp_path / "04_scenes" / sid
        sdir.mkdir(parents=True)
        (sdir / "scene.py").write_text(minimal_scene, encoding="utf-8")

    # 1. Verify parent render_scenes_batch calls render_workspace_assets ONCE before workers
    calls: list[dict[str, object]] = []
    real_render_ws = ra.render_workspace_assets

    def _spy_render_ws(workspace: Path, **kwargs: object) -> dict[str, object]:
        calls.append({"workspace": workspace, **kwargs})
        return real_render_ws(workspace, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ra, "render_workspace_assets", _spy_render_ws)

    # Track ensure_assets flag passed to workers without needing full Manim execution
    worker_ensure_flags: list[bool] = []

    def _fake_worker(
        workspace_str: str,
        scene_id: str,
        *,
        ensure_assets: bool = True,
        **_kwargs: object,
    ) -> dict[str, object]:
        worker_ensure_flags.append(ensure_assets)
        # Assets MUST already exist on disk when worker starts!
        assert (
            Path(workspace_str) / "04_scenes" / scene_id / "assets" / "asset_index.json"
        ).is_file()
        return {
            "ok": True,
            "scene_id": scene_id,
            "status": "rendered",
            "cached": False,
            "render_meta": {
                "schema_version": "1.0",
                "scene_id": scene_id,
                "quality": "draft_480p15",
                "artifact_path": f"04_scenes/{scene_id}/draft_480p15.mp4",
                "code_hash": "sha256:" + "1" * 64,
                "render_input_hash": "sha256:" + "2" * 64,
                "mp4_sha256": "sha256:" + "3" * 64,
                "color_graded": True,
                "saturation": 1.04,
                "stream_spec": {
                    "codec": "h264",
                    "profile": "High",
                    "level": 31,
                    "width": 854,
                    "height": 480,
                    "fps": 15.0,
                    "pix_fmt": "yuv420p",
                    "video_track_timescale": 15000,
                    "color_space": "bt709",
                    "has_audio": False,
                    "duration_s": 1.2,
                    "frame_count": 18,
                },
                "geometry_passed": True,
                "geometry_error_count": 0,
                "has_timing_overrun": False,
                "max_overrun_s": 0.0,
                "contact_sheet_paths": [],
                "render_wall_s": 0.1,
            },
        }

    monkeypatch.setattr(rs, "render_single_scene", _fake_worker)
    batch = rs.render_scenes_batch(
        tmp_path, scenes_arg=",".join(scene_ids), quality="draft", workers=1
    )
    assert batch["ok"] is True
    assert len(calls) == 1
    assert calls[0]["scenes_arg"] == "scene_01_pre,scene_02_pre"
    assert calls[0]["update_project"] is True
    assert worker_ensure_flags == [False, False]

    proj = load_project_manifest(tmp_path / "project.json")
    for sid in scene_ids:
        assert proj.scenes[sid].assets_bundle_hash is not None
        assert proj.scenes[sid].draft_mp4_path == f"04_scenes/{sid}/draft_480p15.mp4"

    # 2. Standalone worker _ensure_scene_assets MUST pass update_project=False and never touch project.json
    shutil.rmtree(tmp_path / "04_scenes" / "scene_01_pre" / "assets")
    calls.clear()
    proj_before = (tmp_path / "project.json").read_bytes()
    rs._ensure_scene_assets(tmp_path, "scene_01_pre")
    assert len(calls) == 1
    assert calls[0]["scenes_arg"] == "scene_01_pre"
    assert calls[0]["update_project"] is False
    assert (tmp_path / "project.json").read_bytes() == proj_before


def test_tier_scoped_render_meta_cache_survival_and_stale_sidecar_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    scene_id = "scene_01_tiers"
    _init_project_manifest(tmp_path, [scene_id])
    _write_audio_manifest(tmp_path, scene_id, duration_s=1.5)
    scene_dir = tmp_path / "04_scenes" / scene_id
    scene_dir.mkdir(parents=True)
    (scene_dir / "scene.py").write_text(
        """\
from manim import FadeIn
from lecture_kit import LectureScene, SafeTitle


class TierCacheScene(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        t = SafeTitle("Tier Cache")
        self.timeline.wait_until("show_card")
        self.play(FadeIn(t), run_time=0.2)
        self.timeline.finish_beat("s01_b01")
        self.timeline.begin_beat("s01_b02")
        self.timeline.wait_until("highlight_route")
        self.timeline.finish_beat("s01_b02")
""",
        encoding="utf-8",
    )

    manim_invocations: list[str] = []
    sidecars_present_at_manim_start: list[tuple[bool, bool]] = []

    def _fake_manim_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        media_idx = cmd.index("--media_dir")
        media_dir = Path(cmd[media_idx + 1])
        tier = media_dir.name
        manim_invocations.append(tier)
        sidecars_present_at_manim_start.append(
            (
                (scene_dir / "geometry_report.json").exists(),
                (scene_dir / "actual_beat_offsets.json").exists(),
            )
        )
        raw_mp4 = media_dir / "videos" / "scene" / "TierCacheScene.mp4"
        raw_mp4.parent.mkdir(parents=True, exist_ok=True)
        raw_mp4.write_bytes(f"raw-{tier}-{len(manim_invocations)}".encode())
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    def _fake_normalize(
        raw_mp4: Path,
        out_mp4: Path,
        *,
        profile: dict[str, object],
        saturation: float,
    ) -> rs.StreamSpec:
        out_mp4.write_bytes(raw_mp4.read_bytes() + f"-sat{saturation:.2f}".encode())
        return rs.StreamSpec(
            codec="h264",
            profile="High",
            level=41 if profile["tier_name"] == "final_1080p30" else 31,
            width=int(profile["width"]),  # type: ignore[arg-type]
            height=int(profile["height"]),  # type: ignore[arg-type]
            fps=float(profile["fps"]),  # type: ignore[arg-type]
            pix_fmt="yuv420p",
            video_track_timescale=int(profile["timescale"]),  # type: ignore[arg-type]
            color_space="bt709",
            has_audio=False,
            duration_s=1.5,
            frame_count=round(1.5 * float(profile["fps"])),  # type: ignore[arg-type]
        )

    def _fake_extract_keyframes(
        _scene_py: Path, _mp4_path: Path, timestamps: list[float]
    ) -> list[Image.Image]:
        return [Image.new("RGB", (640, 360), (20, 30, 40)) for _ in timestamps]

    monkeypatch.setattr(rs.subprocess, "run", _fake_manim_run)
    monkeypatch.setattr(rs, "_normalize_video_with_ffmpeg", _fake_normalize)
    monkeypatch.setattr(rs, "extract_keyframes", _fake_extract_keyframes)

    # Seed stale sidecars and a stale second QA contact sheet before initial draft render
    (scene_dir / "geometry_report.json").write_text(
        json.dumps({"passed": False, "error_count": 9, "violations": []}), encoding="utf-8"
    )
    (scene_dir / "actual_beat_offsets.json").write_text(
        json.dumps({"has_overrun": True, "max_overrun_s": 5.0}), encoding="utf-8"
    )
    stale_sheet2 = scene_dir / "qa_contact_sheet_2.png"
    Image.new("RGB", (64, 64), (255, 0, 0)).save(stale_sheet2)

    # 1. Draft render -> must unlink stale sidecars & stale qa_contact_sheet_2.png
    r_draft1 = rs.render_scenes_batch(tmp_path, scenes_arg=scene_id, quality="draft", workers=1)
    assert r_draft1["ok"] is True
    assert r_draft1["results"][0]["cached"] is False
    assert sidecars_present_at_manim_start == [(False, False)]
    assert r_draft1["results"][0]["render_meta"]["geometry_passed"] is True
    assert r_draft1["results"][0]["render_meta"]["has_timing_overrun"] is False
    assert not stale_sheet2.exists(), "Stale qa_contact_sheet_2.png must be cleaned before writing"
    assert (scene_dir / "qa_contact_sheet.png").is_file()
    assert (scene_dir / "render_meta_draft.json").is_file()
    assert (scene_dir / "render_meta.json").is_file()

    # 2. Final render -> writes render_meta_final.json & mirrors legacy render_meta.json to final
    r_final1 = rs.render_scenes_batch(tmp_path, scenes_arg=scene_id, quality="final", workers=1)
    assert r_final1["ok"] is True
    assert r_final1["results"][0]["cached"] is False
    assert (scene_dir / "render_meta_final.json").is_file()
    legacy_after_final = RenderMeta.model_validate_json(
        (scene_dir / "render_meta.json").read_text(encoding="utf-8")
    )
    assert legacy_after_final.quality == "final_1080p30"

    # 3. Draft render AGAIN -> MUST hit render_meta_draft.json cache without invoking Manim!
    r_draft2 = rs.render_scenes_batch(tmp_path, scenes_arg=scene_id, quality="draft", workers=1)
    assert r_draft2["ok"] is True
    assert r_draft2["results"][0]["cached"] is True
    assert r_draft2["results"][0]["render_meta"]["quality"] == "draft_480p15"

    # 4. Final render AGAIN -> MUST ALSO hit render_meta_final.json cache!
    r_final2 = rs.render_scenes_batch(tmp_path, scenes_arg=scene_id, quality="final", workers=1)
    assert r_final2["ok"] is True
    assert r_final2["results"][0]["cached"] is True
    assert r_final2["results"][0]["render_meta"]["quality"] == "final_1080p30"

    assert manim_invocations == ["draft_480p15", "final_1080p30"]
