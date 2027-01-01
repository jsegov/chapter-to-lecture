"""Tests for root plugin manifests, hooks.json, SKILL.md, AGENTS.md, pyproject.toml, fonts, and .gitignore."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import struct
import subprocess
import tomllib
import wave
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont
from PIL import ImageFont

REPO_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_FONTS = (
    "cmunrm.ttf",
    "cmunbx.ttf",
    "cmunti.ttf",
    "cmunbi.ttf",
    "IBMPlexMono-Regular.ttf",
    "IBMPlexMono-Medium.ttf",
    "IBMPlexMono-Bold.ttf",
    "IBMPlexSans-Regular.ttf",
    "IBMPlexSans-Medium.ttf",
    "IBMPlexSans-SemiBold.ttf",
    "IBMPlexSans-Bold.ttf",
    "Inter-Regular.ttf",
    "Inter-Medium.ttf",
    "Inter-SemiBold.ttf",
    "Inter-Bold.ttf",
    "Inter-Black.ttf",
    "Inter-Italic.ttf",
    "JetBrainsMonoNL-Regular.ttf",
    "JetBrainsMonoNL-Medium.ttf",
    "JetBrainsMonoNL-Bold.ttf",
    "JetBrainsMonoNL-Italic.ttf",
    "SourceSerif4-Regular.ttf",
    "SourceSerif4-SemiBold.ttf",
    "SourceSerif4-Bold.ttf",
    "SourceSerif4-Italic.ttf",
)

EXPECTED_OFL_FILES = (
    "OFL-CMU.txt",
    "OFL-IBMPlex.txt",
    "OFL-Inter.txt",
    "OFL-JetBrainsMono.txt",
    "OFL-SourceSerif4.txt",
)

EXPECTED_V6_BACKGROUNDS = tuple(
    f"{theme_id}_{mood}.png"
    for theme_id in ("warm_chalkboard", "engineering_vellum", "editorial_broadsheet")
    for mood in ("curiosity", "build", "derivation", "resolution")
)

EXPECTED_V4_SFX = (
    "whoosh_in.wav",
    "whoosh_out.wav",
    "tick_soft.wav",
    "pop_reveal.wav",
    "bloom_formula.wav",
    "chime_ponder.wav",
    "thud_alert.wav",
    "lock_click.wav",
)

EXPECTED_V4_SCRIPTS = (
    "visual_bible.py",
    "genmedia_assets.py",
    "build_tier1_assets.py",
)

EXPECTED_V4_MOTION_TEMPLATES = (
    "act_stinger.html",
    "animated_code_diff.html",
)

EXPECTED_V5_SCRIPTS = (
    "ctl_tokens.py",
    "gemini_qa.py",
    "lint_web_scene.py",
)

EXPECTED_V5_PHASE2_SCRIPTS = (
    "run_experiments.py",
    "critic_audit.py",
)

EXPECTED_V5_WEBSCENE_TEMPLATES = (
    "_base_web_scene.html",
    "world_3d_orbit.html",
    "data_morph_katex.html",
    "terminal_notebook_replay.html",
    "trace_stream_panel.html",
    "act_stinger_v2.html",
)

EXPECTED_V5_PHASE2_WEBSCENE_TEMPLATES = (
    "eval_harness_replay.html",
    "sim_playground_canvas.html",
    "world_map_flyin.html",
    "normal_relight_stage.html",
)

EXPECTED_V5_PHASE3_SCRIPTS = (
    "thumbnails.py",
    "compile_shorts.py",
    "export_explorable.py",
    "dub_lecture.py",
)

EXPECTED_V6_THUMBNAIL_TEMPLATES = (
    "_thumb_base.html",
    "thumb_big_number_poster.html",
    "thumb_full_bleed_paradox.html",
    "thumb_magnified_anomaly.html",
    "thumb_split_reality.html",
    "youtube_feed_sheet.html",
)

EXPECTED_V5_PHASE3_SHORTS_TEMPLATES = (
    "_base_short_9x16.html",
    "short_plate_story.html",
    "short_math_widget.html",
    "short_workbench_clip.html",
)

EXPECTED_V5_PHASE3_EXPLORABLE_TEMPLATES = ("_base_explorable.html",)

EXPECTED_V5_PHASE3_MOTION_TEMPLATES = ("youtube_endscreen_coda.html",)

EXPECTED_V5_VENDOR_LIBS = (
    "d3",
    "observable-plot",
    "flubber",
    "katex",
    "roughjs",
    "xterm",
    "three",
    "ctl",
)

EXPECTED_V5_TOKEN_SECTIONS = (
    "schema_version",
    "surfaces",
    "palette",
    "typography",
    "safe_zones_1080p",
    "easings",
)

EXPECTED_RUNTIME_DEPS = (
    "manim",
    "tex2typst",
    "d2lang",
    "matplotlib",
    "seaborn",
    "playwright",
    "jinja2",
    "google-genai",
    "pillow",
    "pydantic",
    "pypdfium2",
    "pygments",
)

BANNED_DEPS = (
    "manim-voiceover",
    "manim-dsa",
    "manimml",
    "pymupdf",
    "fitz",
    "opencv-python",
    "opencv-python-headless",
    "scipy",
)


def _normalize_dep_name(spec: str) -> str:
    match = re.match(r"^\s*([A-Za-z0-9_.-]+)", spec)
    assert match, f"Could not parse dependency spec: {spec!r}"
    return match.group(1).lower().replace("_", "-")


def _parse_simple_frontmatter(text: str) -> dict[str, str]:
    """Parse SKILL.md YAML frontmatter using stdlib (handles folded >- scalars)."""
    lines = text.splitlines()
    assert lines and lines[0].strip() == "---", "SKILL.md must start with YAML frontmatter '---'"
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    assert end_idx is not None, "SKILL.md frontmatter missing closing '---'"

    data: dict[str, str] = {}
    current_key: str | None = None
    folded_lines: list[str] = []

    def _flush() -> None:
        nonlocal current_key, folded_lines
        if current_key is not None:
            data[current_key] = " ".join(part.strip() for part in folded_lines if part.strip())
            current_key = None
            folded_lines = []

    for line in lines[1:end_idx]:
        if current_key is not None and (line.startswith("  ") or line.strip() == ""):
            folded_lines.append(line)
            continue
        _flush()
        assert ":" in line, f"Malformed frontmatter line: {line!r}"
        key, raw_val = line.split(":", 1)
        key = key.strip()
        val = raw_val.strip()
        if val in (">-", ">", "|-", "|"):
            current_key = key
            folded_lines = []
        else:
            data[key] = val.strip('"').strip("'")
    _flush()
    return data


def test_root_plugin_json() -> None:
    manifest_path = REPO_ROOT / "plugin.json"
    assert manifest_path.is_file()
    data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert data["name"] == "chapter-to-lecture"
    assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", data["name"])
    assert re.fullmatch(r"\d+\.\d+\.\d+", data["version"])
    assert data["displayName"]
    assert len(data["description"]) >= 20
    assert "18-26 minute" in data["description"]
    assert "20-30 minute" not in data["description"]
    assert data["license"] == "MIT"
    assert data["homepage"].startswith("https://")
    assert data["repository"].startswith("https://")
    assert data["author"]["name"] == "jsegov"
    assert data["author"]["url"].startswith("https://")
    assert "skills" not in data, "Omit skills so Antigravity auto-discovers skills/*/SKILL.md"
    assert not data.get("disabled", False)

    prompts = data["suggestedPrompts"]
    assert isinstance(prompts, list) and 1 <= len(prompts) <= 3
    assert all(isinstance(p, str) and p.strip() for p in prompts)

    # Logo must exist and be a valid 1:1 >=128x128 SVG
    logo_path = REPO_ROOT / data["logo"]
    assert logo_path.is_file(), f"Missing logo at {logo_path}"
    root = ET.fromstring(logo_path.read_text(encoding="utf-8"))
    assert root.tag.endswith("svg")
    width = float(root.attrib["width"].replace("px", ""))
    height = float(root.attrib["height"].replace("px", ""))
    assert width == height and width >= 128

    # Zero MCP server config in v1
    assert not (REPO_ROOT / "mcp_config.json").exists()


def test_claude_plugin_compat_manifest() -> None:
    compat_path = REPO_ROOT / ".claude-plugin" / "plugin.json"
    assert compat_path.is_file()
    data = json.loads(compat_path.read_text(encoding="utf-8"))
    assert data["name"] == "chapter-to-lecture"
    assert "18-26 minute" in data["description"]
    assert "20-30 minute" not in data["description"]
    assert data["skills"] == "./skills/"
    assert data["license"] == "MIT"
    assert not (REPO_ROOT / "hooks" / "hooks.json").exists()


def test_manifest_version_parity() -> None:
    root_plugin = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
    claude_plugin = json.loads(
        (REPO_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    uv_lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))

    runtime_pkgs = [
        pkg for pkg in uv_lock.get("package", []) if pkg.get("name") == "chapter-to-lecture-runtime"
    ]
    assert len(runtime_pkgs) == 1, (
        "Expected exactly one chapter-to-lecture-runtime entry in uv.lock"
    )

    versions = {
        "plugin.json": root_plugin["version"],
        ".claude-plugin/plugin.json": claude_plugin["version"],
        "pyproject.toml": pyproject["project"]["version"],
        "uv.lock": runtime_pkgs[0]["version"],
    }
    for source, ver in versions.items():
        assert re.fullmatch(r"\d+\.\d+\.\d+", ver), f"Invalid SemVer in {source}: {ver!r}"
    assert len(set(versions.values())) == 1, f"Version mismatch across manifests: {versions}"


def test_root_hooks_json() -> None:
    hooks_path = REPO_ROOT / "hooks.json"
    assert hooks_path.is_file()
    data = json.loads(hooks_path.read_text(encoding="utf-8"))

    assert "chapter-to-lecture-scene-ast-lint" in data
    group = data["chapter-to-lecture-scene-ast-lint"]
    assert group["enabled"] is True
    post_hooks = group["PostToolUse"]
    assert isinstance(post_hooks, list) and len(post_hooks) == 1

    entry = post_hooks[0]
    expected_tools = {
        "write_file",
        "edit_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
    }
    assert set(entry["matcher"].split("|")) == expected_tools
    assert len(entry["hooks"]) == 1

    cmd_hook = entry["hooks"][0]
    assert cmd_hook["type"] == "command"
    assert cmd_hook["timeout"] <= 15
    assert "uv run --no-project" in cmd_hook["command"]
    assert "./skills/chapter-to-lecture/scripts/lint_scene.py --hook" in cmd_hook["command"]


def test_pyproject_toml_and_uv_lock() -> None:
    pyproject_path = REPO_ROOT / "pyproject.toml"
    assert pyproject_path.is_file()
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))

    # Strictly zero user-facing CLI
    assert data.get("tool", {}).get("uv", {}).get("package") is False
    assert "build-system" not in data
    assert "scripts" not in data["project"]

    deps = data["project"]["dependencies"]
    assert len(deps) == 12
    assert "manim[typst]==0.22.1" in deps

    dep_names = {_normalize_dep_name(d) for d in deps}
    for req in EXPECTED_RUNTIME_DEPS:
        assert req in dep_names, f"Missing required runtime dep: {req}"
    for banned in BANNED_DEPS:
        assert banned not in dep_names, f"Banned dep found in pyproject.toml: {banned}"

    local_align = data["project"]["optional-dependencies"]["local-align"]
    local_align_names = {_normalize_dep_name(d) for d in local_align}
    assert {"faster-whisper", "torchaudio"}.issubset(local_align_names)

    dev_deps = data["dependency-groups"]["dev"]
    dev_names = {_normalize_dep_name(d) for d in dev_deps}
    assert {"pytest", "ruff"}.issubset(dev_names)

    lock_path = REPO_ROOT / "uv.lock"
    assert lock_path.is_file() and lock_path.stat().st_size > 0


def test_rules_agents_md_size_and_guardrails() -> None:
    agents_path = REPO_ROOT / "rules" / "AGENTS.md"
    assert agents_path.is_file()
    raw_bytes = agents_path.read_bytes()
    # Keep < 10,000 B as the permanent CI ceiling (V6 targets < 9,600 B).
    assert len(raw_bytes) < 10_000, f"rules/AGENTS.md is {len(raw_bytes)} bytes (must be < 10,000)"

    text = raw_bytes.decode("utf-8")
    for required_token in (
        "package = false",
        "MathTex",
        "ShowCreation",
        "LANCZOS",
        "#010101",
        "warm_chalkboard",
        "engineering_vellum",
        "editorial_broadsheet",
        "#19231F",
        "#F2EDE2",
        "SVGMobject",
        "manim-voiceover",
        "lyria-4",
        "^scene_[0-9]{2}_[a-z0-9_]+$",
        "CP-1",
        "trace_route",
        "CTL013",
        "CTL016",
    ):
        assert required_token in text, (
            f"Missing guardrail token {required_token!r} in rules/AGENTS.md"
        )
    for banned in ("obsidian_" + "isometric_minimal", "#" + "06090F", "#" + "0D1117"):
        assert banned not in text, f"Removed legacy token {banned!r} leaked into rules/AGENTS.md"


def test_skill_md_frontmatter_and_skeleton() -> None:
    skill_path = REPO_ROOT / "skills" / "chapter-to-lecture" / "SKILL.md"
    assert skill_path.is_file()
    text = skill_path.read_text(encoding="utf-8")
    fm = _parse_simple_frontmatter(text)

    assert fm["name"] == "chapter-to-lecture"
    assert fm["name"] == skill_path.parent.name
    assert 1 <= len(fm["description"]) <= 1024
    assert fm["license"] == "MIT"
    assert fm["compatibility"]

    assert "UV_PROJECT_ENVIRONMENT" in text
    assert "doctor.py" in text and "--preflight --json" in text
    assert "schemas.py" in text and "validate chapter_knowledge" in text
    assert "lint_storyboard.py" in text
    assert "music_bed.py" in text
    assert "visual_bible.py" in text
    assert "run_experiments.py" in text
    assert "critic_audit.py" in text
    assert "thumbnails.py" in text
    assert "compile_shorts.py" in text
    assert "export_explorable.py" in text
    assert "dub_lecture.py" in text
    assert "--youtube-endscreen" in text
    assert "--music-dir" not in text, "Stale --music-dir flag must not appear in SKILL.md"
    assert "M0 Skeleton Notice" not in text, "Finalized SKILL.md must remove M0 skeleton notice"

    refs_dir = skill_path.parent / "references"
    v5_deep_refs = {
        "web_scene_api.md",
        "computed_truth_lab.md",
        "story_world_and_genmedia.md",
        "critic_loop_guide.md",
        "multiformat_distribution.md",
    }
    for ref_name in (
        "3b1b_style_spec.md",
        "storyboard_schema.md",
        "computed_truth_lab.md",
        "story_world_and_genmedia.md",
        "critic_loop_guide.md",
        "multiformat_distribution.md",
        "lecture_kit_api.md",
        "web_scene_api.md",
        "visual_craft_and_genmedia.md",
        "qa_rubric.md",
    ):
        ref_path = refs_dir / ref_name
        min_bytes = 2_500 if ref_name in v5_deep_refs else 500
        assert ref_path.is_file() and ref_path.stat().st_size > min_bytes, (
            f"Missing/too-small {ref_path}"
        )
        assert f"references/{ref_name}" in text, f"SKILL.md does not link references/{ref_name}"


def test_license_file() -> None:
    license_path = REPO_ROOT / "LICENSE"
    assert license_path.is_file()
    license_text = license_path.read_text(encoding="utf-8")
    assert license_text.startswith("MIT License\n")
    assert "Permission is hereby granted, free of charge" in license_text
    assert "SIL Open Font License" not in license_text, (
        "Keep LICENSE pure MIT so GitHub licensee detects MIT; place font notices in THIRD_PARTY_NOTICES.md"
    )
    assert "Third-Party Font Notice" not in license_text

    notices_path = REPO_ROOT / "THIRD_PARTY_NOTICES.md"
    assert notices_path.is_file()
    notices_text = notices_path.read_text(encoding="utf-8")
    assert "SIL Open Font License 1.1" in notices_text
    assert "assets/fonts/" in notices_text
    for ofl_name in EXPECTED_OFL_FILES:
        assert ofl_name in notices_text, f"Missing {ofl_name} attribution in THIRD_PARTY_NOTICES.md"
    assert "ISC License" in notices_text
    assert "assets/icons/LICENSE-Lucide-ISC.txt" in notices_text
    assert "Bundled Offline WebScene Runtime Libraries" in notices_text
    assert "skills/chapter-to-lecture/assets/vendor/" in notices_text
    for vendor_ref in (
        "d3/LICENSE.txt",
        "observable-plot/LICENSE.txt",
        "flubber/LICENSE.txt",
        "katex/LICENSE.txt",
        "roughjs/LICENSE.txt",
        "xterm/LICENSE.txt",
        "three/LICENSE.txt",
        "ctl/LICENSE.txt",
        "web_lecture_kit.js",
    ):
        assert vendor_ref in notices_text, (
            f"Missing {vendor_ref} attribution in THIRD_PARTY_NOTICES.md"
        )

    lucide_lic = REPO_ROOT / "assets" / "icons" / "LICENSE-Lucide-ISC.txt"
    assert lucide_lic.is_file() and lucide_lic.stat().st_size > 0
    assert "ISC" in lucide_lic.read_text(encoding="utf-8", errors="replace")


def test_bundled_static_ttf_fonts_and_ofl_licenses() -> None:
    fonts_dir = REPO_ROOT / "assets" / "fonts"
    assert fonts_dir.is_dir()

    for font_name in EXPECTED_FONTS:
        font_path = fonts_dir / font_name
        assert font_path.is_file() and font_path.stat().st_size > 0, (
            f"Missing/empty font {font_name}"
        )

        # Must load cleanly in Pillow FreeType renderer
        pil_font = ImageFont.truetype(str(font_path), size=24)
        bbox = pil_font.getbbox("Cohen kappa = 0.48")
        assert bbox[2] > bbox[0] and bbox[3] > bbox[1], f"Invalid glyph bbox for {font_name}"

        # Must be a genuine static TrueType font (glyf outlines, NO variable fvar axis table)
        tt = TTFont(str(font_path))
        try:
            assert "glyf" in tt, f"{font_name} is not a TrueType (glyf) font"
            assert "fvar" not in tt, f"{font_name} is a variable font (must be static .ttf)"
        finally:
            tt.close()

    for ofl_name in EXPECTED_OFL_FILES:
        ofl_path = fonts_dir / ofl_name
        assert ofl_path.is_file() and ofl_path.stat().st_size > 0, (
            f"Missing/empty license {ofl_name}"
        )
        content = ofl_path.read_text(encoding="utf-8", errors="replace")
        assert "SIL OPEN FONT LICENSE" in content.upper(), (
            f"{ofl_name} does not contain SIL OFL text"
        )


def test_bundled_v4_assets_scripts_and_templates() -> None:
    skill_dir = REPO_ROOT / "skills" / "chapter-to-lecture"
    scripts_dir = skill_dir / "scripts"
    for script_name in EXPECTED_V4_SCRIPTS:
        script_path = scripts_dir / script_name
        assert script_path.is_file() and script_path.stat().st_size > 0, (
            f"Missing/empty V4 script {script_name}"
        )

    motion_dir = skill_dir / "templates" / "motion"
    assert motion_dir.is_dir()
    for tmpl_name in EXPECTED_V4_MOTION_TEMPLATES:
        tmpl_path = motion_dir / tmpl_name
        assert tmpl_path.is_file() and tmpl_path.stat().st_size > 0, (
            f"Missing/empty V4 motion template {tmpl_name}"
        )
        assert "__ctlSetTime" in tmpl_path.read_text(encoding="utf-8")

    # 12 themed 1920x1080 PNG mood backdrops (3 themes x 4 moods)
    bg_dir = REPO_ROOT / "assets" / "backgrounds"
    assert bg_dir.is_dir()
    actual_bgs = sorted(p.name for p in bg_dir.glob("*.png"))
    assert actual_bgs == sorted(EXPECTED_V6_BACKGROUNDS)
    for bg_name in EXPECTED_V6_BACKGROUNDS:
        bg_path = bg_dir / bg_name
        assert bg_path.is_file(), f"Missing V6 backdrop {bg_name}"
        hdr = bg_path.read_bytes()[:24]
        assert hdr[:8] == b"\x89PNG\r\n\x1a\n", f"Invalid PNG signature in {bg_name}"
        w, h = struct.unpack(">II", hdr[16:24])
        assert (w, h) == (1920, 1080), f"Expected 1920x1080 in {bg_name}, got {(w, h)}"

    # 96 curated ISC Lucide vector icons
    icons_dir = REPO_ROOT / "assets" / "icons"
    lucide_json = icons_dir / "lucide_paths.json"
    assert lucide_json.is_file()
    lucide_data = json.loads(lucide_json.read_text(encoding="utf-8"))
    assert lucide_data.get("license") == "ISC"
    icons_map = lucide_data.get("icons", {})
    assert isinstance(icons_map, dict) and len(icons_map) == 96
    for icon_name, spec in icons_map.items():
        assert isinstance(icon_name, str) and icon_name
        assert spec, f"Empty icon path spec for {icon_name}"

    # 8 D-minor 48 kHz studio micro-SFX WAVs
    sfx_dir = REPO_ROOT / "assets" / "sfx"
    assert sfx_dir.is_dir()
    total_sfx_bytes = 0
    for sfx_name in EXPECTED_V4_SFX:
        sfx_path = sfx_dir / sfx_name
        assert sfx_path.is_file(), f"Missing micro-SFX WAV {sfx_name}"
        total_sfx_bytes += sfx_path.stat().st_size
        with wave.open(str(sfx_path), "rb") as wf:
            assert wf.getframerate() == 48_000, f"Expected 48 kHz in {sfx_name}"
            assert wf.getnframes() > 0, f"Empty WAV frames in {sfx_name}"
    assert total_sfx_bytes <= 512 * 1024, f"SFX pack too large: {total_sfx_bytes} bytes"


def test_bundled_v5_webscene_assets_tokens_vendor_and_scripts() -> None:
    skill_dir = REPO_ROOT / "skills" / "chapter-to-lecture"
    scripts_dir = skill_dir / "scripts"
    for script_name in EXPECTED_V5_SCRIPTS:
        script_path = scripts_dir / script_name
        assert script_path.is_file() and script_path.stat().st_size > 0, (
            f"Missing/empty V5 script {script_name}"
        )

    # 1. Single-source ctl_tokens.json v2.0 (warm_chalkboard primary default)
    tokens_path = skill_dir / "assets" / "ctl_tokens.json"
    assert tokens_path.is_file() and tokens_path.stat().st_size > 0
    tokens = json.loads(tokens_path.read_text(encoding="utf-8"))
    for section in EXPECTED_V5_TOKEN_SECTIONS:
        assert section in tokens, f"ctl_tokens.json missing section {section!r}"
    assert tokens["schema_version"] == "2.0"
    assert tokens["theme_id"] == "warm_chalkboard"
    assert tokens["surfaces"]["canvas_bg"] == "#19231F"
    assert tokens["surfaces"]["card_bg"] == "#202D28"
    assert tokens["surfaces"]["dark_ink"] == "#010101"
    assert tokens["safe_zones_1080p"]["caption_safe_y_px"] == 925

    # 2. Pure-MIT/ISC offline vendor pack + SHA-256 manifest + zero GSAP + < 3 MiB cap
    vendor_dir = skill_dir / "assets" / "vendor"
    vendor_root = vendor_dir.resolve()
    manifest_path = vendor_dir / "manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    allowed_licenses = {"MIT", "ISC"}

    libraries = manifest.get("libraries")
    files = manifest.get("files")
    assert isinstance(libraries, list) and len(libraries) == len(EXPECTED_V5_VENDOR_LIBS)
    assert {lib["id"] for lib in libraries} == set(EXPECTED_V5_VENDOR_LIBS)
    for lib in libraries:
        assert lib["license"] in allowed_licenses, f"Disallowed license for {lib['id']}"
        assert "gsap" not in str(lib["id"]).lower()
        assert "gsap" not in str(lib.get("package", "")).lower()
        lic_path = (vendor_dir / lib["license_file"]).resolve()
        assert lic_path.is_relative_to(vendor_root) and lic_path.is_file()
        assert lic_path.stat().st_size > 0

    assert isinstance(files, list) and len(files) > 0
    total_vendor_bytes = manifest_path.stat().st_size
    seen_paths: set[str] = set()
    for entry in files:
        rel_path = entry["path"]
        assert "gsap" not in rel_path.lower(), f"Forbidden GSAP vendor path: {rel_path}"
        assert entry["license"] in allowed_licenses, f"Disallowed license on {rel_path}"
        assert rel_path not in seen_paths, f"Duplicate manifest entry: {rel_path}"
        seen_paths.add(rel_path)

        target = (vendor_dir / rel_path).resolve()
        assert target.is_relative_to(vendor_root) and target.is_file(), (
            f"Missing vendor file {rel_path}"
        )
        raw = target.read_bytes()
        assert len(raw) == entry["bytes"], f"Size mismatch for {rel_path}"
        expected_sha = str(entry["sha256"]).strip().lower().removeprefix("sha256:")
        assert hashlib.sha256(raw).hexdigest() == expected_sha, f"SHA-256 mismatch for {rel_path}"
        total_vendor_bytes += len(raw)

    assert "ctl/web_lecture_kit.js" in seen_paths
    kit_text = (vendor_dir / "ctl" / "web_lecture_kit.js").read_text(encoding="utf-8")
    assert "__ctlCollectSfx" in kit_text and "__ctlBeatOffsets" in kit_text
    assert total_vendor_bytes <= 3 * 1024 * 1024, (
        f"Vendor pack size {total_vendor_bytes} B exceeds 3 MiB cap"
    )

    for disk_file in sorted(vendor_dir.rglob("*")):
        if not disk_file.is_file():
            continue
        rel_posix = disk_file.relative_to(vendor_dir).as_posix()
        assert "gsap" not in rel_posix.lower(), f"Forbidden GSAP file on disk: {rel_posix}"
        if rel_posix.startswith("katex/fonts/"):
            assert rel_posix.endswith(".woff2"), f"Non-.woff2 KaTeX font: {rel_posix}"
        if rel_posix != "manifest.json":
            assert rel_posix in seen_paths, f"Unlisted file in vendor directory: {rel_posix}"

    # 3. Six Tier-A WebScene templates (Phase 1)
    web_scenes_dir = skill_dir / "templates" / "web_scenes"
    assert web_scenes_dir.is_dir()
    for tmpl_name in EXPECTED_V5_WEBSCENE_TEMPLATES:
        tmpl_path = web_scenes_dir / tmpl_name
        assert tmpl_path.is_file() and tmpl_path.stat().st_size > 0, (
            f"Missing/empty WebScene template {tmpl_name}"
        )
        tmpl_text = tmpl_path.read_text(encoding="utf-8")
        if tmpl_name == "_base_web_scene.html":
            assert "__ctlSetTime" in tmpl_text or "web_lecture_kit.js" in tmpl_text
        else:
            assert "__ctlSetTime" in tmpl_text or "_base_web_scene.html" in tmpl_text


def test_bundled_v5_phase2_scripts_templates_and_zero_scipy() -> None:
    skill_dir = REPO_ROOT / "skills" / "chapter-to-lecture"
    scripts_dir = skill_dir / "scripts"

    for script_name in EXPECTED_V5_PHASE2_SCRIPTS:
        script_path = scripts_dir / script_name
        assert script_path.is_file() and script_path.stat().st_size > 0, (
            f"Missing/empty Phase 2 script {script_name}"
        )

    web_scenes_dir = skill_dir / "templates" / "web_scenes"
    for tmpl_name in EXPECTED_V5_PHASE2_WEBSCENE_TEMPLATES:
        tmpl_path = web_scenes_dir / tmpl_name
        assert tmpl_path.is_file() and tmpl_path.stat().st_size > 0, (
            f"Missing/empty Phase 2 WebScene template {tmpl_name}"
        )
        tmpl_text = tmpl_path.read_text(encoding="utf-8")
        assert "__ctlSetTime" in tmpl_text, f"{tmpl_name} missing __ctlSetTime hook"
        assert "registerWidget" in tmpl_text or "__ctlWidget" in tmpl_text, (
            f"{tmpl_name} missing dual-mode window.__ctlWidget export"
        )

    # Zero scipy imports anywhere across plugin scripts (locked 12-dep pure-NumPy invariant)
    scipy_offenders: list[str] = []
    for py_path in sorted(scripts_dir.glob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "scipy" or alias.name.startswith("scipy."):
                        scipy_offenders.append(f"{py_path.name}:{node.lineno}: import {alias.name}")
            elif (
                isinstance(node, ast.ImportFrom)
                and node.module
                and (node.module == "scipy" or node.module.startswith("scipy."))
            ):
                scipy_offenders.append(f"{py_path.name}:{node.lineno}: from {node.module}")
    assert not scipy_offenders, f"Forbidden scipy imports in plugin scripts: {scipy_offenders}"


def test_bundled_v5_phase3_scripts_templates_and_hygiene() -> None:
    skill_dir = REPO_ROOT / "skills" / "chapter-to-lecture"
    scripts_dir = skill_dir / "scripts"

    for script_name in EXPECTED_V5_PHASE3_SCRIPTS:
        script_path = scripts_dir / script_name
        assert script_path.is_file() and script_path.stat().st_size > 0, (
            f"Missing/empty Phase 3 script {script_name}"
        )

    thumbs_dir = skill_dir / "templates" / "thumbnails"
    assert thumbs_dir.is_dir()
    actual_thumb_tpls = sorted(p.name for p in thumbs_dir.glob("*.html"))
    assert actual_thumb_tpls == sorted(EXPECTED_V6_THUMBNAIL_TEMPLATES), (
        f"Unexpected V6 thumbnail templates: {actual_thumb_tpls}"
    )
    assert not (thumbs_dir / ("thumb_" + "dynamic_16x9.html")).exists()
    for tmpl_name in EXPECTED_V6_THUMBNAIL_TEMPLATES:
        tmpl_path = thumbs_dir / tmpl_name
        assert tmpl_path.is_file() and tmpl_path.stat().st_size > 0, (
            f"Missing/empty V6 thumbnail template {tmpl_name}"
        )
        tmpl_text = tmpl_path.read_text(encoding="utf-8")
        assert "CMU Serif" not in tmpl_text, f"{tmpl_name} must ban CMU Serif"
        if tmpl_name == "_thumb_base.html":
            assert "Inter" in tmpl_text
            assert "roughjs/rough.js" in tmpl_text
        elif tmpl_name == "youtube_feed_sheet.html":
            assert "Inter" in tmpl_text
            assert "#0f0f0f" in tmpl_text.lower()
            assert "#ffffff" in tmpl_text.lower()
        else:
            assert "_thumb_base.html" in tmpl_text

    shorts_dir = skill_dir / "templates" / "shorts"
    assert shorts_dir.is_dir()
    for tmpl_name in EXPECTED_V5_PHASE3_SHORTS_TEMPLATES:
        tmpl_path = shorts_dir / tmpl_name
        assert tmpl_path.is_file() and tmpl_path.stat().st_size > 0, (
            f"Missing/empty Phase 3 Shorts template {tmpl_name}"
        )
        tmpl_text = tmpl_path.read_text(encoding="utf-8")
        assert "__ctlSetTime" in tmpl_text, f"{tmpl_name} missing __ctlSetTime hook"
        if tmpl_name == "_base_short_9x16.html":
            assert "data-safe-ui" in tmpl_text, "_base_short_9x16.html missing data-safe-ui"

    explorable_dir = skill_dir / "templates" / "explorable"
    assert explorable_dir.is_dir()
    for tmpl_name in EXPECTED_V5_PHASE3_EXPLORABLE_TEMPLATES:
        tmpl_path = explorable_dir / tmpl_name
        assert tmpl_path.is_file() and tmpl_path.stat().st_size > 0, (
            f"Missing/empty Phase 3 explorable template {tmpl_name}"
        )
        tmpl_text = tmpl_path.read_text(encoding="utf-8")
        assert "__ctlMode" in tmpl_text and "__ctlWidget" in tmpl_text
        assert "data-no-overlap" in tmpl_text and "ctl-explorable-data" in tmpl_text

    motion_dir = skill_dir / "templates" / "motion"
    for tmpl_name in EXPECTED_V5_PHASE3_MOTION_TEMPLATES:
        tmpl_path = motion_dir / tmpl_name
        assert tmpl_path.is_file() and tmpl_path.stat().st_size > 0, (
            f"Missing/empty Phase 3 motion template {tmpl_name}"
        )
        assert "__ctlSetTime" in tmpl_path.read_text(encoding="utf-8")

    # Zero CJK .ttf binaries bundled in repo (use OS font fallback + glyph-tofu check instead)
    bundled_ttfs = sorted(p.name for p in (REPO_ROOT / "assets" / "fonts").glob("*.ttf"))
    assert bundled_ttfs == sorted(EXPECTED_FONTS), (
        f"Unexpected bundled .ttf fonts (zero CJK .ttf binaries allowed): {bundled_ttfs}"
    )

    # .gitignore must explicitly cover *.m4a and Phase 3 generated distribution files
    gitignore_lines = {
        line.strip() for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    }
    for required_pattern in (
        "*.m4a",
        "explorable.html",
        "explorable_preview.png",
        "youtube_feed_mockup.png",
        "packaging_qa_report.json",
        "shorts_manifest.json",
    ):
        assert required_pattern in gitignore_lines, (
            f"Missing {required_pattern!r} entry in .gitignore"
        )


def test_bundled_v6_themes_and_zero_obsidian_regression() -> None:
    """Verify exact 3 V6 ThemeManifest JSONs, photometry, and zero legacy obsidian leaks in plugin core."""
    import sys

    scripts_dir = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import schemas

    themes_dir = REPO_ROOT / "skills" / "chapter-to-lecture" / "assets" / "themes"
    assert themes_dir.is_dir()
    theme_files = sorted(p.name for p in themes_dir.glob("*.json"))
    assert theme_files == [
        "editorial_broadsheet.json",
        "engineering_vellum.json",
        "warm_chalkboard.json",
    ]
    for tf in theme_files:
        manifest = schemas.ThemeManifest.model_validate_json(
            (themes_dir / tf).read_text(encoding="utf-8")
        )
        assert manifest.theme_id == tf[:-5]
        assert manifest.postprod.enable_bloom is False

    banned_tokens = (
        "obsidian_" + "isometric_minimal",
        "OBSIDIAN_" + "ISOMETRIC_DEFAULT_PALETTE",
        "OBSIDIAN_" + "DIM_BG",
        "bas_" + "obsidian_palette_match",
        "obsidian_" + "curiosity.png",
        "#" + "06090F",
        "#" + "0D1117",
    )
    allowlisted = {
        "skills/chapter-to-lecture/scripts/ctl_tokens.py",
    }
    offenders: list[str] = []
    for root_rel in ("skills", "rules"):
        for path in sorted((REPO_ROOT / root_rel).rglob("*")):
            if not path.is_file() or path.suffix.lower() in (".png", ".woff2", ".ttf", ".wav"):
                continue
            rel = path.relative_to(REPO_ROOT).as_posix()
            if rel in allowlisted:
                continue
            text_low = path.read_text(encoding="utf-8", errors="ignore").lower()
            for tok in banned_tokens:
                if tok.lower() in text_low:
                    offenders.append(f"{rel}: {tok!r}")
    for root_doc in ("README.md", "THIRD_PARTY_NOTICES.md"):
        doc_path = REPO_ROOT / root_doc
        text_low = doc_path.read_text(encoding="utf-8", errors="ignore").lower()
        for tok in banned_tokens:
            if tok.lower() in text_low:
                offenders.append(f"{root_doc}: {tok!r}")
    assert not offenders, "Legacy obsidian regression in plugin files:\n" + "\n".join(
        offenders[:20]
    )


@pytest.mark.parametrize(
    "ignored_path",
    [
        "lectures/evals_for_ai_engineers/ch04_collaborative_eval/project.json",
        "lectures/evals_for_ai_engineers/book_memory.json",
        "lectures/evals_for_ai_engineers/voice_config.json",
        "lectures/evals_for_ai_engineers/visual_bible.json",
        "lectures/evals_for_ai_engineers/visual_bible/ref_world_campus.png",
        "lectures/evals_for_ai_engineers/visual_bible/theme_picker_sheet.png",
        "lectures/evals_for_ai_engineers/visual_bible/book_unifier.cube",
        "voice_config.json",
        "visual_bible.json",
        "visual_bible/style_contact_sheet.png",
        "visual_bible/theme_picker_sheet.png",
        "book_unifier.cube",
        "04_scenes/scene_01_team_eval_and_duplex/video_overlays.json",
        "04_scenes/scene_01_team_eval_and_duplex/sfx_events.json",
        "04_scenes/scene_01_team_eval_and_duplex/experiment_refs.json",
        "experiment_refs.json",
        "03_audio/ear_check_report.json",
        "ear_check_report.json",
        "05_output/critic_audit_report.json",
        "critic_audit_report.json",
        "05_output/critic_cp2_digest.md",
        "critic_cp2_digest.md",
        "05_output/final_sanity_report.json",
        "final_sanity_report.json",
        "04_scenes/scene_08_calibration/web_gate_c_report.json",
        "web_gate_c_report.json",
        "05_output/youtube_publish_pack.md",
        "youtube_publish_pack.md",
        "05_output/explorable.html",
        "explorable.html",
        "05_output/explorable_preview.png",
        "explorable_preview.png",
        "05_output/thumbnails/youtube_feed_mockup.png",
        "youtube_feed_mockup.png",
        "05_output/thumbnails/packaging_qa_report.json",
        "packaging_qa_report.json",
        "05_output/shorts/shorts_manifest.json",
        "shorts_manifest.json",
        "05_output/dubs/es-419/dub_es-419.m4a",
        "dub_es-419.m4a",
        "05_output/accessibility/audio_description_en.m4a",
        "audio_description_en.m4a",
        "inputs/page1.heic",
        "inputs/photo_01.jpg",
        "chapter4_scan.pdf",
        "05_output/lecture_final.mp4",
        "04_scenes/scene_01_trace23_hook/.manim_media/draft_480p15/video.mp4",
        "qa_contact_sheet.png",
        ".env",
        ".venv/bin/python",
    ],
)
def test_gitignore_blocks_private_and_generated_paths(ignored_path: str) -> None:
    proc = subprocess.run(
        ["git", "check-ignore", "-q", ignored_path],
        cwd=REPO_ROOT,
        check=False,
    )
    assert proc.returncode == 0, f".gitignore failed to ignore {ignored_path!r}"


@pytest.mark.parametrize(
    "tracked_path",
    [
        "plugin.json",
        "hooks.json",
        "pyproject.toml",
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "rules/AGENTS.md",
        "assets/logo.svg",
        "assets/fonts/cmunrm.ttf",
        "assets/fonts/Inter-Black.ttf",
        "assets/fonts/IBMPlexSans-Regular.ttf",
        "assets/fonts/SourceSerif4-Regular.ttf",
        "assets/backgrounds/warm_chalkboard_curiosity.png",
        "assets/backgrounds/engineering_vellum_curiosity.png",
        "assets/backgrounds/editorial_broadsheet_curiosity.png",
        "assets/icons/lucide_paths.json",
        "assets/icons/LICENSE-Lucide-ISC.txt",
        "assets/sfx/chime_ponder.wav",
        "skills/chapter-to-lecture/SKILL.md",
        "skills/chapter-to-lecture/references/visual_craft_and_genmedia.md",
        "skills/chapter-to-lecture/references/web_scene_api.md",
        "skills/chapter-to-lecture/references/computed_truth_lab.md",
        "skills/chapter-to-lecture/references/story_world_and_genmedia.md",
        "skills/chapter-to-lecture/references/critic_loop_guide.md",
        "skills/chapter-to-lecture/references/multiformat_distribution.md",
        "skills/chapter-to-lecture/assets/ctl_tokens.json",
        "skills/chapter-to-lecture/assets/themes/warm_chalkboard.json",
        "skills/chapter-to-lecture/assets/themes/engineering_vellum.json",
        "skills/chapter-to-lecture/assets/themes/editorial_broadsheet.json",
        "skills/chapter-to-lecture/assets/vendor/manifest.json",
        "skills/chapter-to-lecture/assets/vendor/ctl/web_lecture_kit.js",
        "skills/chapter-to-lecture/assets/vendor/d3/d3.min.js",
        "skills/chapter-to-lecture/assets/vendor/katex/katex.min.css",
        "skills/chapter-to-lecture/assets/vendor/katex/fonts/KaTeX_Main-Regular.woff2",
        "skills/chapter-to-lecture/assets/vendor/three/LICENSE.txt",
        "skills/chapter-to-lecture/templates/motion/act_stinger.html",
        "skills/chapter-to-lecture/templates/motion/animated_code_diff.html",
        "skills/chapter-to-lecture/templates/motion/youtube_endscreen_coda.html",
        "skills/chapter-to-lecture/templates/thumbnails/_thumb_base.html",
        "skills/chapter-to-lecture/templates/thumbnails/thumb_big_number_poster.html",
        "skills/chapter-to-lecture/templates/thumbnails/thumb_full_bleed_paradox.html",
        "skills/chapter-to-lecture/templates/thumbnails/thumb_magnified_anomaly.html",
        "skills/chapter-to-lecture/templates/thumbnails/thumb_split_reality.html",
        "skills/chapter-to-lecture/templates/thumbnails/youtube_feed_sheet.html",
        "skills/chapter-to-lecture/templates/shorts/_base_short_9x16.html",
        "skills/chapter-to-lecture/templates/shorts/short_plate_story.html",
        "skills/chapter-to-lecture/templates/shorts/short_math_widget.html",
        "skills/chapter-to-lecture/templates/shorts/short_workbench_clip.html",
        "skills/chapter-to-lecture/templates/explorable/_base_explorable.html",
        "skills/chapter-to-lecture/templates/web_scenes/_base_web_scene.html",
        "skills/chapter-to-lecture/templates/web_scenes/world_3d_orbit.html",
        "skills/chapter-to-lecture/templates/web_scenes/act_stinger_v2.html",
        "skills/chapter-to-lecture/templates/web_scenes/eval_harness_replay.html",
        "skills/chapter-to-lecture/templates/web_scenes/sim_playground_canvas.html",
        "skills/chapter-to-lecture/templates/web_scenes/world_map_flyin.html",
        "skills/chapter-to-lecture/templates/web_scenes/normal_relight_stage.html",
        "skills/chapter-to-lecture/scripts/visual_bible.py",
        "skills/chapter-to-lecture/scripts/genmedia_assets.py",
        "skills/chapter-to-lecture/scripts/build_tier1_assets.py",
        "skills/chapter-to-lecture/scripts/ctl_tokens.py",
        "skills/chapter-to-lecture/scripts/gemini_qa.py",
        "skills/chapter-to-lecture/scripts/lint_web_scene.py",
        "skills/chapter-to-lecture/scripts/run_experiments.py",
        "skills/chapter-to-lecture/scripts/critic_audit.py",
        "skills/chapter-to-lecture/scripts/thumbnails.py",
        "skills/chapter-to-lecture/scripts/compile_shorts.py",
        "skills/chapter-to-lecture/scripts/export_explorable.py",
        "skills/chapter-to-lecture/scripts/dub_lecture.py",
    ],
)
def test_gitignore_does_not_ignore_plugin_files(tracked_path: str) -> None:
    proc = subprocess.run(
        ["git", "check-ignore", "-q", tracked_path],
        cwd=REPO_ROOT,
        check=False,
    )
    assert proc.returncode != 0, f".gitignore erroneously ignores plugin file {tracked_path!r}"
