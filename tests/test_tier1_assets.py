"""Tests for V4 Tier 1 bundled studio assets, generator determinism, notices, and hygiene."""

from __future__ import annotations

import json
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_tier1_assets as bta

EXPECTED_BACKGROUNDS = tuple(
    f"{theme_id}_{mood}.png"
    for theme_id in ("warm_chalkboard", "engineering_vellum", "editorial_broadsheet")
    for mood in ("curiosity", "build", "derivation", "resolution")
)

EXPECTED_SFX = (
    "whoosh_in.wav",
    "whoosh_out.wav",
    "tick_soft.wav",
    "pop_reveal.wav",
    "bloom_formula.wav",
    "chime_ponder.wav",
    "thud_alert.wav",
    "lock_click.wav",
)

RECONCILED_FIVE_ICONS = (
    "monitor",
    "anchor",
    "git-commit-horizontal",
    "message-square-warning",
    "git-compare",
)


def test_themed_backgrounds_geometry_and_dither() -> None:
    bg_dir = REPO_ROOT / "assets" / "backgrounds"
    assert bg_dir.is_dir()

    actual_pngs = sorted(p.name for p in bg_dir.glob("*.png"))
    assert actual_pngs == sorted(EXPECTED_BACKGROUNDS)

    for filename in EXPECTED_BACKGROUNDS:
        path = bg_dir / filename
        assert path.is_file() and path.stat().st_size > 0, f"Missing/empty {filename}"

        with Image.open(path) as im:
            assert im.mode == "RGB", f"{filename}: expected RGB, got {im.mode}"
            assert im.size == (1920, 1080), f"{filename}: expected 1920x1080, got {im.size}"
            arr = np.asarray(im, dtype=np.float32)

        center_patch = arr[420:560, 860:1060]
        corner_patch = arr[0:100, 0:100]
        bottom_caption_strip = arr[960:1060, 300:1620]

        mean_center = float(center_patch.mean())
        mean_corner = float(corner_patch.mean())
        mean_caption = float(bottom_caption_strip.mean())

        if filename.startswith("warm_chalkboard_"):
            # Matte heritage green-slate floor (#121A17..#202D28): center gently lifted over edges
            assert mean_center > mean_corner, (
                f"{filename}: center ({mean_center:.2f}) must be brighter than corner ({mean_corner:.2f})"
            )
            assert mean_caption < mean_center, (
                f"{filename}: caption strip ({mean_caption:.2f}) must be quieter than center ({mean_center:.2f})"
            )
            assert 12.0 <= mean_corner <= 32.0, (
                f"{filename}: warm_chalkboard corner outside matte slate band ({mean_corner:.2f})"
            )
            assert mean_center <= 52.0, (
                f"{filename}: center too bright for warm_chalkboard ({mean_center:.2f})"
            )
        else:
            # Light-paper themes (engineering_vellum #F3EFE6 / editorial_broadsheet #F6F3EC)
            assert mean_center >= 220.0, (
                f"{filename}: light-paper center too dark ({mean_center:.2f})"
            )
            assert mean_corner >= 210.0, (
                f"{filename}: light-paper corner too dark ({mean_corner:.2f})"
            )
            assert mean_caption >= 215.0, (
                f"{filename}: light-paper caption band too dark ({mean_caption:.2f})"
            )

        # Non-zero static spatial dither variance prevents 8-bit gradient banding
        dither_std = float(np.std(np.diff(center_patch, axis=1)))
        assert dither_std > 0.25, (
            f"{filename}: insufficient spatial dither variance ({dither_std:.4f})"
        )


def test_lucide_icons_manifest_and_isc_license() -> None:
    icons_dir = REPO_ROOT / "assets" / "icons"
    json_path = icons_dir / "lucide_paths.json"
    lic_path = icons_dir / "LICENSE-Lucide-ISC.txt"

    assert json_path.is_file() and json_path.stat().st_size > 0
    assert lic_path.is_file() and lic_path.stat().st_size > 0
    assert "ISC License" in lic_path.read_text(encoding="utf-8")

    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0"
    assert data["source"] == "lucide-static"
    assert data["license"] == "ISC"
    assert data["viewBox"] == [0, 0, 24, 24]
    assert data["default_stroke_width"] == 2.0

    icons = data["icons"]
    assert isinstance(icons, dict)
    assert len(icons) == 96, f"Expected exact 96 curated Lucide icons, got {len(icons)}"

    for name in RECONCILED_FIVE_ICONS:
        assert name in icons, f"Missing reconciled icon {name!r}"

    for name, entry in icons.items():
        assert isinstance(entry.get("category"), str) and entry["category"]
        prims = entry.get("primitives")
        assert isinstance(prims, list) and len(prims) >= 1, f"{name}: empty primitives"
        for prim in prims:
            assert prim["type"] in bta.VALID_ICON_PRIMITIVE_TYPES

    assert bta.verify_icons(REPO_ROOT / "assets") == []


def test_third_party_notices_and_pure_mit_license() -> None:
    license_text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert license_text.startswith("MIT License\n")
    assert "ISC License" not in license_text
    assert "SIL Open Font License" not in license_text

    notices_text = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "SIL Open Font License 1.1" in notices_text
    assert "ISC License" in notices_text
    assert "assets/icons/LICENSE-Lucide-ISC.txt" in notices_text
    assert "assets/backgrounds/" in notices_text
    assert "assets/sfx/" in notices_text


def test_d_minor_sfx_pack_specs_headroom_and_pitch() -> None:
    sfx_dir = REPO_ROOT / "assets" / "sfx"
    assert sfx_dir.is_dir()

    total_bytes = 0
    max_peak_linear = 10.0 ** (-3.0 / 20.0)  # <= -3 dBFS

    for filename in EXPECTED_SFX:
        path = sfx_dir / filename
        assert path.is_file(), f"Missing SFX WAV: {filename}"
        total_bytes += path.stat().st_size

        with wave.open(str(path), "rb") as wf:
            assert wf.getnchannels() == 1, f"{filename}: must be mono"
            assert wf.getsampwidth() == 2, f"{filename}: must be 16-bit PCM"
            assert wf.getframerate() == 48_000, f"{filename}: must be 48000 Hz"
            nframes = wf.getnframes()
            assert nframes > 0
            raw = wf.readframes(nframes)

        samples = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32767.0
        peak = float(np.max(np.abs(samples)))
        assert peak > 0.05, f"{filename}: too quiet (peak={peak:.4f})"
        assert peak <= max_peak_linear + 1e-4, (
            f"{filename}: peak {peak:.4f} exceeds -3 dBFS ({max_peak_linear:.4f})"
        )
        assert samples[0] == 0.0 and samples[-1] == 0.0, (
            f"{filename}: non-zero edge sample risks click"
        )

    assert total_bytes < 350_000, f"SFX pack total {total_bytes} bytes >= 350 KB cap"

    # Verify chime_ponder.wav is tuned to D5 (587.33 Hz) + A5 (880.00 Hz)
    with wave.open(str(sfx_dir / "chime_ponder.wav"), "rb") as wf:
        chime_samples = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype(
            np.float64
        )
        sr = wf.getframerate()

    windowed = chime_samples * np.hanning(len(chime_samples))
    spectrum = np.abs(np.fft.rfft(windowed))
    freqs = np.fft.rfftfreq(len(windowed), d=1.0 / sr)
    dominant_hz = float(freqs[int(np.argmax(spectrum))])
    assert abs(dominant_hz - 587.33) <= 5.0, (
        f"chime_ponder.wav dominant peak {dominant_hz:.2f} Hz not within +-5 Hz of D5 (587.33 Hz)"
    )

    # Confirm A5 (880 Hz) fifth partial is also present clearly above noise floor
    a5_mask = (freqs >= 870.0) & (freqs <= 890.0)
    a5_mag = float(np.max(spectrum[a5_mask]))
    d5_mag = float(np.max(spectrum))
    assert a5_mag > 0.15 * d5_mag, (
        f"chime_ponder.wav missing clear A5 (880 Hz) fifth partial (ratio={a5_mag / d5_mag:.3f})"
    )


def test_build_tier1_assets_cli_check_passes_on_repo() -> None:
    rc = bta.main(["--check", "--assets-root", str(REPO_ROOT / "assets")])
    assert rc == 0


def test_build_tier1_assets_roundtrip_and_corruption_detection(tmp_path: Path) -> None:
    assets_tmp = tmp_path / "assets"
    rc = bta.main(["--backgrounds", "--sfx", "--fast", "--assets-root", str(assets_tmp)])
    assert rc == 0
    assert bta.verify_backgrounds(assets_tmp) == []
    assert bta.verify_sfx(assets_tmp) == []

    # Corrupt one background dimension and ensure --check catches it
    Image.new("RGB", (640, 360), (0, 0, 0)).save(
        assets_tmp / "backgrounds" / "warm_chalkboard_build.png"
    )
    bg_errs = bta.verify_backgrounds(assets_tmp)
    assert any("warm_chalkboard_build.png" in err for err in bg_errs)

    # Corrupt one SFX file by removing it and ensure --check catches it
    (assets_tmp / "sfx" / "lock_click.wav").unlink()
    sfx_errs = bta.verify_sfx(assets_tmp)
    assert any("lock_click.wav" in err for err in sfx_errs)


@pytest.mark.parametrize("sfx_file", EXPECTED_SFX)
def test_gitignore_allows_bundled_sfx_wavs(sfx_file: str) -> None:
    proc = subprocess.run(
        ["git", "check-ignore", "-q", f"assets/sfx/{sfx_file}"],
        cwd=REPO_ROOT,
        check=False,
    )
    assert proc.returncode == 1, f".gitignore erroneously ignores bundled assets/sfx/{sfx_file}"


@pytest.mark.parametrize(
    "ignored_path",
    [
        "foo.wav",
        "03_audio/scene_01/chunk.wav",
        "lectures/x/visual_bible.json",
        "lectures/x/visual_bible/ref_world_campus.png",
        "visual_bible.json",
        "visual_bible_refs/plate.png",
        "04_scenes/s01/sfx_events.json",
        "04_scenes/s01/video_overlays.json",
        "03_audio/s01/chunk.qa.json",
    ],
)
def test_gitignore_blocks_v4_generated_files_and_other_wavs(ignored_path: str) -> None:
    proc = subprocess.run(
        ["git", "check-ignore", "-q", ignored_path],
        cwd=REPO_ROOT,
        check=False,
    )
    assert proc.returncode == 0, f".gitignore failed to ignore {ignored_path!r}"


def test_ci_workflow_has_exact_8_wav_allowlist_and_v4_forbidden_filenames() -> None:
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "allowed_bundled_wavs" in ci_text
    assert "forbidden_filenames" in ci_text
    for cue in bta.SFX_CUE_NAMES:
        assert f'"{cue}"' in ci_text
    for fname in ("visual_bible.json", "video_overlays.json", "sfx_events.json"):
        assert f'"{fname}"' in ci_text
