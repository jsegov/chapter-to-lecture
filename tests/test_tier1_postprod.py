"""V4 Wave 3b Step 4 FFmpeg post-production, sidecar hygiene & hash-sync test suite (100% offline)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import render_assets as ra
import render_scene as rs
from schemas import (
    BookVisualBible,
    ProjectConfig,
    ProjectManifest,
    ReferencePlateRecord,
    SceneManifestEntry,
    VideoOverlayManifest,
    VideoOverlaySpec,
    compute_visual_bible_sha256,
    file_sha256,
    save_project_manifest,
    save_visual_bible,
)

# ---------------------------------------------------------------------------
# Fast Synthetic FFmpeg Helpers (100% Offline, < 0.3s each)
# ---------------------------------------------------------------------------


def _make_solid_or_drawn_mp4(
    out_mp4: Path,
    image: Image.Image,
    *,
    duration_s: float = 1.0,
    fps: int = 30,
    tag_bt709: bool = True,
) -> Path:
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    frame_png = out_mp4.with_suffix(".src.png")
    image.convert("RGB").save(frame_png, format="PNG")
    cmd = [
        ffmpeg_bin,
        "-y",
        "-v",
        "error",
        "-loop",
        "1",
        "-framerate",
        str(fps),
        "-t",
        f"{duration_s:.4f}",
        "-i",
        str(frame_png),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "10",
    ]
    if tag_bt709:
        cmd.extend(
            [
                "-vf",
                "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                "-colorspace",
                "bt709",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-color_range",
                "tv",
            ]
        )
    cmd.append(str(out_mp4))
    subprocess.run(cmd, check=True, capture_output=True)
    return out_mp4


def _extract_frame_rgb(mp4_path: Path, timestamp_s: float) -> np.ndarray:
    import io

    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    res = subprocess.run(
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-ss",
            f"{max(0.0, timestamp_s):.4f}",
            "-i",
            str(mp4_path),
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    with Image.open(io.BytesIO(res.stdout)) as im:
        return np.asarray(im.convert("RGB"), dtype=np.int16)


def _extract_frame_by_index(mp4_path: Path, frame_idx: int) -> np.ndarray:
    import io

    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    res = subprocess.run(
        [
            ffmpeg_bin,
            "-v",
            "error",
            "-i",
            str(mp4_path),
            "-vf",
            f"select=eq(n\\,{int(frame_idx)})",
            "-fps_mode",
            "passthrough",
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    with Image.open(io.BytesIO(res.stdout)) as im:
        return np.asarray(im.convert("RGB"), dtype=np.int16)


def _write_minimal_scene_workspace(
    workspace: Path,
    scene_id: str = "scene_01_postprod",
    *,
    config: ProjectConfig | None = None,
    music_mood: str | None = "derivation",
    assets: list[dict[str, object]] | None = None,
) -> Path:
    now = datetime.now(UTC)
    proj = ProjectManifest(
        book_id="test_book",
        chapter_id="ch01_postprod",
        chapter_title="Postprod Test",
        created_at=now,
        updated_at=now,
        config=config or ProjectConfig(),
        scenes={
            scene_id: SceneManifestEntry(
                scene_id=scene_id,
                scene_index=1,
                audio_manifest_path=f"03_audio/{scene_id}_audio_manifest.json",
                code_path=f"04_scenes/{scene_id}/scene.py",
            )
        },
    )
    save_project_manifest(proj, workspace / "project.json")

    sb_scene: dict[str, object] = {
        "scene_id": scene_id,
        "assets": assets or [],
    }
    if music_mood is not None:
        sb_scene["music_mood"] = music_mood
    sb_path = workspace / "02_pedagogy" / "director_storyboard.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_text(
        json.dumps({"symbol_palette": {}, "scenes": [sb_scene]}, indent=2),
        encoding="utf-8",
    )

    audio_manifest = {
        "schema_version": "1.0",
        "scene_id": scene_id,
        "fps": 30,
        "sample_rate": 24000,
        "total_frames": 45,
        "total_scene_duration_s": 1.5,
        "beats": [
            {
                "beat_id": "s01_b01",
                "tts_chunk_id": "s01_chunk_01",
                "audio_file": f"03_audio/{scene_id}/chunk01.wav",
                "timeline_start_s": 0.0,
                "speech_start_s": 0.0,
                "speech_end_s": 1.3,
                "visual_hold_s": 0.2,
                "timeline_end_s": 1.5,
                "spoken_text": "Inspect the post-production output.",
                "caption_text": "Inspect the post-production output.",
                "cues": {"show": 0.2},
            }
        ],
    }
    am_path = workspace / "03_audio" / f"{scene_id}_audio_manifest.json"
    am_path.parent.mkdir(parents=True, exist_ok=True)
    am_path.write_text(json.dumps(audio_manifest, indent=2), encoding="utf-8")

    scene_dir = workspace / "04_scenes" / scene_id
    scene_dir.mkdir(parents=True, exist_ok=True)
    (scene_dir / "scene.py").write_text(
        """\
from manim import FadeIn
from lecture_kit import LectureScene, SafeTitle


class PostProdTestScene(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        t = SafeTitle("PostProd Test")
        self.timeline.wait_until("show")
        self.play(FadeIn(t), run_time=0.2)
        self.timeline.finish_beat("s01_b01")
""",
        encoding="utf-8",
    )
    return scene_dir


# ---------------------------------------------------------------------------
# 1. Planar-RGB Optical Bloom Tests (Zero Purple Shift + Soft Halo + Draft Skip)
# ---------------------------------------------------------------------------


def test_planar_rgb_bloom_zero_purple_shift_soft_halo_and_draft_skip(tmp_path: Path) -> None:
    w, h = 640, 360
    im = Image.new("RGB", (w, h), (11, 17, 28))  # Obsidian #0B111C
    draw = ImageDraw.Draw(im)
    draw.rectangle([180, 60, 460, 110], fill=(88, 196, 221))  # Bright cyan #58C4DD
    draw.rectangle([180, 150, 460, 250], fill=(255, 255, 255))  # Peak white highlight >185
    raw_mp4 = _make_solid_or_drawn_mp4(tmp_path / "raw_obsidian.mp4", im, duration_s=1.0, fps=30)

    final_profile = rs.QUALITY_PROFILES["final"]
    draft_profile = rs.QUALITY_PROFILES["draft"]

    out_nobloom = tmp_path / "final_nobloom.mp4"
    out_bloom = tmp_path / "final_bloom.mp4"
    out_draft_bloom = tmp_path / "draft_bloom.mp4"
    out_draft_nobloom = tmp_path / "draft_nobloom.mp4"

    rs._normalize_video_with_ffmpeg(
        raw_mp4,
        out_nobloom,
        profile=final_profile,
        saturation=1.30,
        enable_bloom=False,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
    )
    spec_bloom = rs._normalize_video_with_ffmpeg(
        raw_mp4,
        out_bloom,
        profile=final_profile,
        saturation=1.30,
        enable_bloom=True,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
    )

    assert spec_bloom.codec == "h264"
    assert spec_bloom.profile == "High"
    assert spec_bloom.level == 41
    assert spec_bloom.fps == 30.0
    assert spec_bloom.pix_fmt == "yuv420p"
    assert spec_bloom.video_track_timescale == 30000
    assert spec_bloom.color_space == "bt709"
    assert spec_bloom.has_audio is False

    base_arr = _extract_frame_rgb(out_nobloom, 0.5)
    bloom_arr = _extract_frame_rgb(out_bloom, 0.5)

    # 1. Obsidian corners must have ZERO purple tint (<= 2 channel delta vs non-bloom baseline)
    for cx, cy in ((8, 8), (w - 9, 8), (8, h - 9), (w - 9, h - 9)):
        r0, g0, b0 = base_arr[cy, cx]
        r1, g1, b1 = bloom_arr[cy, cx]
        assert abs(int(r1) - int(r0)) <= 2, f"Corner ({cx},{cy}) R shifted: {r0} -> {r1}"
        assert abs(int(g1) - int(g0)) <= 2, f"Corner ({cx},{cy}) G shifted: {g0} -> {g1}"
        assert abs(int(b1) - int(b0)) <= 2, f"Corner ({cx},{cy}) B shifted: {b0} -> {b1}"
        # Explicitly verify NO YUV magenta wash (R must stay well below B)
        assert int(r1) < int(b1), f"Purple wash detected at ({cx},{cy}): {(r1, g1, b1)}"

    # 2. Dark pixels immediately adjacent to bright white highlight bar must gain a soft halo
    halo_before = base_arr[170:230, 172:178].mean(axis=(0, 1))
    halo_after = bloom_arr[170:230, 172:178].mean(axis=(0, 1))
    assert float(halo_after.mean() - halo_before.mean()) >= 1.5, (
        f"Expected soft halo glow next to highlight: before={halo_before}, after={halo_after}"
    )
    assert np.all(halo_after > halo_before), (
        f"Expected every RGB channel in adjacent halo to brighten: {halo_before} -> {halo_after}"
    )

    # 3. Draft mode must NEVER run bloom (both filtergraph & pixels must skip bloom)
    raw_spec = rs.probe_video_stream(raw_mp4)
    _, draft_fc = rs.build_step4_filtergraph(
        raw_spec=raw_spec,
        profile=draft_profile,
        saturation=1.30,
        enable_bloom=True,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
    )
    assert "gbrp" not in draft_fc
    assert "lutrgb" not in draft_fc
    assert "gblur" not in draft_fc
    assert "blend=" not in draft_fc

    rs._normalize_video_with_ffmpeg(
        raw_mp4,
        out_draft_nobloom,
        profile=draft_profile,
        saturation=1.30,
        enable_bloom=False,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
    )
    rs._normalize_video_with_ffmpeg(
        raw_mp4,
        out_draft_bloom,
        profile=draft_profile,
        saturation=1.30,
        enable_bloom=True,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
    )
    d_base = _extract_frame_rgb(out_draft_nobloom, 0.5)
    d_bloom = _extract_frame_rgb(out_draft_bloom, 0.5)
    assert int(np.max(np.abs(d_bloom - d_base))) == 0


# ---------------------------------------------------------------------------
# 2. Single-Pass video_overlays.json Compositing Tests
# ---------------------------------------------------------------------------


def test_video_overlays_single_pass_timing_corners_and_untouched_saturation(tmp_path: Path) -> None:
    w, h = 640, 360
    base_im = Image.new("RGB", (w, h), (11, 17, 28))
    raw_mp4 = _make_solid_or_drawn_mp4(tmp_path / "base.mp4", base_im, duration_s=2.4, fps=30)

    # Two sequential clips with distinct moderate-saturation colors so saturation=1.22 is detectable
    clip_a_rgb = (70, 155, 200)
    clip_b_rgb = (90, 185, 115)
    clip_a_mp4 = _make_solid_or_drawn_mp4(
        tmp_path / "clip_a.mp4", Image.new("RGB", (200, 120), clip_a_rgb), duration_s=0.7, fps=30
    )
    clip_b_mp4 = _make_solid_or_drawn_mp4(
        tmp_path / "clip_b.mp4", Image.new("RGB", (200, 120), clip_b_rgb), duration_s=0.7, fps=30
    )

    # Measure untouched 1.00x decoded color vs boosted 1.22x color of clip_a
    clip_a_ref = _extract_frame_rgb(clip_a_mp4, 0.3)[60, 100]
    clip_b_ref = _extract_frame_rgb(clip_b_mp4, 0.3)[60, 100]
    clip_a_boosted_mp4 = tmp_path / "clip_a_boosted.mp4"
    rs._normalize_video_with_ffmpeg(
        clip_a_mp4,
        clip_a_boosted_mp4,
        profile=rs.QUALITY_PROFILES["final"],
        saturation=1.22,
        enable_bloom=False,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
    )
    clip_a_boosted_px = _extract_frame_rgb(clip_a_boosted_mp4, 0.3)[60, 100]

    manifest = VideoOverlayManifest(
        scene_id="scene_01_postprod",
        fps=30,
        resolution=(w, h),
        overlays=[
            VideoOverlaySpec(
                asset_id="slot_a",
                mp4_path=str(clip_a_mp4),
                start_frame=12,  # 0.40s
                end_frame=33,  # 1.10s
                rect_px=(60, 80, 200, 120),
                corner_radius_px=24,
                fade_in_frames=0,
                fade_out_frames=0,
                apply_saturation_grade=False,
            ),
            VideoOverlaySpec(
                asset_id="slot_b",
                mp4_path=str(clip_b_mp4),
                start_frame=39,  # 1.30s
                end_frame=60,  # 2.00s
                rect_px=(360, 140, 200, 120),
                corner_radius_px=24,
                fade_in_frames=4,
                fade_out_frames=4,
                apply_saturation_grade=False,
            ),
        ],
    )

    out_mp4 = tmp_path / "composited_final.mp4"
    spec = rs._normalize_video_with_ffmpeg(
        raw_mp4,
        out_mp4,
        profile=rs.QUALITY_PROFILES["final"],
        saturation=1.22,
        enable_bloom=True,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
        video_overlays=manifest,
        mask_cache_dir=tmp_path / "masks",
    )
    assert spec.fps == 30.0
    assert spec.frame_count == 72
    assert spec.color_space == "bt709"
    assert spec.video_track_timescale == 30000

    # Sample timestamps: before A, inside A, gap between A & B, inside B, after B
    f_before = _extract_frame_rgb(out_mp4, 0.15)
    f_in_a = _extract_frame_rgb(out_mp4, 0.75)
    f_gap = _extract_frame_rgb(out_mp4, 1.20)
    f_in_b = _extract_frame_rgb(out_mp4, 1.65)
    f_after = _extract_frame_rgb(out_mp4, 2.20)

    bg_px = f_before[10, 10]

    # Before slot A: both slot centers match obsidian background
    assert np.all(np.abs(f_before[140, 160] - bg_px) <= 3)
    assert np.all(np.abs(f_before[200, 460] - bg_px) <= 3)

    # Inside slot A (0.75s):
    slot_a_center = f_in_a[140, 160]
    slot_a_corner = f_in_a[82, 62]  # Inside bounding rect but outside r=24 rounded corner
    dist_to_untouched = float(np.linalg.norm(slot_a_center - clip_a_ref))
    dist_to_boosted = float(np.linalg.norm(slot_a_center - clip_a_boosted_px))
    assert np.all(np.abs(slot_a_center - clip_a_ref) <= 3), (
        f"Slot A color drifted from untouched 1.00x: got {slot_a_center.tolist()} vs {clip_a_ref.tolist()}"
    )
    assert dist_to_untouched < dist_to_boosted, (
        f"Slot A should stay closer to 1.00x ({dist_to_untouched:.2f}) than 1.22x ({dist_to_boosted:.2f})"
    )
    # Rounded corner preserves obsidian background
    assert np.all(np.abs(slot_a_corner - bg_px) <= 4), (
        f"Rounded corner should preserve obsidian bg {bg_px.tolist()}, got {slot_a_corner.tolist()}"
    )
    # Slot B is NOT active yet
    assert np.all(np.abs(f_in_a[200, 460] - bg_px) <= 3)

    # Gap (1.20s): both slots hidden
    assert np.all(np.abs(f_gap[140, 160] - bg_px) <= 3)
    assert np.all(np.abs(f_gap[200, 460] - bg_px) <= 3)

    # Inside slot B (1.65s): slot B visible at 1.00x saturation & rounded corner preserved; slot A hidden
    slot_b_center = f_in_b[200, 460]
    slot_b_corner = f_in_b[142, 362]
    assert np.all(np.abs(slot_b_center - clip_b_ref) <= 3), (
        f"Slot B color drifted: got {slot_b_center.tolist()} vs {clip_b_ref.tolist()}"
    )
    assert np.all(np.abs(slot_b_corner - bg_px) <= 4)
    assert np.all(np.abs(f_in_b[140, 160] - bg_px) <= 3)

    # After slot B (2.20s): both slots hidden
    assert np.all(np.abs(f_after[140, 160] - bg_px) <= 3)
    assert np.all(np.abs(f_after[200, 460] - bg_px) <= 3)


def test_filtergraph_exact_stage_order_single_pass(tmp_path: Path) -> None:
    raw_mp4 = _make_solid_or_drawn_mp4(
        tmp_path / "raw.mp4", Image.new("RGB", (320, 180), (11, 17, 28)), duration_s=1.0, fps=30
    )
    ov_mp4 = _make_solid_or_drawn_mp4(
        tmp_path / "ov.mp4", Image.new("RGB", (100, 60), (80, 160, 200)), duration_s=0.5, fps=30
    )
    mask_png = rs._ensure_rounded_rect_mask(100, 60, 12, tmp_path / "masks")
    entry = VideoOverlaySpec(
        asset_id="stinger_01",
        mp4_path=str(ov_mp4),
        start_frame=3,
        end_frame=18,
        rect_px=(40, 40, 100, 60),
        corner_radius_px=12,
        fade_in_frames=4,
        fade_out_frames=4,
    )
    raw_spec = rs.probe_video_stream(raw_mp4)
    extra_in, fc = rs.build_step4_filtergraph(
        raw_spec=raw_spec,
        profile=rs.QUALITY_PROFILES["final"],
        saturation=1.30,
        enable_bloom=True,
        edge_fade_in_s=0.25,
        edge_fade_out_s=0.25,
        resolved_overlays=[(entry, ov_mp4, 40, 40, 100, 60, 12, mask_png)],
        overlay_fps=30,
    )
    assert extra_in == [ov_mp4, mask_png]
    idx_sat = fc.index("eq=saturation=1.30")
    idx_bloom = fc.index("format=gbrp")
    idx_blend = fc.index("blend=all_mode=screen")
    idx_overlay = fc.index("overlay=40:40")
    idx_fade_in = fc.index("fade=t=in:st=0:")
    idx_fade_out = fc.rindex("fade=t=out:st=")
    idx_yuv = fc.rindex("format=yuv420p")
    idx_setparams = fc.rindex(
        "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv[vout]"
    )
    assert (
        idx_sat
        < idx_bloom
        < idx_blend
        < idx_overlay
        < idx_fade_in
        < idx_fade_out
        < idx_yuv
        < idx_setparams
    )
    assert ":color=0x030509" in fc[idx_fade_out:idx_yuv]
    assert fc.count("eq=saturation=") == 1, "Overlay must NOT receive Manim eq=saturation grade"


# ---------------------------------------------------------------------------
# 3. Obsidian #030509 Edge Dip Fade Tests
# ---------------------------------------------------------------------------


def test_edge_dip_fades_obsidian_color_and_zero_disable(tmp_path: Path) -> None:
    bright_im = Image.new("RGB", (320, 180), (120, 175, 210))
    raw_mp4 = _make_solid_or_drawn_mp4(tmp_path / "bright.mp4", bright_im, duration_s=1.5, fps=30)

    out_faded = tmp_path / "faded.mp4"
    spec_faded = rs._normalize_video_with_ffmpeg(
        raw_mp4,
        out_faded,
        profile=rs.QUALITY_PROFILES["final"],
        saturation=1.0,
        enable_bloom=False,
        edge_fade_in_s=0.30,
        edge_fade_out_s=0.30,
    )
    assert spec_faded.frame_count == 45

    f0 = _extract_frame_by_index(out_faded, 0)[90, 160]
    f_mid = _extract_frame_by_index(out_faded, 22)[90, 160]
    f_last = _extract_frame_by_index(out_faded, 44)[90, 160]

    # #030509 (3, 5, 9) quantized in bt709 yuv420p lands near (2, 3, 8) — NOT pure black (0, 0, 0)
    for label, px in (("frame_0", f0), ("frame_last", f_last)):
        r, g, b = int(px[0]), int(px[1]), int(px[2])
        assert (r, g, b) != (0, 0, 0), f"{label} faded to pure black instead of #030509"
        assert r <= 6 and g <= 8 and 5 <= b <= 13 and b > r, (
            f"{label} should match obsidian #030509, got {(r, g, b)}"
        )
    # Mid frame stays bright content
    assert int(f_mid[2]) > 180

    # Disabled when edge_fade == 0.0
    out_nofade = tmp_path / "nofade.mp4"
    rs._normalize_video_with_ffmpeg(
        raw_mp4,
        out_nofade,
        profile=rs.QUALITY_PROFILES["final"],
        saturation=1.0,
        enable_bloom=False,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
    )
    nf0 = _extract_frame_by_index(out_nofade, 0)[90, 160]
    nf_last = _extract_frame_by_index(out_nofade, 44)[90, 160]
    assert int(nf0[2]) > 180
    assert int(nf_last[2]) > 180


# ---------------------------------------------------------------------------
# 4. Manim Subprocess Env Vars, Stale Sidecar Unlink & CLI Overrides
# ---------------------------------------------------------------------------


def test_manim_env_vars_stale_sidecar_cleanup_and_cli_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_id = "scene_01_postprod"
    scene_dir = _write_minimal_scene_workspace(
        tmp_path,
        scene_id=scene_id,
        config=ProjectConfig(
            enable_ambient_canvas=True,
            enable_bloom=False,
            scene_edge_fade_s=0.25,
        ),
        music_mood="derivation",
    )

    # Seed stale sidecars before rendering
    (scene_dir / "video_overlays.json").write_text(
        json.dumps({"schema_version": "1.0", "scene_id": scene_id, "fps": 30, "overlays": []}),
        encoding="utf-8",
    )
    (scene_dir / "sfx_events.json").write_text(
        json.dumps({"schema_version": "1.0", "scene_id": scene_id, "fps": 30, "events": []}),
        encoding="utf-8",
    )
    (scene_dir / "geometry_report.json").write_text("{}", encoding="utf-8")
    (scene_dir / "actual_beat_offsets.json").write_text("{}", encoding="utf-8")

    captured_envs: list[dict[str, str]] = []
    sidecar_states_at_manim_start: list[dict[str, bool]] = []
    captured_norm_calls: list[dict[str, object]] = []

    def _fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        env = kwargs.get("env")
        assert isinstance(env, dict)
        captured_envs.append(
            {
                "CTL_AMBIENT_CANVAS": str(env.get("CTL_AMBIENT_CANVAS")),
                "CTL_SCENE_MOOD": str(env.get("CTL_SCENE_MOOD")),
                "CTL_RENDER_QUALITY": str(env.get("CTL_RENDER_QUALITY")),
            }
        )
        sidecar_states_at_manim_start.append(
            {
                "video_overlays": (scene_dir / "video_overlays.json").exists(),
                "sfx_events": (scene_dir / "sfx_events.json").exists(),
                "geometry_report": (scene_dir / "geometry_report.json").exists(),
                "actual_beat_offsets": (scene_dir / "actual_beat_offsets.json").exists(),
            }
        )
        media_dir = Path(cmd[cmd.index("--media_dir") + 1])
        raw_mp4 = media_dir / "videos" / "scene" / "PostProdTestScene.mp4"
        raw_mp4.parent.mkdir(parents=True, exist_ok=True)
        raw_mp4.write_bytes(b"fake-raw-mp4")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    def _fake_norm(
        raw_mp4: Path,
        out_mp4: Path,
        *,
        profile: dict[str, object],
        saturation: float,
        enable_bloom: bool = False,
        edge_fade_in_s: float = 0.30,
        edge_fade_out_s: float = 0.30,
        video_overlays: VideoOverlayManifest | None = None,
        workspace: Path | None = None,
        mask_cache_dir: Path | None = None,
    ) -> rs.StreamSpec:
        captured_norm_calls.append(
            {
                "tier": profile["tier_name"],
                "saturation": saturation,
                "enable_bloom": enable_bloom,
                "edge_fade_in_s": edge_fade_in_s,
                "edge_fade_out_s": edge_fade_out_s,
                "has_overlays": video_overlays is not None,
            }
        )
        out_mp4.write_bytes(
            raw_mp4.read_bytes()
            + f"-b{int(enable_bloom)}-fi{edge_fade_in_s:.2f}-fo{edge_fade_out_s:.2f}".encode()
        )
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

    monkeypatch.setattr(rs.subprocess, "run", _fake_run)
    monkeypatch.setattr(rs, "_normalize_video_with_ffmpeg", _fake_norm)

    # 1. Default CLI run inherits project.config (ambient=1, bloom=False, edge_fade=0.25)
    rc1 = rs.main(
        [
            "--workspace",
            str(tmp_path),
            "--scenes",
            scene_id,
            "--quality",
            "final",
            "--workers",
            "1",
            "--skip-qa-sheet",
        ]
    )
    assert rc1 == 0
    assert sidecar_states_at_manim_start == [
        {
            "video_overlays": False,
            "sfx_events": False,
            "geometry_report": False,
            "actual_beat_offsets": False,
        }
    ]
    assert captured_envs[0] == {
        "CTL_AMBIENT_CANVAS": "1",
        "CTL_SCENE_MOOD": "derivation",
        "CTL_RENDER_QUALITY": "final",
    }
    assert captured_norm_calls[0]["enable_bloom"] is False
    assert captured_norm_calls[0]["edge_fade_in_s"] == pytest.approx(0.25)
    assert captured_norm_calls[0]["edge_fade_out_s"] == pytest.approx(0.25)

    # 2. Repeat identical CLI call -> cache hit (0 new Manim runs)
    rc2 = rs.main(
        [
            "--workspace",
            str(tmp_path),
            "--scenes",
            scene_id,
            "--quality",
            "final",
            "--workers",
            "1",
            "--skip-qa-sheet",
        ]
    )
    assert rc2 == 0
    assert len(captured_envs) == 1

    # 3. CLI overrides (--enable-bloom, --no-ambient-canvas, --edge-dip-s 0.0) invalidate cache!
    rc3 = rs.main(
        [
            "--workspace",
            str(tmp_path),
            "--scenes",
            scene_id,
            "--quality",
            "final",
            "--workers",
            "1",
            "--enable-bloom",
            "--no-ambient-canvas",
            "--edge-dip-s",
            "0.0",
            "--skip-qa-sheet",
        ]
    )
    assert rc3 == 0
    assert len(captured_envs) == 2
    assert captured_envs[1] == {
        "CTL_AMBIENT_CANVAS": "0",
        "CTL_SCENE_MOOD": "derivation",
        "CTL_RENDER_QUALITY": "final",
    }
    assert captured_norm_calls[1]["enable_bloom"] is True
    assert captured_norm_calls[1]["edge_fade_in_s"] == pytest.approx(0.0)
    assert captured_norm_calls[1]["edge_fade_out_s"] == pytest.approx(0.0)

    # 4. Draft mode with --enable-bloom must keep effective bloom False & CTL_RENDER_QUALITY=draft
    rc4 = rs.main(
        [
            "--workspace",
            str(tmp_path),
            "--scenes",
            scene_id,
            "--quality",
            "draft",
            "--workers",
            "1",
            "--enable-bloom",
            "--skip-qa-sheet",
        ]
    )
    assert rc4 == 0
    assert len(captured_envs) == 3
    assert captured_envs[2]["CTL_RENDER_QUALITY"] == "draft"
    assert captured_norm_calls[2]["enable_bloom"] is False

    # Re-running draft WITHOUT --enable-bloom hits the SAME draft cache (bloom is final-only!)
    rc5 = rs.main(
        [
            "--workspace",
            str(tmp_path),
            "--scenes",
            scene_id,
            "--quality",
            "draft",
            "--workers",
            "1",
            "--no-bloom",
            "--skip-qa-sheet",
        ]
    )
    assert rc5 == 0
    assert len(captured_envs) == 3


# ---------------------------------------------------------------------------
# 5. Asset Freshness Hash Sync + html_motion .mp4 Check + video_overlays Hash
# ---------------------------------------------------------------------------


def _write_test_visual_bible(book_dir: Path, plate_rgb: tuple[int, int, int]) -> BookVisualBible:
    vb_dir = book_dir / "visual_bible"
    vb_dir.mkdir(parents=True, exist_ok=True)
    plate_ids = (
        "ref_world_isometric",
        "ref_metaphor_object",
        "ref_human_silhouette",
        "ref_backdrop_texture",
    )
    plates: dict[str, ReferencePlateRecord] = {}
    for pid in plate_ids:
        p = vb_dir / f"{pid}.png"
        Image.new("RGB", (64, 64), plate_rgb).save(p, format="PNG")
        plates[pid] = ReferencePlateRecord(
            plate_id=pid,  # type: ignore[arg-type]
            path=f"visual_bible/{pid}.png",
            sha256=file_sha256(p),
            role=f"role_{pid}",
            transparent_rgba=False,
            width_px=64,
            height_px=64,
        )
    vb_sha = compute_visual_bible_sha256(
        aesthetic_preset="obsidian_isometric_minimal",
        palette_hex={
            "void": "#06090F",
            "surface": "#0D1117",
            "elevated": "#161B22",
            "border": "#30363D",
            "cyan": "#58C4DD",
            "emerald": "#83C167",
            "amber": "#FFFF00",
            "coral": "#FC6255",
            "teal": "#5CD0B3",
            "purple": "#9A72AC",
        },
        style_lock={},
        reference_plates=plates,
    )
    bible = BookVisualBible(
        book_id="test_book",
        reference_plates=plates,  # type: ignore[arg-type]
        created_at=datetime.now(UTC),
        visual_bible_sha256=vb_sha,
    )
    save_visual_bible(bible, book_dir / "visual_bible.json")
    return bible


def test_asset_freshness_shared_hash_and_html_motion_mp4_check(tmp_path: Path) -> None:
    book_dir = tmp_path / "book"
    workspace = book_dir / "ch01_v4"
    workspace.mkdir(parents=True)
    _write_test_visual_bible(book_dir, (12, 18, 28))

    scene_id = "scene_01_fresh"
    plate_asset: dict[str, object] = {
        "asset_id": "hero_iso_plate",
        "producer": "editorial_plate",
        "width_px": 1200,
        "dpr": 2,
        "expected_anchors": ["subject_bounds"],
        "spec": {
            "prompt": "Minimalist isometric obsidian calibration block",
            "aspect_ratio": "4:3",
            "image_size": "2K",
        },
    }
    motion_asset: dict[str, object] = {
        "asset_id": "act_intro_stinger",
        "producer": "html_motion",
        "template": "act_stinger",
        "width_px": 1280,
        "dpr": 1,
        "expected_anchors": [],
        "spec": {
            "act_label": "ACT I",
            "title": "Calibration",
            "duration_s": 1.0,
        },
    }
    _write_minimal_scene_workspace(
        workspace,
        scene_id=scene_id,
        config=ProjectConfig(saturation_boost=1.30, visual_tier="deterministic_pro"),
        assets=[plate_asset, motion_asset],
    )

    assets_dir = workspace / "04_scenes" / scene_id / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    # Compile editorial_plate via real render_assets.compile_asset (offline deterministic fallback)
    plate_rec, _anc, _cached = ra.compile_asset(
        plate_asset,
        assets_dir=assets_dir,
        workspace_dir=workspace,
        no_genmedia=True,
    )

    # Build a synthetic compiled html_motion asset using the EXACT shared expected_asset_spec_hash
    motion_hash = ra.expected_asset_spec_hash(motion_asset, workspace=workspace)
    motion_mp4 = assets_dir / "act_intro_stinger.mp4"
    motion_mp4.write_bytes(b"fake-compiled-html-motion-mp4")
    Image.new("RGB", (64, 36), (11, 17, 28)).save(assets_dir / "act_intro_stinger.png")
    (assets_dir / "act_intro_stinger.anchors.json").write_text(
        json.dumps({"asset_id": "act_intro_stinger", "spec_hash": motion_hash}),
        encoding="utf-8",
    )

    (assets_dir / "asset_index.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "scene_id": scene_id,
                "assets": {
                    "hero_iso_plate": plate_rec.model_dump(mode="json"),
                    "act_intro_stinger": {
                        "asset_id": "act_intro_stinger",
                        "producer": "html_motion",
                        "spec_hash": motion_hash,
                        "mp4_path": f"04_scenes/{scene_id}/assets/act_intro_stinger.mp4",
                    },
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    scene_entry = {"scene_id": scene_id, "assets": [plate_asset, motion_asset]}

    # 1. Fresh state: ZERO false rebuilds for BOTH editorial_plate & html_motion!
    assert rs._scene_needs_asset_build(workspace, scene_entry, symbol_palette={}) is False

    # 2. Deleting html_motion .mp4 (while .png and .anchors.json remain) MUST mark stale!
    motion_mp4.unlink()
    assert rs._scene_needs_asset_build(workspace, scene_entry, symbol_palette={}) is True

    # Empty 0-byte .mp4 must also mark stale
    motion_mp4.write_bytes(b"")
    assert rs._scene_needs_asset_build(workspace, scene_entry, symbol_palette={}) is True

    # Restore valid .mp4 -> fresh again
    motion_mp4.write_bytes(b"fake-compiled-html-motion-mp4")
    assert rs._scene_needs_asset_build(workspace, scene_entry, symbol_palette={}) is False

    # 3. Changing project.config.saturation_boost invalidates editorial_plate via shared hash!
    proj = rs.load_project_manifest(workspace / "project.json")
    proj.config.saturation_boost = 1.15
    save_project_manifest(proj, workspace / "project.json")
    assert rs._scene_needs_asset_build(workspace, scene_entry, symbol_palette={}) is True

    # Restore saturation_boost -> fresh again
    proj.config.saturation_boost = 1.30
    save_project_manifest(proj, workspace / "project.json")
    assert rs._scene_needs_asset_build(workspace, scene_entry, symbol_palette={}) is False

    # 4. Updating visual_bible.json invalidates editorial_plate via shared hash!
    _write_test_visual_bible(book_dir, (24, 36, 48))
    assert rs._scene_needs_asset_build(workspace, scene_entry, symbol_palette={}) is True


def test_video_overlays_sidecar_hash_caches_and_invalidates_final(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_id = "scene_01_ovcache"
    scene_dir = _write_minimal_scene_workspace(tmp_path, scene_id=scene_id)
    ov_mp4 = scene_dir / "assets" / "stinger.mp4"
    ov_mp4.parent.mkdir(parents=True, exist_ok=True)
    ov_mp4.write_bytes(b"stinger-mp4")

    manim_runs = 0
    seen_overlays: list[VideoOverlayManifest | None] = []

    def _fake_manim(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal manim_runs
        manim_runs += 1
        media_dir = Path(cmd[cmd.index("--media_dir") + 1])
        raw_mp4 = media_dir / "videos" / "scene" / "PostProdTestScene.mp4"
        raw_mp4.parent.mkdir(parents=True, exist_ok=True)
        raw_mp4.write_bytes(f"raw-{manim_runs}".encode())
        # Simulate LectureScene.tear_down() writing video_overlays.json
        (scene_dir / "video_overlays.json").write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "scene_id": scene_id,
                    "fps": 30,
                    "resolution": [1920, 1080],
                    "overlays": [
                        {
                            "asset_id": "stinger",
                            "mp4_path": f"04_scenes/{scene_id}/assets/stinger.mp4",
                            "start_frame": 5,
                            "end_frame": 35,
                            "rect_px": [100, 100, 640, 360],
                            "corner_radius_px": 18,
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    def _fake_norm(
        raw_mp4: Path,
        out_mp4: Path,
        *,
        profile: dict[str, object],
        saturation: float,
        enable_bloom: bool = False,
        edge_fade_in_s: float = 0.30,
        edge_fade_out_s: float = 0.30,
        video_overlays: VideoOverlayManifest | None = None,
        workspace: Path | None = None,
        mask_cache_dir: Path | None = None,
    ) -> rs.StreamSpec:
        seen_overlays.append(video_overlays)
        out_mp4.write_bytes(raw_mp4.read_bytes() + b"-norm")
        return rs.StreamSpec(
            codec="h264",
            profile="High",
            level=41,
            width=1920,
            height=1080,
            fps=30.0,
            pix_fmt="yuv420p",
            video_track_timescale=30000,
            color_space="bt709",
            has_audio=False,
            duration_s=1.5,
            frame_count=45,
        )

    monkeypatch.setattr(rs.subprocess, "run", _fake_manim)
    monkeypatch.setattr(rs, "_normalize_video_with_ffmpeg", _fake_norm)

    # 1. First final render: Manim writes video_overlays.json, validated & passed to Step 4
    r1 = rs.render_single_scene(str(tmp_path), scene_id, quality="final", skip_qa_sheet=True)
    assert r1["ok"] is True
    assert r1["cached"] is False
    assert manim_runs == 1
    assert seen_overlays[0] is not None
    assert seen_overlays[0].overlays[0].asset_id == "stinger"

    # 2. Second identical final render: MUST hit cache even though video_overlays.json was created during Run 1!
    r2 = rs.render_single_scene(str(tmp_path), scene_id, quality="final", skip_qa_sheet=True)
    assert r2["ok"] is True
    assert r2["cached"] is True
    assert manim_runs == 1

    # 3. Mutating video_overlays.json on disk invalidates the final cache!
    ov_data = json.loads((scene_dir / "video_overlays.json").read_text(encoding="utf-8"))
    ov_data["overlays"][0]["end_frame"] = 40
    (scene_dir / "video_overlays.json").write_text(json.dumps(ov_data), encoding="utf-8")

    r3 = rs.render_single_scene(str(tmp_path), scene_id, quality="final", skip_qa_sheet=True)
    assert r3["ok"] is True
    assert r3["cached"] is False
    assert manim_runs == 2
