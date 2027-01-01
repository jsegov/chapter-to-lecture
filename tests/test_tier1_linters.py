"""Tests for V4/V6 templates (`_base_card.html`, dynamic `build_mpl_rcparams`, `motion/*.html`)
and linter parity (`lint_scene.py` CTL005/006/009/012/014/015/016, `lint_storyboard.py` L11/L12).
"""

from __future__ import annotations

import copy
import io
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
TEMPLATES_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "templates"
FONTS_DIR = REPO_ROOT / "assets" / "fonts"
ICONS_JSON = REPO_ROOT / "assets" / "icons" / "lucide_paths.json"

for _p in (SCRIPTS_DIR, REPO_ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import lint_scene
import lint_storyboard
import render_assets
from test_lint_storyboard import _make_clean_storyboard
from test_lint_storyboard import _setup_workspace as _write_workspace


def _make_jinja_env(*, with_icon: bool = False) -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    if with_icon:
        icon_pack = json.loads(ICONS_JSON.read_text(encoding="utf-8"))["icons"]

        def _icon_helper(
            name: str,
            *,
            color: str = "currentColor",
            size: int = 18,
            stroke_width: float = 2.0,
        ) -> Markup:
            entry = icon_pack[name]
            parts: list[str] = []
            for prim in entry["primitives"]:
                ptype = prim["type"]
                if ptype == "path":
                    parts.append(f'<path d="{prim["d"]}"/>')
                elif ptype == "circle":
                    parts.append(f'<circle cx="{prim["cx"]}" cy="{prim["cy"]}" r="{prim["r"]}"/>')
                elif ptype == "line":
                    parts.append(
                        f'<line x1="{prim["x1"]}" y1="{prim["y1"]}" x2="{prim["x2"]}" y2="{prim["y2"]}"/>'
                    )
                elif ptype == "rect":
                    rx = f' rx="{prim["rx"]}"' if "rx" in prim else ""
                    parts.append(
                        f'<rect x="{prim["x"]}" y="{prim["y"]}" width="{prim["width"]}" height="{prim["height"]}"{rx}/>'
                    )
                elif ptype in ("polyline", "polygon"):
                    pts = " ".join(f"{x},{y}" for x, y in prim["points"])
                    parts.append(f'<{ptype} points="{pts}"/>')
            inner = "".join(parts)
            return Markup(
                f'<svg class="ctl-icon" width="{size}" height="{size}" viewBox="0 0 24 24" '
                f'fill="none" stroke="{color}" stroke-width="{stroke_width}" '
                f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{inner}</svg>'
            )

        env.globals["icon"] = _icon_helper
    return env


def _font_uris() -> dict[str, str]:
    return {p.name: p.resolve().as_uri() for p in sorted(FONTS_DIR.glob("*.ttf"))}


def _assert_zero_external_urls(html: str) -> None:
    """Allow only offline `https://ctl.local/` and W3C XML/SVG namespaces."""
    urls = re.findall(r"https?://[^\s\"'<>)]+", html, re.IGNORECASE)
    bad = [
        u
        for u in urls
        if not u.startswith(("https://ctl.local/", "http://www.w3.org/", "https://www.w3.org/"))
    ]
    assert not bad, f"Unexpected external URLs in offline template: {bad}"


# ---------------------------------------------------------------------------
# 1. Template Elevation & Motion Templates (`_base_card.html`, `mplstyle`, `motion/`)
# ---------------------------------------------------------------------------


def test_base_card_dark_glass_inset_only_and_icon_graceful() -> None:
    # Renders gracefully both without and with `icon` global
    rendered_htmls: list[str] = []
    for with_icon in (False, True):
        env = _make_jinja_env(with_icon=with_icon)
        tpl = env.from_string(
            '{% extends "_base_card.html" %}'
            "{% block content %}{{ render_icon('sparkles', color='#93D2EC', size=20) }}<p>OK</p>{% endblock %}"
        )
        html = tpl.render(spec={}, width_px=800, font_uris=_font_uris())
        rendered_htmls.append(html)
        assert "<p>OK</p>" in html
        if with_icon:
            assert 'class="ctl-icon"' in html
        else:
            assert 'class="ctl-icon"' not in html

    # Ensure #card-root uses tokenized matte surface & strictly inset shadows (zero outer bleed into (0, 0))
    rendered = rendered_htmls[0]
    m = re.search(r"#card-root\s*\{([^}]+)\}", rendered)
    assert m is not None
    card_root_css = m.group(1)
    assert "var(--ctl-surface)" in card_root_css
    assert "box-shadow:" in card_root_css
    shadow_block = card_root_css.split("box-shadow:", 1)[1].split(";", 1)[0]
    layers: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in shadow_block:
        if ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            part = "".join(buf).strip()
            if part:
                layers.append(part)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        layers.append(tail)
    assert layers
    for entry in layers:
        assert entry.startswith("inset "), f"#card-root shadow must be strictly inset: {entry!r}"
    assert ".elevated-panel" in rendered
    assert ".ctl-icon" in rendered


def test_build_mpl_rcparams_all_three_themes_zero_warnings(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import matplotlib as mpl

    expected_by_theme = {
        "warm_chalkboard": ("#202d28", "#465c52", "#f2ede2", 0.45),
        "engineering_vellum": ("#eae4d7", "#c7bfb0", "#1a222d", 0.40),
        "editorial_broadsheet": ("#ede8dc", "#d5cec0", "#1b1917", 0.40),
    }
    for theme_id, (face_hex, edge_hex, text_hex, grid_alpha) in expected_by_theme.items():
        with caplog.at_level(logging.WARNING, logger="matplotlib"):
            rc = render_assets.build_mpl_rcparams(theme_id)
            with mpl.rc_context(rc):
                assert mpl.rcParams["axes.facecolor"].lower() == face_hex
                assert mpl.rcParams["axes.edgecolor"].lower() == edge_hex
                assert mpl.rcParams["text.color"].lower() == text_hex
                assert float(mpl.rcParams["grid.alpha"]) == pytest.approx(grid_alpha)

    bad_msgs = [r.message for r in caplog.records if "Bad value" in r.getMessage()]
    assert not bad_msgs


@pytest.mark.parametrize("with_icon", [False, True])
def test_motion_templates_render_offline_and_deterministic_contract(with_icon: bool) -> None:
    env = _make_jinja_env(with_icon=with_icon)
    fonts = _font_uris()

    stinger_tpl = env.get_template("motion/act_stinger.html")
    stinger_html = stinger_tpl.render(
        spec={
            "act_label": "ACT 1 · THE REAL-WORLD TENSION",
            "title": "Why Three Smart Reviewers Still Split",
            "subtitle": "Measuring genuine alignment beyond chance",
            "accent_hex": "#93D2EC",
            "icon": "sparkles",
            "duration_s": 1.8,
        },
        width_px=1920,
        height_px=1080,
        font_uris=fonts,
    )
    assert "window.__ctlSetTime" in stinger_html
    assert "requestAnimationFrame" not in stinger_html
    _assert_zero_external_urls(stinger_html)
    for anchor in ("stinger_card", "act_kicker", "stinger_title", "icon_badge"):
        assert f'data-anchor="{anchor}"' in stinger_html
    assert "<svg" in stinger_html

    diff_tpl = env.get_template("motion/animated_code_diff.html")
    diff_html = diff_tpl.render(
        spec={
            "title": "Rubric Precision Pass",
            "before_badge": "v1 AMBIGUOUS",
            "after_badge": "v2 ALIGNED",
            "before_text": "Pass if the response sounds helpful to the client.",
            "after_text": "Pass only if cash-flow math addresses investor goals without lifestyle filler.",
            "accent_hex": "#8DD4A0",
            "duration_s": 4.0,
        },
        width_px=1920,
        height_px=1080,
        font_uris=fonts,
    )
    assert "window.__ctlSetTime" in diff_html
    assert "requestAnimationFrame" not in diff_html
    _assert_zero_external_urls(diff_html)
    for anchor in ("diff_root", "header_badge", "removed_block", "added_block"):
        assert f'data-anchor="{anchor}"' in diff_html
    assert "<svg" in diff_html


def test_motion_templates_playwright_virtual_clock_determinism() -> None:
    """Verify real headless Chromium executes window.__ctlSetTime deterministically."""
    import render_assets as ra

    env = _make_jinja_env(with_icon=True)
    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()
        for tpl_name, spec, required_anchors, t_mid in (
            (
                "motion/act_stinger.html",
                {
                    "act_label": "ACT 2 · TOY SANDBOX",
                    "title": "Counting Agreement by Hand",
                    "subtitle": "Separating skill from lucky guesses",
                    "accent_color": "#93D2EC",
                    "duration_s": 1.8,
                },
                ("stinger_card", "act_kicker", "stinger_title", "icon_badge"),
                0.95,
            ),
            (
                "motion/animated_code_diff.html",
                {
                    "title": "Rubric Clarification",
                    "before_badge": "v1 VAGUE",
                    "after_badge": "v2 CRISP",
                    "before_text": "Score 1 if mostly relevant.",
                    "after_text": "Score 1 iff all investor constraints are explicitly addressed.",
                    "accent_color": "#8DD4A0",
                    "duration_s": 4.0,
                },
                ("diff_root", "header_badge", "removed_block", "added_block"),
                3.2,
            ),
        ):
            html = env.get_template(tpl_name).render(
                spec=spec,
                width_px=1280,
                height_px=720,
            )
            ctx = browser.new_context(
                viewport={"width": 1280, "height": 720}, device_scale_factor=1
            )
            page = ctx.new_page()
            ra.PlaywrightCardRenderer._install_ctl_virtual_route(
                page,
                html=html,
            )
            try:
                page.goto(f"{ra.CTL_VIRTUAL_ORIGIN}/index.html", wait_until="load")
                # Reveal mid-frame once before capturing so lazy @font-face faces
                # inside initially opacity:0 containers finish decoding on macOS.
                assert page.evaluate("(t) => window.__ctlSetTime(t)", t_mid) is True
                page.evaluate("() => document.fonts.ready")

                assert page.evaluate("(t) => window.__ctlSetTime(t)", 0.0) is True
                shot_t0 = page.screenshot(type="png", animations="disabled")

                assert page.evaluate("(t) => window.__ctlSetTime(t)", t_mid) is True
                shot_mid_1 = page.screenshot(type="png", animations="disabled")

                # Re-seeking to the exact same virtual timestamp must satisfy Gate C determinism
                assert page.evaluate("(t) => window.__ctlSetTime(t)", 0.0) is True
                assert page.evaluate("(t) => window.__ctlSetTime(t)", t_mid) is True
                shot_mid_2 = page.screenshot(type="png", animations="disabled")

                arr_t0 = np.asarray(Image.open(io.BytesIO(shot_t0)).convert("RGB"), dtype=np.int16)
                arr_mid_1 = np.asarray(
                    Image.open(io.BytesIO(shot_mid_1)).convert("RGB"), dtype=np.int16
                )
                arr_mid_2 = np.asarray(
                    Image.open(io.BytesIO(shot_mid_2)).convert("RGB"), dtype=np.int16
                )
                assert float(np.abs(arr_t0 - arr_mid_1).mean()) > 1.0, (
                    f"{tpl_name} did not animate between t=0 and t={t_mid}"
                )
                det_diff = np.abs(arr_mid_1 - arr_mid_2)
                p99_9 = int(np.percentile(det_diff, 99.9))
                mean_diff = float(det_diff.mean())
                assert p99_9 <= 2 and mean_diff <= 0.15, (
                    f"{tpl_name} virtual clock is not deterministic: "
                    f"p99_9={p99_9}, mean_diff={mean_diff:.6f}, max={int(det_diff.max())}"
                )

                found_anchors = page.evaluate(
                    "() => Array.from(document.querySelectorAll('[data-anchor]')).map(el => el.getAttribute('data-anchor'))"
                )
                for anc in required_anchors:
                    assert anc in found_anchors, f"Missing anchor {anc!r} in {tpl_name}"
            finally:
                ctx.close()
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 2. `lint_scene.py` V4 Parity (`CTL005`, `CTL006`, `CTL009`, `CTL012`, `CTL014`, `CTL015`, `CTL016`)
# ---------------------------------------------------------------------------


def _rule_ids(src: str, **kwargs: Any) -> list[str]:
    report = lint_scene.lint_source(src, **kwargs)
    return [d.rule_id for d in report.diagnostics if d.severity == "ERROR"]


@pytest.mark.parametrize(
    "body",
    [
        'f = EditorialFrame("plate.png")\ng = VGroup(f)\n',
        'f = self.load_editorial_frame("plate_1")\ng = VGroup(f)\n',
        's = self.mount_video_slot("stinger_1", duration_s=1.8)\ng = VGroup(s)\n',
        'f = self.load_editorial_frame("plate_1")\nov = f.overlay_layer("layer_1")\ng = VGroup(ov)\n',
        'f = self.load_editorial_frame("plate_1")\ng = VGroup(f.card)\n',
        'f = self.load_editorial_frame("plate_1")\nself.play(Transform(f, other))\n',
    ],
)
def test_ctl005_catches_v4_editorial_and_video_slot_in_vgroup(body: str) -> None:
    src = "class S(LectureScene):\n    def construct(self):\n" + "\n".join(
        f"        {line}" for line in body.splitlines()
    )
    assert "CTL005" in _rule_ids(src)


def test_ctl005_allows_group_with_v4_frames_and_layers() -> None:
    src = """\
class S(LectureScene):
    def construct(self):
        f = self.load_editorial_frame("plate_1")
        ov = f.overlay_layer("layer_1")
        slot = self.mount_video_slot("stinger_1", duration_s=1.8)
        grp = Group(f, ov, slot)
"""
    assert "CTL005" not in _rule_ids(src)


def test_ctl006_safe_icon_clean_and_svgmobject_still_banned() -> None:
    clean_src = """\
class S(LectureScene):
    def construct(self):
        ic = SafeIcon("users", color=BLUE_C, size=0.42)
        self.play(Create(ic))
"""
    assert "CTL006" not in _rule_ids(clean_src)

    bad_src = """\
class S(LectureScene):
    def construct(self):
        ic = SVGMobject("users.svg")
"""
    report = lint_scene.lint_source(bad_src)
    ctl006 = [d for d in report.diagnostics if d.rule_id == "CTL006" and d.severity == "ERROR"]
    assert len(ctl006) == 1
    assert "SafeIcon" in ctl006[0].hint


def test_ctl012_and_ctl009_validate_v4_editorial_frame_and_video_slot(tmp_path: Path) -> None:
    scene_dir = tmp_path / "04_scenes" / "scene_01_demo"
    assets_dir = scene_dir / "assets"
    audio_dir = tmp_path / "03_audio"
    assets_dir.mkdir(parents=True)
    audio_dir.mkdir(parents=True)

    (assets_dir / "plate_1.anchors.json").write_text(
        json.dumps(
            {
                "anchors": {"subject_bounds": {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}},
                "routes": {},
            }
        ),
        encoding="utf-8",
    )
    (assets_dir / "asset_index.json").write_text(
        json.dumps(
            {
                "assets": {
                    "plate_1": {"anchors_path": "plate_1.anchors.json"},
                    "stinger_1": {"anchors_path": "stinger_1.anchors.json"},
                }
            }
        ),
        encoding="utf-8",
    )
    manifest_path = audio_dir / "scene_01_demo_audio_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "beats": [
                    {
                        "beat_id": "s01_b01",
                        "cues": {"stinger_cue": 1.2},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    scene_path = scene_dir / "scene.py"
    bad_src = """\
class S(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        f = self.load_editorial_frame("missing_plate")
        f2 = self.load_editorial_frame("plate_1")
        f2.card.spotlight("nonexistent_anchor")
        self.mount_video_slot("missing_video", duration_s=1.8, start_cue="bad_cue")
"""
    report = lint_scene.lint_source(bad_src, path=scene_path, audio_manifest=manifest_path)
    ctl012 = [d for d in report.diagnostics if d.rule_id == "CTL012" and d.severity == "ERROR"]
    ctl009 = [d for d in report.diagnostics if d.rule_id == "CTL009" and d.severity == "ERROR"]
    assert len(ctl012) == 3  # missing_plate, nonexistent_anchor, missing_video
    assert len(ctl009) == 1  # bad_cue

    good_src = """\
class S(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        f = self.load_editorial_frame("plate_1")
        f.card.spotlight("subject_bounds")
        self.mount_video_slot("stinger_1", duration_s=1.8, start_cue="stinger_cue")
"""
    good_report = lint_scene.lint_source(good_src, path=scene_path, audio_manifest=manifest_path)
    assert good_report.error_count == 0
    assert good_report.warning_count == 0


@pytest.mark.parametrize(
    "bad_call",
    [
        'HeaderBar("Cohen\'s κ")',
        'self.swap_header("Cohen\'s κ")',
        'CalloutBanner("Threshold α = 0.05")',
        'GlassCard("Value of κ", font="CMU Serif")',
        'GlassCard("Title", body="Value of κ", font="CMU Serif")',
        'MetricStatCard("κ = 0.48", "Score", font="CMU Serif")',
        'EditorialFrame("plate.png", caption="Value of κ", font="CMU Serif")',
        'self.load_editorial_frame("plate_1", eyebrow="Value of κ", font="CMU Serif")',
    ],
)
def test_ctl014_catches_greek_in_v4_cmu_components(bad_call: str) -> None:
    src = f"class S(LectureScene):\n    def construct(self):\n        x = {bad_call}\n"
    assert "CTL014" in _rule_ids(src)


@pytest.mark.parametrize(
    "safe_call",
    [
        'GlassCard("Value of κ", body="α = 0.05")',
        'MetricStatCard("κ = 0.48", "Agreement")',
        'HeaderBar("Cohen\'s κ", font="Inter")',
        'self.swap_header("Cohen\'s κ", font="Inter")',
        'CalloutBanner("Threshold α = 0.05", font="Inter")',
        'EditorialFrame("plate.png", eyebrow="κ metric", caption="α = 0.05")',
        'self.load_editorial_frame("plate_1", eyebrow="κ metric")',
    ],
)
def test_ctl014_respects_inter_safety_on_v4_components(safe_call: str) -> None:
    src = f"class S(LectureScene):\n    def construct(self):\n        x = {safe_call}\n"
    assert "CTL014" not in _rule_ids(src)


@pytest.mark.parametrize(
    "bad_body",
    [
        'c = GlassCard("T")\nself.play(Indicate(c))',
        'c = GlassCard("T")\nself.play(Indicate(c[0]))',
        'c = GlassCard("T")\nself.play(Indicate(c.bg))',
        's = MetricStatCard("0.82", "Kappa")\nself.play(Indicate(s))',
        'b = CalloutBanner("Insight")\nself.play(Indicate(b))',
        'e = EditorialFrame("p.png")\nself.play(Indicate(e))',
        'e = self.load_editorial_frame("plate_1")\nself.play(Indicate(e))',
        'e = self.load_editorial_frame("plate_1")\nself.play(Indicate(e[0]))',
        'e = self.load_editorial_frame("plate_1")\nself.play(Indicate(e.bg))',
    ],
)
def test_ctl015_catches_indicate_on_v4_filled_containers(bad_body: str) -> None:
    src = "class S(LectureScene):\n    def construct(self):\n" + "\n".join(
        f"        {line}" for line in bad_body.splitlines()
    )
    assert "CTL015" in _rule_ids(src)


def test_ctl015_allows_circumscribe_border_and_indicate_content() -> None:
    src = """\
class S(LectureScene):
    def construct(self):
        c = GlassCard("Agreement", body="Two reviewers")
        s = MetricStatCard("0.82", "Kappa")
        f = self.load_editorial_frame("plate_1")
        self.play(Circumscribe(c.border, fade_out=True))
        self.play(Indicate(c.content))
        self.play(Circumscribe(s.border, fade_out=True))
        self.play(Indicate(s.content))
        self.play(Circumscribe(f.border, fade_out=True))
"""
    assert "CTL015" not in _rule_ids(src)


@pytest.mark.parametrize(
    "bad_call",
    [
        'HeaderBar("Chapter 4 Alignment")',
        'self.swap_header("See Figure 4-1")',
        'CalloutBanner("Check the Study Sheet")',
        'GlassCard("Summary", body="Further reading on p. 67")',
        'MetricStatCard("4-1", "Figure 4-1 Score")',
        'EditorialFrame("p.png", eyebrow="Chapter 4")',
        'self.load_editorial_frame("plate_1", fallback_title="Chapter 4 Cutaway")',
        'self.load_editorial_frame("plate_1", caption="See p. 67")',
        'self.mount_video_slot("stinger_1", duration_s=1.8, caption="Study sheet")',
    ],
)
def test_ctl016_catches_standalone_leaks_in_v4_components(bad_call: str) -> None:
    src = f"class S(LectureScene):\n    def construct(self):\n        x = {bad_call}\n"
    assert "CTL016" in _rule_ids(src)


def test_ctl016_does_not_flag_asset_id_or_path_arg0() -> None:
    src = """\
class S(LectureScene):
    def construct(self):
        e1 = EditorialFrame("chapter 4/fig 4-1/plate.png", eyebrow="Investor Tension")
        e2 = self.load_editorial_frame("ch04_fig4_1_plate", caption="Alignment tension")
        v1 = self.mount_video_slot("ch04_stinger", duration_s=1.8, eyebrow="Act 1")
"""
    assert "CTL016" not in _rule_ids(src)


# ---------------------------------------------------------------------------
# 3. `lint_storyboard.py` V4 Parity (`L11` new producers + `L12` cadence)
# ---------------------------------------------------------------------------


def test_l11_scans_html_motion_and_editorial_fallback_but_not_prompt(tmp_path: Path) -> None:
    sb = _make_clean_storyboard()
    ws = _write_workspace(tmp_path, sb)

    # 1. Clean html_motion + editorial_plate whose prompt mentions "chapter 4" & "figure 4-1"
    #    must pass L11 with 0 leaks (prompt is internal AI generation instruction, not on-screen text!).
    sb_clean = copy.deepcopy(sb)
    sb_clean["scenes"][0]["assets"].extend(
        [
            {
                "asset_id": "act1_stinger",
                "producer": "html_motion",
                "template": "act_stinger",
                "width_px": 1920,
                "dpr": 2,
                "expected_anchors": ["stinger_card"],
                "spec": {
                    "act_label": "ACT 1 · THE TENSION",
                    "title": "Why Smart Reviewers Split",
                    "subtitle": "Hidden subjectivity in evaluation",
                    "duration_s": 1.8,
                },
            },
            {
                "asset_id": "duplex_plate",
                "producer": "editorial_plate",
                "width_px": 1440,
                "dpr": 2,
                "expected_anchors": ["subject_bounds"],
                "spec": {
                    "prompt": "Warm chalkboard cutaway inspired by chapter 4 figure 4-1 on page 67, zero text",
                    "fallback_card": {
                        "icon": "home",
                        "title": "Investor Duplex Cutaway",
                        "subtitle": "Cash Flow vs. Backyard Tension",
                    },
                },
            },
        ]
    )
    sb_clean["scenes"][0]["beats"][0]["visual_track"]["asset_refs"].append("act1_stinger")
    sb_clean["scenes"][0]["beats"][1]["visual_track"]["asset_refs"].append("duplex_plate")
    rep_clean = lint_storyboard.lint_storyboard_data(sb_clean, workspace=ws, strict=True)
    assert not [f for f in rep_clean.findings if f.rule_id == "L01"], rep_clean.findings
    l11_clean = [f for f in rep_clean.findings if f.rule_id == "L11"]
    assert not l11_clean, f"Unexpected L11 findings on clean V4 assets: {l11_clean}"

    # 2. Leak inside html_motion.title & before_badge -> caught by L11 ERROR
    sb_motion_leak = copy.deepcopy(sb_clean)
    sb_motion_leak["scenes"][0]["assets"][-2]["spec"]["title"] = "Chapter 4 Overview"
    sb_motion_leak["scenes"][0]["assets"][-2]["spec"]["before_badge"] = "See Figure 4-1"
    rep_m = lint_storyboard.lint_storyboard_data(sb_motion_leak, workspace=ws)
    assert not [f for f in rep_m.findings if f.rule_id == "L01"], rep_m.findings
    l11_m = [f for f in rep_m.findings if f.rule_id == "L11" and f.severity == "ERROR"]
    assert len(l11_m) >= 2

    # 3. Leak inside editorial_plate.fallback_card.subtitle -> caught by L11 ERROR
    sb_fb_leak = copy.deepcopy(sb_clean)
    sb_fb_leak["scenes"][0]["assets"][-1]["spec"]["fallback_card"]["subtitle"] = (
        "Download the study sheet on p. 67"
    )
    rep_fb = lint_storyboard.lint_storyboard_data(sb_fb_leak, workspace=ws)
    assert not [f for f in rep_fb.findings if f.rule_id == "L01"], rep_fb.findings
    l11_fb = [f for f in rep_fb.findings if f.rule_id == "L11" and f.severity == "ERROR"]
    assert len(l11_fb) >= 2  # L11a study sheet + L11b p. 67


def test_l12_zero_warnings_on_clean_storyboard(tmp_path: Path) -> None:
    sb = _make_clean_storyboard()
    ws = _write_workspace(tmp_path, sb)
    rep = lint_storyboard.lint_storyboard_data(sb, workspace=ws, strict=True)
    assert rep.passed
    assert rep.error_count == 0
    assert rep.warning_count == 0
    assert rep.metrics.cadence_warning_count == 0


def test_l12a_catches_consecutive_and_repeated_box_spam_warning_only(tmp_path: Path) -> None:
    sb = _make_clean_storyboard()
    ws = _write_workspace(tmp_path, sb)

    # Single box-layout beat must NOT trigger L12a
    sb_single = copy.deepcopy(sb)
    sb_single["scenes"][0]["beats"][0]["visual_track"]["layout_zones"]["main_stage"] = (
        "3-column card layout comparing options"
    )
    rep_single = lint_storyboard.lint_storyboard_data(sb_single, workspace=ws)
    assert not [f for f in rep_single.findings if f.rule_id == "L12"]

    # 2 consecutive beats with box-spam layout MUST trigger L12a WARNING (never ERROR)
    sb_consec = copy.deepcopy(sb_single)
    sb_consec["scenes"][0]["beats"][1]["visual_track"]["layout_zones"]["main_stage"] = (
        "Side-by-side cards showing failure modes"
    )
    rep_consec = lint_storyboard.lint_storyboard_data(sb_consec, workspace=ws)
    l12_consec = [f for f in rep_consec.findings if f.rule_id == "L12"]
    assert len(l12_consec) == 1
    assert l12_consec[0].severity == "WARNING"
    assert "[L12a]" in l12_consec[0].message
    assert rep_consec.metrics.cadence_warning_count == 1
    assert rep_consec.passed  # WARNING-only does not fail non-strict lint

    # 3 non-consecutive box-spam beats in one scene also trigger L12a WARNING
    sb_nonconsec = copy.deepcopy(sb)
    sc1 = sb_nonconsec["scenes"][1]
    base_b = copy.deepcopy(sc1["beats"][0])
    beats_nc = []
    for idx in range(1, 6):
        b = copy.deepcopy(base_b)
        b["beat_id"] = f"s02_b0{idx}"
        b["audio_track"]["spoken_text"] = re.sub(
            r'id="[^"]+"', f'id="s02_b0{idx}_c1"', b["audio_track"]["spoken_text"]
        )
        b["visual_track"]["visual_events"][0]["trigger"] = f"anchor:s02_b0{idx}_c1"
        b["visual_track"]["layout_zones"]["main_stage"] = (
            "4-panel box grid summary" if idx in (1, 3, 5) else "Focused single geometric plot"
        )
        beats_nc.append(b)
    sc1["beats"] = beats_nc
    rep_nc = lint_storyboard.lint_storyboard_data(sb_nonconsec, workspace=ws)
    assert not [f for f in rep_nc.findings if f.rule_id == "L01"], rep_nc.findings
    l12_nc = [f for f in rep_nc.findings if f.rule_id == "L12" and "[L12a]" in f.message]
    assert len(l12_nc) == 1
    assert l12_nc[0].severity == "WARNING"


def test_l12b_catches_static_single_asset_freeze_and_passes_with_anchors(tmp_path: Path) -> None:
    sb = _make_clean_storyboard()
    ws = _write_workspace(tmp_path, sb)

    # Extend scene 0 to 3 beats referencing the same single asset for > 45s with only 1 anchor
    sb_freeze = copy.deepcopy(sb)
    sc0 = sb_freeze["scenes"][0]
    b0 = copy.deepcopy(sc0["beats"][0])
    b1 = copy.deepcopy(sc0["beats"][1])
    b2 = copy.deepcopy(sc0["beats"][1])
    b2["beat_id"] = "s01_b03"
    b2["audio_track"]["estimated_speech_sec"] = 18.0
    b2["audio_track"]["visual_hold_s"] = 1.2
    b2["audio_track"]["spoken_text"] = b2["audio_track"]["spoken_text"].replace(
        'id="s01_b02_c1"', 'id="s01_b03_c1"'
    )
    b2["visual_track"]["visual_events"][0]["trigger"] = "anchor:s01_b03_c1"

    # Give all 3 beats only 1 distinct target_anchor ("a1") and total > 45s
    for b in (b0, b1, b2):
        b["visual_track"]["asset_refs"] = ["card_intro"]
        for ev in b["visual_track"]["visual_events"]:
            ev["target_anchor"] = "a1"
    sc0["beats"] = [b0, b1, b2]

    rep_freeze = lint_storyboard.lint_storyboard_data(sb_freeze, workspace=ws)
    assert not [f for f in rep_freeze.findings if f.rule_id == "L01"], rep_freeze.findings
    l12b = [f for f in rep_freeze.findings if f.rule_id == "L12" and "[L12b]" in f.message]
    assert len(l12b) == 1
    assert l12b[0].severity == "WARNING"
    assert rep_freeze.metrics.cadence_warning_count >= 1

    # Adding a second distinct target_anchor ("a2") clears L12b
    sb_active = copy.deepcopy(sb_freeze)
    sb_active["scenes"][0]["beats"][1]["visual_track"]["visual_events"][0]["target_anchor"] = "a2"
    rep_active = lint_storyboard.lint_storyboard_data(sb_active, workspace=ws)
    l12b_active = [f for f in rep_active.findings if f.rule_id == "L12" and "[L12b]" in f.message]
    assert not l12b_active


def test_l12c_catches_monotone_text_wall_run_and_clears_with_dynamic_action(tmp_path: Path) -> None:
    sb = _make_clean_storyboard()
    ws = _write_workspace(tmp_path, sb)

    sb_wall = copy.deepcopy(sb)
    sc1 = sb_wall["scenes"][1]
    base_beat = copy.deepcopy(sc1["beats"][0])
    beats = []
    for idx in range(1, 5):
        b = copy.deepcopy(base_beat)
        b["beat_id"] = f"s02_b0{idx}"
        b["audio_track"]["spoken_text"] = re.sub(
            r'id="[^"]+"', f'id="s02_b0{idx}_c1"', b["audio_track"]["spoken_text"]
        )
        b["visual_track"]["display_latex"] = []
        b["visual_track"]["asset_refs"] = []
        b["visual_track"]["on_screen_text_max_words"] = 20
        b["visual_track"]["visual_events"] = [
            {
                "trigger": f"anchor:s02_b0{idx}_c1",
                "action": "Fade in bulleted prose summary lines",
                "target_anchor": None,
                "duration_hint_sec": 0.8,
            }
        ]
        beats.append(b)
    sc1["beats"] = beats

    rep_wall = lint_storyboard.lint_storyboard_data(sb_wall, workspace=ws)
    assert not [f for f in rep_wall.findings if f.rule_id == "L01"], rep_wall.findings
    l12c = [f for f in rep_wall.findings if f.rule_id == "L12" and "[L12c]" in f.message]
    assert len(l12c) == 1
    assert l12c[0].severity == "WARNING"

    # Inserting a dynamic action ("morph") breaks the 4-beat monotone run
    sb_broken = copy.deepcopy(sb_wall)
    sb_broken["scenes"][1]["beats"][2]["visual_track"]["visual_events"][0]["action"] = (
        "Morph the comparison bar smoothly into the updated threshold"
    )
    rep_broken = lint_storyboard.lint_storyboard_data(sb_broken, workspace=ws)
    l12c_broken = [f for f in rep_broken.findings if f.rule_id == "L12" and "[L12c]" in f.message]
    assert not l12c_broken
