"""Golden offline Playwright + FFmpeg tests for the V4 ``html_motion`` producer ($0 API)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import render_assets as ra
from schemas import AssetAnchorsManifest


def _ffprobe_json(mp4_path: Path) -> dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    assert ffprobe, "ffprobe must be installed on PATH"
    res = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(mp4_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(res.stdout)


def _assert_canonical_motion_mp4(
    mp4_path: Path,
    *,
    expected_width: int,
    expected_height: int,
    expected_frames: int,
    expected_fps: int = 30,
) -> None:
    info = _ffprobe_json(mp4_path)
    streams = info.get("streams") or []
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]

    assert len(video_streams) == 1, f"Expected 1 video stream, got {len(video_streams)}"
    assert len(audio_streams) == 0, f"Expected 0 audio streams (-an), got {len(audio_streams)}"

    vs = video_streams[0]
    assert vs["codec_name"] == "h264"
    assert vs["profile"] == "High"
    assert int(vs["level"]) == 41
    assert vs["pix_fmt"] == "yuv420p"
    assert int(vs["width"]) == expected_width
    assert int(vs["height"]) == expected_height
    assert vs["r_frame_rate"] == f"{expected_fps}/1"
    assert int(vs["nb_frames"]) == expected_frames
    assert vs.get("color_space") == "bt709"
    assert vs.get("color_primaries") == "bt709"
    assert vs.get("color_transfer") == "bt709"
    assert vs.get("time_base") == "1/30000"

    duration_s = float(vs.get("duration") or info["format"]["duration"])
    expected_dur = expected_frames / float(expected_fps)
    assert abs(duration_s - expected_dur) < 0.05


def test_html_motion_act_stinger_golden_and_cache_hit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assets_dir = tmp_path / "04_scenes" / "scene_01_stinger" / "assets"
    renderer = ra.PlaywrightCardRenderer()

    spec = {
        "asset_id": "act1_tension_stinger",
        "producer": "html_motion",
        "template": "act_stinger",
        "width_px": 1920,
        "dpr": 2,
        "expected_anchors": ["stinger_card", "act_kicker", "stinger_title", "icon_badge"],
        "spec": {
            "act_label": "ACT 1 · THE REAL-WORLD TENSION",
            "title": "Why 85% Agreement Can Still Mislead",
            "subtitle": "Collaborative evals begin when teams measure alignment honestly.",
            "icon": "sparkles",
            "accent_hex": "#58C4DD",
            "duration_s": 1.0,
            "keyframe_t_s": 0.55,
        },
    }

    try:
        rec, manifest, cached = ra.compile_asset(
            spec,
            assets_dir=assets_dir,
            workspace_dir=tmp_path,
            card_renderer=renderer,
        )
        assert cached is False
        assert rec.producer == "html_motion"
        assert rec.mp4_path == "04_scenes/scene_01_stinger/assets/act1_tension_stinger.mp4"
        assert rec.mp4_sha256 is not None and rec.mp4_sha256.startswith("sha256:")
        assert rec.png_path == "04_scenes/scene_01_stinger/assets/act1_tension_stinger_keyframe.png"

        mp4_path = tmp_path / rec.mp4_path
        kf_path = tmp_path / rec.png_path
        compat_png_path = assets_dir / "act1_tension_stinger.png"
        anchors_path = tmp_path / rec.anchors_path

        assert mp4_path.is_file()
        assert kf_path.is_file()
        assert compat_png_path.is_file()
        assert anchors_path.is_file()

        _assert_canonical_motion_mp4(
            mp4_path,
            expected_width=1920,
            expected_height=1080,
            expected_frames=30,
        )

        validated = AssetAnchorsManifest.model_validate_json(
            anchors_path.read_text(encoding="utf-8")
        )
        assert validated.spec_hash == manifest.spec_hash
        assert validated.mp4_path == rec.mp4_path
        assert validated.duration_s == pytest.approx(1.0)
        assert validated.frame_count == 30
        assert validated.canvas_px.width == 1920
        assert validated.canvas_px.height == 1080
        for anchor_key in ("stinger_card", "act_kicker", "stinger_title", "icon_badge"):
            box = validated.anchors[anchor_key]
            assert 0.0 <= box.x <= 1.0 and 0.0 <= box.y <= 1.0
            assert box.w > 0.0 and box.h > 0.0

        with Image.open(kf_path) as im:
            assert im.mode == "RGBA"
            assert im.size == (1920, 1080)
            arr = np.asarray(im)[..., :3].astype(np.float32)
            assert float(arr.std()) > 5.0, "Keyframe PNG appears blank/uniform"

        # Deterministic cache hit: zero re-render, mtime preserved
        mp4_mtime = mp4_path.resolve().stat().st_mtime_ns
        kf_mtime = kf_path.resolve().stat().st_mtime_ns
        t0 = time.monotonic()
        rec2, man2, cached2 = ra.compile_asset(
            spec,
            assets_dir=assets_dir,
            workspace_dir=tmp_path,
            card_renderer=renderer,
        )
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        assert cached2 is True
        assert elapsed_ms < 250.0
        assert rec2.spec_hash == rec.spec_hash
        assert rec2.mp4_sha256 == rec.mp4_sha256
        assert man2.frame_count == 30
        assert mp4_path.resolve().stat().st_mtime_ns == mp4_mtime
        assert kf_path.resolve().stat().st_mtime_ns == kf_mtime
    finally:
        renderer.close()


def test_html_motion_animated_code_diff_golden_code_and_rubric(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assets_dir = tmp_path / "04_scenes" / "scene_08_diff" / "assets"
    renderer = ra.PlaywrightCardRenderer()

    code_diff_spec = {
        "asset_id": "rubric_code_diff",
        "producer": "html_motion",
        "template": "animated_code_diff",
        "width_px": 1200,
        "dpr": 2,
        "expected_anchors": ["diff_root", "header_badge", "removed_block", "added_block"],
        "spec": {
            "title": "Prompt Judge Calibration",
            "subtitle": "Enforcing strict single-family exclusion",
            "mode": "code",
            "language": "python",
            "before_badge": "v1 LOOSE",
            "after_badge": "v2 STRICT",
            "before_text": "def passes(listing):\n    return listing.beds >= 3",
            "after_text": (
                "def passes(listing):\n"
                "    return listing.beds >= 3 and listing.kind == 'single_family'"
            ),
            "accent_hex": "#83C167",
            "duration_s": 1.0,
            "width_px": 1200,
            "height_px": 720,
        },
    }

    rubric_hunk_spec = {
        "asset_id": "rubric_word_diff",
        "producer": "html_motion",
        "template": "animated_code_diff",
        "width_px": 1200,
        "dpr": 2,
        "expected_anchors": [
            "diff_root",
            "header_badge",
            "removed_block",
            "added_block",
            "hunk_duplex",
        ],
        "spec": {
            "title": "Rubric Criterion Evolution",
            "mode": "rubric",
            "before_badge": "v1 AMBIGUOUS",
            "after_badge": "v2 ALIGNED",
            "hunks": [
                {
                    "anchor_id": "hunk_duplex",
                    "section_title": "Property Filter",
                    "before": "Return relevant listings near the target price.",
                    "after": "Exclude duplexes when client requests single-family homes.",
                    "auto_word_diff": True,
                }
            ],
            "duration_s": 1.0,
            "width_px": 1200,
            "height_px": 720,
        },
    }

    try:
        for sp in (code_diff_spec, rubric_hunk_spec):
            rec, manifest, cached = ra.compile_asset(
                sp,
                assets_dir=assets_dir,
                workspace_dir=tmp_path,
                card_renderer=renderer,
            )
            assert cached is False
            assert rec.mp4_path is not None
            mp4_path = tmp_path / rec.mp4_path
            kf_path = tmp_path / rec.png_path

            _assert_canonical_motion_mp4(
                mp4_path,
                expected_width=1200,
                expected_height=720,
                expected_frames=30,
            )

            with Image.open(kf_path) as im:
                assert im.mode == "RGBA"
                assert im.size == (1200, 720)
                arr = np.asarray(im)[..., :3].astype(np.float32)
                assert float(arr.std()) > 5.0

            assert manifest.duration_s == pytest.approx(1.0)
            assert manifest.frame_count == 30
            for key in sp["expected_anchors"]:
                assert key in manifest.anchors
    finally:
        renderer.close()


def test_html_motion_duration_guardrail_rejects_out_of_bounds(tmp_path: Path) -> None:
    assert ra.MOTION_MAX_DURATION_S == 45.0
    assets_dir = tmp_path / "04_scenes" / "scene_01_guard" / "assets"
    for bad_dur in (60.0, 0.2):
        bad_spec = {
            "asset_id": f"bad_dur_{str(bad_dur).replace('.', '_')}",
            "producer": "html_motion",
            "template": "act_stinger",
            "spec": {"title": "Too Long", "duration_s": bad_dur},
        }
        with pytest.raises(ra.AssetRenderError, match="duration_s"):
            ra.compile_asset(
                bad_spec,
                assets_dir=assets_dir,
                workspace_dir=tmp_path,
            )

    # Lifted V5 ceiling: 12.0s and 45.0s html_motion clips succeed cleanly
    renderer = ra.PlaywrightCardRenderer()
    try:
        for ok_dur, fps in ((12.0, 2), (45.0, 1)):
            ok_spec = {
                "asset_id": f"ok_dur_{int(ok_dur)}s",
                "producer": "html_motion",
                "template": "act_stinger",
                "width_px": 640,
                "dpr": 1,
                "expected_anchors": ["stinger_card", "stinger_title"],
                "spec": {
                    "title": f"Valid {int(ok_dur)}s Slot",
                    "duration_s": ok_dur,
                    "fps": fps,
                    "width_px": 640,
                    "height_px": 360,
                },
            }
            rec, manifest, cached = ra.compile_asset(
                ok_spec,
                assets_dir=assets_dir,
                workspace_dir=tmp_path,
                card_renderer=renderer,
            )
            assert cached is False
            assert rec.mp4_path is not None
            assert (tmp_path / rec.mp4_path).is_file()
            assert manifest.duration_s == pytest.approx(ok_dur)
            assert manifest.frame_count == int(ok_dur * fps)
    finally:
        renderer.close()


def test_render_workspace_assets_motion_only_scene_activates_playwright(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scene containing ONLY html_motion (zero html_card) must still launch Playwright cleanly."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    scene_id = "scene_08_motion_only"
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
                                "asset_id": "s08_stinger",
                                "producer": "html_motion",
                                "template": "act_stinger",
                                "width_px": 960,
                                "dpr": 2,
                                "expected_anchors": ["stinger_card", "stinger_title"],
                                "spec": {
                                    "act_label": "ACT 6 · TRAPS",
                                    "title": "Three Silent Eval Traps",
                                    "icon": "alert-triangle",
                                    "duration_s": 0.6,
                                    "width_px": 960,
                                    "height_px": 540,
                                },
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    summary = ra.render_workspace_assets(
        tmp_path,
        scenes_arg=scene_id,
        update_project=False,
    )
    assert summary["scenes"][scene_id]["count"] == 1
    asset_stat = summary["scenes"][scene_id]["assets"][0]
    assert asset_stat["cached"] is False
    assert asset_stat["mp4_path"].endswith("s08_stinger.mp4")

    assets_dir = tmp_path / "04_scenes" / scene_id / "assets"
    idx = json.loads((assets_dir / "asset_index.json").read_text(encoding="utf-8"))
    rec_json = idx["assets"]["s08_stinger"]
    assert rec_json["mp4_path"] == asset_stat["mp4_path"]
    assert rec_json["mp4_sha256"].startswith("sha256:")
    _assert_canonical_motion_mp4(
        assets_dir / "s08_stinger.mp4",
        expected_width=960,
        expected_height=540,
        expected_frames=18,
    )

    # Second run hits cache cleanly
    summary2 = ra.render_workspace_assets(
        tmp_path,
        scenes_arg=scene_id,
        update_project=False,
    )
    assert summary2["scenes"][scene_id]["assets"][0]["cached"] is True
