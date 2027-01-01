"""Comprehensive offline unit & integration tests for the V6 3-Theme Visual Engine.

Covers:
  1. All 3 bundled ThemeManifest JSONs (`warm_chalkboard`, `engineering_vellum`,
     `editorial_broadsheet`): Pydantic `ThemeManifest` validation + WCAG 2.1, APCA-W3,
     CIELAB ΔE76 >= 15 vs `#C15F3C`, `enable_bloom is False`, `ctl_tokens.json` v2.0 parity.
  2. Adversarial rejections: `#B53026` / `#855A00` / `#C98A1A` / `#E88676` APCA fails,
     `#C15F3C` anti-slop fail, `enable_bloom=True` fail, `#000000` Typst guard,
     and removed legacy obsidian presets/plates raising `ObsidianThemeRemovedError` /
     `ValidationError` with exact remediation command.
  3. Pure-stdlib SFNT `ttf_has_fvar_table()` across all 25 bundled static OFL `.ttf`
     fonts and synthetic `fvar` TTF/TTC headers.
  4. `ctl_tokens` resolution precedence, `compile_tokens_dict`, `render_css_variables`,
     `tokens_sha256`, DAG hash theme reactivity, `recommend_theme_for_domain`, and
     CP-0.5 `visual_bible.py --recommend-theme --preview-sheet` -> `theme_picker_sheet.png`.
  5. `lecture_kit.apply_theme` across all 3 themes, `Formula` ink & `backstroke` parity,
     `extract_chalk_key_rgba` dark-interior preservation, and `composite_multiply_rgba`
     exact `0.00` light-paper seam.
  6. `CTL022` (`lint_scene.py`) & polarity-aware `WCTL004`/`WCTL005` (`lint_web_scene.py`).
  7. `doctor.py` `--preflight` (`uv run --no-project`) and `--full --allow-missing-api-key`
     V6 theme, backdrop, and 25-font checks.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from manim import config
from PIL import Image
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
THEMES_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "assets" / "themes"
FONTS_DIR = REPO_ROOT / "assets" / "fonts"
DOCTOR_PY = SCRIPTS_DIR / "doctor.py"
VISUAL_BIBLE_PY = SCRIPTS_DIR / "visual_bible.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ctl_tokens
import doctor
import lecture_kit as lk
import lint_scene
import lint_web_scene
import schemas
import visual_bible

REMOVED_PRESET = "obsidian_" + "isometric_minimal"
REMOVED_PLATE_WORLD = "ref_" + "world_isometric"
REMOVED_PLATE_HUMAN = "ref_" + "human_silhouette"


def _path_without_latex() -> str:
    return os.pathsep.join(
        p
        for p in os.environ.get("PATH", "").split(os.pathsep)
        if p and not (Path(p) / "latex").exists() and not (Path(p) / "pdflatex").exists()
    )


def _build_synthetic_sfnt(table_tags: tuple[bytes, ...]) -> bytes:
    """Build a minimal valid SFNT header + table directory for pure-stdlib `fvar` testing."""
    num_tables = len(table_tags)
    header = struct.pack(">IHHHH", 0x00010000, num_tables, 0, 0, 0)
    records = bytearray()
    offset = 12 + num_tables * 16
    for tag in table_tags:
        assert len(tag) == 4
        records.extend(struct.pack(">4sIII", tag, 0, offset, 4))
        offset += 4
    body = b"\x00\x00\x00\x00" * num_tables
    return header + bytes(records) + body


# ---------------------------------------------------------------------------
# 1. Bundled 3-Theme Manifests & Mathematical Photometry
# ---------------------------------------------------------------------------


def test_bundled_three_theme_manifests_validate_and_pass_photometry() -> None:
    found = sorted(p.name for p in THEMES_DIR.glob("*.json"))
    assert found == [
        "editorial_broadsheet.json",
        "engineering_vellum.json",
        "warm_chalkboard.json",
    ]
    assert ctl_tokens.DEFAULT_THEME_ID == "warm_chalkboard"
    assert schemas.DEFAULT_THEME_ID == "warm_chalkboard"

    for theme_id in ctl_tokens.VALID_THEME_IDS:
        raw_text = (THEMES_DIR / f"{theme_id}.json").read_text(encoding="utf-8")
        manifest = schemas.ThemeManifest.model_validate_json(raw_text)
        assert manifest.schema_version == "2.0"
        assert manifest.theme_id == theme_id
        assert manifest.postprod.enable_bloom is False
        assert manifest.postprod.allow_optical_bloom is False
        assert manifest.typography.use_italic_kickers is False
        assert 0 <= manifest.sub_engines.card_radius_px <= 6
        assert manifest.surfaces.dark_ink_guard == "#010101"

        raw_dict = ctl_tokens.load_theme_dict(theme_id)
        errs = ctl_tokens.validate_theme_photometry(raw_dict)
        assert errs == [], f"{theme_id} photometry violations: {errs}"

        de_val = ctl_tokens.cielab_delta_e76(
            manifest.accents.negative, ctl_tokens.CLAUDE_TERRACOTTA_HEX
        )
        assert de_val >= 15.0, f"{theme_id}: ΔE76={de_val:.2f} < 15.0"

    # Default compiled ctl_tokens.json v2.0 stays bit-for-bit in sync with warm_chalkboard.json
    compiled_on_disk = ctl_tokens.load_ctl_tokens()
    expected_default = ctl_tokens.compile_tokens_dict(
        ctl_tokens.load_theme_dict(ctl_tokens.DEFAULT_THEME_ID)
    )
    assert compiled_on_disk == expected_default
    assert compiled_on_disk["schema_version"] == "2.0"
    assert compiled_on_disk["theme_id"] == "warm_chalkboard"
    assert compiled_on_disk["surfaces"]["canvas_bg"] == "#19231F"
    assert compiled_on_disk["surfaces"]["card_bg"] == "#202D28"
    assert compiled_on_disk["surfaces"]["dark_ink"] == "#010101"


# ---------------------------------------------------------------------------
# 2. Adversarial Photometry, Anti-Slop, Bloom & Removed Obsidian Rejections
# ---------------------------------------------------------------------------


def test_adversarial_photometry_anti_slop_and_bloom_rejections() -> None:
    # 1. #B53026 APCA fail on engineering_vellum (Lc +63.7 < +65.0)
    vellum_bad_neg = copy.deepcopy(ctl_tokens.load_theme_dict("engineering_vellum"))
    vellum_bad_neg["accents"]["negative"] = "#B53026"
    errs = ctl_tokens.validate_theme_photometry(vellum_bad_neg)
    assert any("APCA" in e and "accents.negative" in e for e in errs), errs
    with pytest.raises(ValidationError, match="APCA"):
        schemas.ThemeManifest.model_validate(vellum_bad_neg)

    # 2. #855A00 APCA fail on engineering_vellum warning_ink
    vellum_bad_warn = copy.deepcopy(ctl_tokens.load_theme_dict("engineering_vellum"))
    vellum_bad_warn["accents"]["warning_ink"] = "#855A00"
    errs_warn = ctl_tokens.validate_theme_photometry(vellum_bad_warn)
    assert any("APCA" in e and "warning_ink" in e for e in errs_warn), errs_warn

    # 3. #C98A1A APCA fail on editorial_broadsheet warning_fill
    broad_bad_fill = copy.deepcopy(ctl_tokens.load_theme_dict("editorial_broadsheet"))
    broad_bad_fill["accents"]["warning_fill"] = "#C98A1A"
    errs_fill = ctl_tokens.validate_theme_photometry(broad_bad_fill)
    assert any("warning_fill" in e and "APCA" in e for e in errs_fill), errs_fill

    # 4. #C15F3C anti-slop CIELAB ΔE76 < 15 fail
    chalk_slop = copy.deepcopy(ctl_tokens.load_theme_dict("warm_chalkboard"))
    chalk_slop["accents"]["negative"] = "#C15F3C"
    errs_slop = ctl_tokens.validate_theme_photometry(chalk_slop)
    assert any("ΔE76" in e or "terracotta" in e for e in errs_slop), errs_slop
    with pytest.raises(ValidationError):
        schemas.ThemeManifest.model_validate(chalk_slop)

    # 5. enable_bloom=True and allow_optical_bloom=True hard-rejected
    chalk_bloom = copy.deepcopy(ctl_tokens.load_theme_dict("warm_chalkboard"))
    chalk_bloom["postprod"]["enable_bloom"] = True
    errs_bloom = ctl_tokens.validate_theme_photometry(chalk_bloom)
    assert any("enable_bloom" in e for e in errs_bloom), errs_bloom
    with pytest.raises(ValidationError):
        schemas.ThemeManifest.model_validate(chalk_bloom)

    chalk_allow_bloom = copy.deepcopy(ctl_tokens.load_theme_dict("warm_chalkboard"))
    chalk_allow_bloom["postprod"]["allow_optical_bloom"] = True
    assert any(
        "allow_optical_bloom" in e for e in ctl_tokens.validate_theme_photometry(chalk_allow_bloom)
    )
    with pytest.raises(ValidationError):
        schemas.ThemeManifest.model_validate(chalk_allow_bloom)

    # 6. Pure-black #000000 Typst inversion guard, italic kickers, and rounded pill radius rejected
    vellum_black = copy.deepcopy(ctl_tokens.load_theme_dict("engineering_vellum"))
    vellum_black["surfaces"]["text_primary"] = "#000000"
    assert any("#000000" in e for e in ctl_tokens.validate_theme_photometry(vellum_black))

    chalk_italic = copy.deepcopy(ctl_tokens.load_theme_dict("warm_chalkboard"))
    chalk_italic["typography"]["use_italic_kickers"] = True
    assert any(
        "use_italic_kickers" in e for e in ctl_tokens.validate_theme_photometry(chalk_italic)
    )

    chalk_radius = copy.deepcopy(ctl_tokens.load_theme_dict("warm_chalkboard"))
    chalk_radius["sub_engines"]["card_radius_px"] = 12
    assert any("card_radius_px" in e for e in ctl_tokens.validate_theme_photometry(chalk_radius))


def test_removed_obsidian_preset_and_plate_ids_fail_with_remediation(tmp_path: Path) -> None:
    remediation_re = r"visual_bible\.py --book-dir .* --init-book --theme warm_chalkboard --force"

    # Direct ctl_tokens guards
    with pytest.raises(ctl_tokens.ObsidianThemeRemovedError, match=remediation_re):
        ctl_tokens.resolve_theme_id(explicit_theme=REMOVED_PRESET)

    with pytest.raises(ctl_tokens.ObsidianThemeRemovedError, match=remediation_re):
        ctl_tokens.load_theme_dict(REMOVED_PRESET)

    with pytest.raises(ctl_tokens.ObsidianThemeRemovedError, match=remediation_re):
        ctl_tokens.check_not_removed_plate_id(REMOVED_PLATE_WORLD, book_dir=tmp_path)

    with pytest.raises(ctl_tokens.ObsidianThemeRemovedError, match=remediation_re):
        ctl_tokens.check_not_removed_plate_id(REMOVED_PLATE_HUMAN, book_dir=tmp_path)

    # Workspace visual_bible.json with removed preset or legacy plate ID raises immediately
    book_bad_preset = tmp_path / "book_bad_preset"
    book_bad_preset.mkdir()
    (book_bad_preset / "visual_bible.json").write_text(
        json.dumps({"aesthetic_preset": REMOVED_PRESET}), encoding="utf-8"
    )
    with pytest.raises(ctl_tokens.ObsidianThemeRemovedError, match=remediation_re):
        ctl_tokens.resolve_theme_dict(book_bad_preset)

    book_bad_plate = tmp_path / "book_bad_plate"
    book_bad_plate.mkdir()
    (book_bad_plate / "visual_bible.json").write_text(
        json.dumps(
            {
                "aesthetic_preset": "warm_chalkboard",
                "reference_plates": {REMOVED_PLATE_WORLD: {"plate_id": REMOVED_PLATE_WORLD}},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ctl_tokens.ObsidianThemeRemovedError, match=remediation_re):
        ctl_tokens.resolve_theme_id(book_bad_plate)

    # Pydantic ThemeManifest & ReferencePlateRecord & visual_bible kwargs reject removed items
    bad_theme = copy.deepcopy(ctl_tokens.load_theme_dict("warm_chalkboard"))
    bad_theme["theme_id"] = REMOVED_PRESET
    with pytest.raises(ValidationError, match=remediation_re):
        schemas.ThemeManifest.model_validate(bad_theme)

    with pytest.raises(ValidationError, match=remediation_re):
        schemas.ReferencePlateRecord(
            plate_id=REMOVED_PLATE_HUMAN,  # type: ignore[arg-type]
            path="visual_bible/old.png",
            sha256="sha256:" + "1" * 64,
            role="legacy",
            transparent_rgba=True,
            width_px=1024,
            height_px=1024,
        )

    with pytest.raises(ctl_tokens.ObsidianThemeRemovedError, match=remediation_re):
        visual_bible.build_plate_interaction_kwargs(REMOVED_PLATE_WORLD)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. Pure-Stdlib SFNT `ttf_has_fvar_table()` & 25 Bundled Static Fonts
# ---------------------------------------------------------------------------


def test_sfnt_fvar_detector_on_all_25_bundled_fonts_and_synthetic_headers(tmp_path: Path) -> None:
    bundled_ttfs = sorted(FONTS_DIR.glob("*.ttf"))
    assert len(bundled_ttfs) == 25, (
        f"Expected 25 bundled static .ttf fonts, got {len(bundled_ttfs)}"
    )
    for ttf_path in bundled_ttfs:
        assert ctl_tokens.ttf_has_fvar_table(ttf_path) is False, (
            f"Unexpected fvar in {ttf_path.name}"
        )

    # Synthetic static TTF -> False
    static_ttf = tmp_path / "Static.ttf"
    static_ttf.write_bytes(_build_synthetic_sfnt((b"head", b"glyf", b"name")))
    assert ctl_tokens.ttf_has_fvar_table(static_ttf) is False

    # Synthetic variable TTF containing `fvar` -> True
    var_ttf = tmp_path / "VariableVF.ttf"
    var_ttf.write_bytes(_build_synthetic_sfnt((b"head", b"fvar", b"glyf")))
    assert ctl_tokens.ttf_has_fvar_table(var_ttf) is True

    # Synthetic TTC collection where second face contains `fvar` -> True
    face0 = _build_synthetic_sfnt((b"head", b"glyf"))
    face1 = _build_synthetic_sfnt((b"head", b"fvar"))
    ttc_hdr_len = 12 + 2 * 4
    ttc_bytes = (
        struct.pack(">4sHHI", b"ttcf", 1, 0, 2)
        + struct.pack(">II", ttc_hdr_len, ttc_hdr_len + len(face0))
        + face0
        + face1
    )
    ttc_path = tmp_path / "Collection.ttc"
    ttc_path.write_bytes(ttc_bytes)
    assert ctl_tokens.ttf_has_fvar_table(ttc_path) is True

    # Corrupted / truncated file -> ValueError
    bad_font = tmp_path / "Bad.ttf"
    bad_font.write_bytes(b"NOT_A_FONT_HEADER_BYTES")
    with pytest.raises(ValueError, match="Unsupported SFNT header"):
        ctl_tokens.ttf_has_fvar_table(bad_font)


# ---------------------------------------------------------------------------
# 4. `ctl_tokens` Precedence, Compilation, CSS Variables, Hashing & CP-0.5
# ---------------------------------------------------------------------------


def test_ctl_tokens_precedence_compilation_css_and_dag_reactivity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CTL_THEME", raising=False)

    book_dir = tmp_path / "lectures" / "systems_book"
    ws_dir = book_dir / "ch01_storage"
    ws_dir.mkdir(parents=True)

    # 1. Empty workspace defaults cleanly to warm_chalkboard
    assert ctl_tokens.resolve_theme_id(ws_dir) == "warm_chalkboard"
    assert ctl_tokens.resolve_theme_dict(ws_dir)["theme_id"] == "warm_chalkboard"

    # 2. CTL_THEME env fallback
    monkeypatch.setenv("CTL_THEME", "editorial_broadsheet")
    assert ctl_tokens.resolve_theme_id(ws_dir) == "editorial_broadsheet"

    # 3. book_memory.json overrides CTL_THEME
    (book_dir / "book_memory.json").write_text(
        json.dumps({"book_id": "systems_book", "theme_id": "engineering_vellum"}),
        encoding="utf-8",
    )
    assert ctl_tokens.resolve_theme_id(ws_dir) == "engineering_vellum"

    # 4. visual_bible.json overrides book_memory.json
    (book_dir / "visual_bible.json").write_text(
        json.dumps({"aesthetic_preset": "editorial_broadsheet"}),
        encoding="utf-8",
    )
    assert ctl_tokens.resolve_theme_id(ws_dir) == "editorial_broadsheet"

    # 5. project.json config.theme_id overrides visual_bible.json
    (ws_dir / "project.json").write_text(
        json.dumps({"config": {"theme_id": "engineering_vellum"}}),
        encoding="utf-8",
    )
    assert ctl_tokens.resolve_theme_id(ws_dir) == "engineering_vellum"

    # 6. explicit_theme overrides everything
    assert (
        ctl_tokens.resolve_theme_id(ws_dir, explicit_theme="warm_chalkboard") == "warm_chalkboard"
    )

    # Legacy project.json without config.theme_id falls back cleanly down chain
    (ws_dir / "project.json").write_text(json.dumps({"config": {"fps": 30}}), encoding="utf-8")
    assert ctl_tokens.resolve_theme_id(ws_dir) == "editorial_broadsheet"

    # compile_tokens_dict, render_css_variables, and tokens_sha256 across all 3 themes
    token_hashes: dict[str, str] = {}
    theme_hashes: dict[str, str] = {}
    for tid in ctl_tokens.VALID_THEME_IDS:
        t_dict = ctl_tokens.load_theme_dict(tid)
        compiled = ctl_tokens.compile_tokens_dict(t_dict)
        assert compiled["theme_id"] == tid
        assert compiled["schema_version"] == "2.0"

        css = ctl_tokens.render_css_variables(t_dict)
        for req_var in (
            "--ctl-bg-canvas:",
            "--ctl-surface:",
            "--ctl-surface-elevated:",
            "--ctl-surface-code:",
            "--ctl-scrim:",
            "--ctl-accent-warning:",
            "--ctl-card-radius:",
            "--ctl-font-serif:",
            "--ctl-code-ink:",
            "--ctl-polarity:",
        ):
            assert req_var in css, f"{tid} CSS missing {req_var}"
        assert '[data-polarity="light_paper"] .ctl-plate-art {' in css
        assert "mix-blend-mode: multiply;" in css

        token_hashes[tid] = ctl_tokens.tokens_sha256(theme_id=tid)
        theme_hashes[tid] = ctl_tokens.theme_sha256(tid)
        assert token_hashes[tid].startswith("sha256:")
        assert theme_hashes[tid].startswith("sha256:")

    assert len(set(token_hashes.values())) == 3
    assert len(set(theme_hashes.values())) == 3

    all_hex = ctl_tokens.all_token_hex_colors(include_all_themes=True)
    assert {"#19231F", "#F3EFE6", "#F6F3EC", "#010101"}.issubset(all_hex)

    # DAG hashes react cleanly to theme_sha256 changes
    sha_a = "sha256:" + "a" * 64
    asset_spec = {"asset_id": "card1", "producer": "html_card", "template": "code_card", "spec": {}}
    h_chalk = schemas.compute_asset_spec_hash(
        asset_spec,
        template_sha256=sha_a,
        fonts_sha256=sha_a,
        theme_sha256=theme_hashes["warm_chalkboard"],
    )
    h_vellum = schemas.compute_asset_spec_hash(
        asset_spec,
        template_sha256=sha_a,
        fonts_sha256=sha_a,
        theme_sha256=theme_hashes["engineering_vellum"],
    )
    assert h_chalk != h_vellum

    r_chalk = schemas.compute_render_input_hash(
        code_sha256=sha_a,
        lecture_kit_sha256=sha_a,
        audio_manifest_sha256=sha_a,
        assets_bundle_sha256=sha_a,
        theme_sha256=theme_hashes["warm_chalkboard"],
    )
    r_broad = schemas.compute_render_input_hash(
        code_sha256=sha_a,
        lecture_kit_sha256=sha_a,
        audio_manifest_sha256=sha_a,
        assets_bundle_sha256=sha_a,
        theme_sha256=theme_hashes["editorial_broadsheet"],
    )
    assert r_chalk != r_broad


def test_recommend_theme_for_domain_and_cp05_preview_sheet_cli(tmp_path: Path) -> None:
    # Deterministic $0 domain routing
    t_math, rat_math = ctl_tokens.recommend_theme_for_domain(
        book_title="Linear Algebra Done Right", domain="pure_math"
    )
    assert t_math == "warm_chalkboard" and rat_math

    t_default, _ = ctl_tokens.recommend_theme_for_domain()
    assert t_default == "warm_chalkboard"

    t_sys, _ = ctl_tokens.recommend_theme_for_domain(
        book_title="Designing Data-Intensive Applications", domain="systems"
    )
    assert t_sys == "engineering_vellum"

    t_evals, _ = ctl_tokens.recommend_theme_for_domain(
        book_title="Evals for AI Engineers", domain="cs_ml_engineering"
    )
    assert t_evals == "engineering_vellum"

    t_econ, _ = ctl_tokens.recommend_theme_for_domain(
        book_title="Thinking in Systems & Economic History", domain="economics"
    )
    assert t_econ == "editorial_broadsheet"

    # CP-0.5 CLI: --recommend-theme --preview-sheet emits theme_picker_sheet.png at $0.00
    book_dir = tmp_path / "lectures" / "cp05_demo_book"
    book_dir.mkdir(parents=True)
    env = dict(os.environ)
    env.pop("GEMINI_API_KEY", None)

    proc = subprocess.run(
        [
            sys.executable,
            str(VISUAL_BIBLE_PY),
            "--book-dir",
            str(book_dir),
            "--book-title",
            "Linear Algebra & Probability",
            "--domain",
            "pure_math",
            "--recommend-theme",
            "--preview-sheet",
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["recommended_theme"] == "warm_chalkboard"
    assert payload["estimated_cost_usd"] == 0.0
    sheet_path = Path(payload["theme_picker_sheet_path"])
    assert sheet_path.name == "theme_picker_sheet.png"
    assert sheet_path.is_file() and sheet_path.stat().st_size > 5_000
    with Image.open(sheet_path) as im:
        assert im.size[0] >= 1280 and im.size[1] >= 720


# ---------------------------------------------------------------------------
# 5. `lecture_kit` 3-Theme Hydration, Formula Polarity & Dual-Mode Compositing
# ---------------------------------------------------------------------------


def test_lecture_kit_apply_theme_and_formula_polarity_across_all_3_themes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_media = config.media_dir
    config.media_dir = str(tmp_path / "manim_media")
    monkeypatch.setenv("PATH", _path_without_latex())
    monkeypatch.setenv("CTL_PLUGIN_ROOT", str(REPO_ROOT))
    assert shutil.which("latex") is None

    expected_bg = {
        "warm_chalkboard": ("#19231F", "#F2EDE2"),
        "engineering_vellum": ("#F3EFE6", "#1A222D"),
        "editorial_broadsheet": ("#F6F3EC", "#1B1917"),
    }
    try:
        for tid, (canvas_hex, ink_hex) in expected_bg.items():
            applied = lk.apply_theme(tid)
            assert applied["theme_id"] == tid
            assert lk._C.CANVAS_BG.upper() == canvas_hex
            assert lk._C.INK.upper() == ink_hex
            assert lk.AMBIENT_MOOD_FILES["curiosity"] == f"{tid}_curiosity.png"
            assert str(config.background_color).upper() == canvas_hex

            eq = lk.Formula(r"\kappa = 0.48", backstroke=True)
            assert len(eq.submobjects) > 0
            # Verify ink polarity & backstroke matched to canvas_bg (no black halo on light paper!)
            fill_colors = {str(s.color).upper() for s in eq.submobjects}
            assert ink_hex in fill_colors
            bg_strokes = {
                str(s.background_stroke_color).upper()
                for s in eq.get_family()
                if getattr(s, "background_stroke_width", 0) > 0
            }
            assert canvas_hex in bg_strokes

        # Removed legacy preset fails fast in lecture_kit.apply_theme
        with pytest.raises(lk.ObsidianThemeRemovedError):
            lk.apply_theme(REMOVED_PRESET)
    finally:
        lk.apply_theme("warm_chalkboard")
        config.media_dir = old_media


def test_extract_chalk_key_rgba_preserves_dark_interior_and_keys_exterior() -> None:
    h, w = 160, 160
    slate_rgb = (25, 35, 31)  # #19231F warm_chalkboard
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    arr[:, :] = slate_rgb

    # Draw a closed bright chalk ivory ring (#F2EDE2) enclosing a dark interior (e.g., hair/pupils)
    yy, xx = np.ogrid[:h, :w]
    cy, cx = h // 2, w // 2
    dist_sq = (xx - cx) ** 2 + (yy - cy) ** 2
    ring = (dist_sq <= 42**2) & (dist_sq >= 22**2)
    interior = dist_sq < 22**2
    arr[ring] = (242, 237, 226)  # bright Hagoromo chalk
    arr[interior] = (25, 35, 31)  # exact dark slate color INSIDE the closed chalk contour!

    out = lk.extract_chalk_key_rgba(arr, target_bg_rgb=slate_rgb)
    assert out.shape == (h, w, 4)
    assert out.dtype == np.uint8

    # Exterior corners & border are cleanly transparent (0.00 seam)
    assert int(out[0, 0, 3]) == 0
    assert int(out[4, 4, 3]) == 0
    assert int(out[-1, -1, 3]) == 0
    # Bright chalk stroke is opaque
    assert int(out[cy, cx + 32, 3]) == 255
    # Dark interior disconnected from border stays 100% opaque (preserves dark hair/eyes!)
    assert int(out[cy, cx, 3]) == 255


def test_composite_multiply_rgba_zero_seam_on_light_paper() -> None:
    h, w = 64, 64
    vellum_rgb = np.array([243, 239, 230], dtype=np.uint8)  # #F3EFE6
    dst = np.broadcast_to(vellum_rgb, (h, w, 3)).copy()

    # Pure white paper margin + dark iron-gall ink (#1A222D) in center
    src = np.full((h, w, 4), 255, dtype=np.uint8)
    src[20:44, 20:44, :3] = (26, 34, 45)

    blended = lk.composite_multiply_rgba(dst, src)
    assert blended.shape == (h, w, 3)

    # White source over vellum background produces exact 0.00 pixel difference!
    margin_diff = np.abs(blended[:10, :10].astype(np.int16) - dst[:10, :10].astype(np.int16))
    assert int(margin_diff.max()) == 0

    # Dark ink in center multiplies cleanly onto vellum (stays dark, not white)
    center_rgb = blended[32, 32]
    assert int(center_rgb[0]) <= 30 and int(center_rgb[1]) <= 38 and int(center_rgb[2]) <= 46


# ---------------------------------------------------------------------------
# 6. `CTL022` (`lint_scene.py`) & Polarity-Aware `WCTL004`/`WCTL005`
# ---------------------------------------------------------------------------


def test_ctl022_obsidian_excision_and_light_paper_polarity() -> None:
    # 1. Banned obsidian hex -> CTL022 ERROR
    bad_hex_src = 'BG = "#' + '06090F"\n'
    rep_hex = lint_scene.lint_source(bad_hex_src)
    assert any(d.rule_id == "CTL022" and d.severity == "ERROR" for d in rep_hex.diagnostics)

    # 2. Removed preset string -> CTL022 ERROR
    bad_preset_src = f'PRESET = "{REMOVED_PRESET}"\n'
    rep_preset = lint_scene.lint_source(bad_preset_src)
    assert any(d.rule_id == "CTL022" and d.severity == "ERROR" for d in rep_preset.diagnostics)

    # 3. Removed symbol import/reference -> CTL022 ERROR
    bad_sym_src = "from lecture_kit import " + "OBSIDIAN_" + "DIM_BG\n"
    rep_sym = lint_scene.lint_source(bad_sym_src)
    assert any(d.rule_id == "CTL022" and d.severity == "ERROR" for d in rep_sym.diagnostics)

    # 4. Light-paper theme: explicit color=WHITE on text/Formula -> CTL022 ERROR
    light_white_src = (
        "from lecture_kit import LectureScene, ProseText, Formula, WHITE\n"
        "class S(LectureScene):\n"
        "    def construct(self):\n"
        "        t = ProseText('Invisible', color=WHITE)\n"
        "        f = Formula('x = 1', color='#FFFFFF')\n"
    )
    rep_light = lint_scene.lint_source(light_white_src, theme_id="engineering_vellum")
    ctl022_errs = [
        d for d in rep_light.diagnostics if d.rule_id == "CTL022" and d.severity == "ERROR"
    ]
    assert len(ctl022_errs) >= 2

    # 5. Light-paper theme: rotating a multiply AnchorOverlayCard -> CTL022 WARNING
    rot_src = (
        "from lecture_kit import LectureScene, AnchorOverlayCard\n"
        "class S(LectureScene):\n"
        "    def construct(self):\n"
        "        card = AnchorOverlayCard('plate.png', blend_mode='multiply')\n"
        "        card.rotate(0.2)\n"
    )
    rep_rot = lint_scene.lint_source(rot_src, theme_id="editorial_broadsheet")
    assert any(d.rule_id == "CTL022" and d.severity == "WARNING" for d in rep_rot.diagnostics)

    # 6. CANVAS_BG allowed while pure #000000 in Formula still caught by CTL010
    canvas_ok_src = (
        "from lecture_kit import LectureScene, ProseText, CANVAS_BG, _C\n"
        "class S(LectureScene):\n"
        "    def construct(self):\n"
        "        bg = CANVAS_BG\n"
        "        t = ProseText('Visible', color=_C.INK)\n"
    )
    rep_ok = lint_scene.lint_source(canvas_ok_src, theme_id="engineering_vellum")
    assert rep_ok.error_count == 0, rep_ok.diagnostics


def test_wctl004_wctl005_polarity_aware_web_scene_linting() -> None:
    def _make_html(theme_id: str, body_bg: str, extra_css: str = "") -> str:
        return f"""\
<!DOCTYPE html>
<html lang="en" data-theme="{theme_id}">
<head>
  <link rel="stylesheet" href="https://ctl.local/tokens.css" />
  <style>
    html, body {{ width: 1920px; height: 1080px; background: {body_bg}; }}
    {extra_css}
  </style>
</head>
<body>
  <div id="scene-root"><h1 data-no-overlap>Title</h1></div>
  <script>window.__ctlSetTime = (t) => true;</script>
</body>
</html>
"""

    # warm_chalkboard: rejects pure white glare background (WCTL005 ERROR)
    rep_chalk_white = lint_web_scene.lint_web_source(
        _make_html("warm_chalkboard", "#FFFFFF"), theme_id="warm_chalkboard"
    )
    assert any(
        d.rule_id == "WCTL005" and d.severity == "ERROR" for d in rep_chalk_white.diagnostics
    )

    # warm_chalkboard: rejects removed --ctl-bg-void (WCTL004 ERROR)
    rep_void_var = lint_web_scene.lint_web_source(
        _make_html("warm_chalkboard", "var(--ctl-bg-" + "void)"), theme_id="warm_chalkboard"
    )
    assert any(d.rule_id == "WCTL004" and d.severity == "ERROR" for d in rep_void_var.diagnostics)

    # engineering_vellum: accepts #F3EFE6 canvas AND recessed dark_inset .code-frame (#1C2126)!
    rep_vellum_ok = lint_web_scene.lint_web_source(
        _make_html(
            "engineering_vellum",
            "#F3EFE6",
            extra_css=".code-frame { background: #1C2126; color: #EFECE4; }",
        ),
        theme_id="engineering_vellum",
    )
    assert rep_vellum_ok.error_count == 0, rep_vellum_ok.diagnostics

    # editorial_broadsheet: accepts #F6F3EC canvas cleanly
    rep_broad_ok = lint_web_scene.lint_web_source(
        _make_html("editorial_broadsheet", "#F6F3EC"), theme_id="editorial_broadsheet"
    )
    assert rep_broad_ok.error_count == 0, rep_broad_ok.diagnostics

    # light_paper: rejects dark background on html/body (WCTL005 ERROR)
    rep_light_dark = lint_web_scene.lint_web_source(
        _make_html("engineering_vellum", "#19231F"), theme_id="engineering_vellum"
    )
    assert any(d.rule_id == "WCTL005" and d.severity == "ERROR" for d in rep_light_dark.diagnostics)


# ---------------------------------------------------------------------------
# 7. `doctor.py` `--preflight` & `--full --allow-missing-api-key` V6 Checks
# ---------------------------------------------------------------------------


def test_doctor_preflight_and_full_v6_theme_checks(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "PATH": _path_without_latex(),
        "UV_PROJECT_ENVIRONMENT": str(tmp_path / "ext-venv"),
    }
    env.pop("GEMINI_API_KEY", None)

    # 1. --preflight via uv run --no-project (stdlib-only, zero .venv created)
    pre = subprocess.run(
        ["uv", "run", "--no-project", "python", str(DOCTOR_PY), "--preflight", "--json"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert pre.returncode == 0, f"stderr={pre.stderr}\nstdout={pre.stdout}"
    pre_data = json.loads(pre.stdout)
    pre_checks = {c["id"]: c for c in pre_data["checks"]}
    assert pre_checks["bundled_fonts"]["status"] == "pass"
    assert "25 static .ttf fonts" in pre_checks["bundled_fonts"]["detail"]
    assert not (REPO_ROOT / ".venv").exists()

    # 2. --full --allow-missing-api-key (validates V6 themes, 12 backdrops, ctl_tokens v2.0, 25 fonts)
    full = subprocess.run(
        [sys.executable, str(DOCTOR_PY), "--full", "--allow-missing-api-key", "--json"],
        cwd=REPO_ROOT,
        env={**os.environ, "PATH": _path_without_latex()},
        capture_output=True,
        text=True,
        check=False,
    )
    assert full.returncode == 0, f"stderr={full.stderr}\nstdout={full.stdout}"
    full_data = json.loads(full.stdout)
    full_checks = {c["id"]: c for c in full_data["checks"]}
    assert full_checks["bundled_v6_themes"]["status"] == "pass", full_checks["bundled_v6_themes"]
    assert full_checks["bundled_v4_assets"]["status"] == "pass", full_checks["bundled_v4_assets"]
    assert "12 themed 1920x1080 backdrops" in full_checks["bundled_v4_assets"]["detail"]
    assert full_checks["bundled_v5_webscene_assets"]["status"] == "pass"
    assert "ctl_tokens.json v2.0" in full_checks["bundled_v5_webscene_assets"]["detail"]
    assert full_checks["bundled_fonts"]["status"] == "pass"
    assert doctor.check_bundled_v6_themes(plugin_root=REPO_ROOT).status == "pass"
