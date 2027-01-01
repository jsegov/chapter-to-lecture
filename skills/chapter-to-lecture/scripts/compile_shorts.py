"""Milestone 3B: Full-Bleed 9:16 YouTube Shorts Compiler (`compile_shorts.py`).

Re-layouts 2-3 self-contained 35-60s vertical `1080x1920 @ 30fps CFR bt709`
teaching Shorts directly from `director_storyboard.json`, `ReconciledTimeline` /
`SceneAudioManifest` word timings, `transparent_rgba=True` NB3 plates (with
automatic 64px elliptical radial-alpha feathering for legacy opaque plates),
verbatim `book_unifier.cube` LUT grading, dual-mode `WebScene` widgets, and
clean `lyria-4` / `sfx_bus_48k.wav` stems mastered via `assemble.mix_pre_master()`
+ `assemble.run_two_pass_loudnorm()` (`-14.0 LUFS`, `<= -1.0 dBTP`).

Enforces two automated visual/layout QA gates:
  - `SHORT_SAFE_BOX`: Every `[data-safe-ui]` element across every 1.0s sample &
    word-cue timestamp stays strictly inside `x: 48..888, y: 288..1248` with
    zero overflow and zero pairwise overlap.
  - `SHORT_ART_COVERAGE`: Samples pre-scrim luminance/chroma variance outside
    the `840x960` safe box (top 288px, right 192px, bottom 672px) and rejects
    fixtures collapsing to `> 50%` flat blank black dead-void.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import jinja2
import numpy as np
from PIL import Image, ImageDraw
from pydantic import Field

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import assemble
import ctl_tokens
import gemini_qa
import render_assets
import render_scene
import run_experiments
import schemas
import tts_align

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Locked 9:16 Geometry, Timing & Calibration Constants
# ---------------------------------------------------------------------------

SHORT_WIDTH_PX = 1080
SHORT_HEIGHT_PX = 1920
SHORT_FPS = 30
SHORT_SAMPLES_PER_FRAME = assemble.MASTER_SAMPLE_RATE // SHORT_FPS  # 1600 @ 48 kHz

# Locked UI-Clear Safe Box: x ∈ [48, 888] (840px), y ∈ [288, 1248] (960px)
SAFE_BOX_LEFT = 48
SAFE_BOX_RIGHT = 888
SAFE_BOX_TOP = 288
SAFE_BOX_BOTTOM = 1248
SAFE_BOX_WIDTH = SAFE_BOX_RIGHT - SAFE_BOX_LEFT  # 840
SAFE_BOX_HEIGHT = SAFE_BOX_BOTTOM - SAFE_BOX_TOP  # 960

TOP_DEAD_ZONE_H = 288
RIGHT_DEAD_ZONE_W = 192
BOTTOM_DEAD_ZONE_H = 672

DEFAULT_MIN_DURATION_S = 35.0
DEFAULT_MAX_DURATION_S = 60.0
DEFAULT_MAX_SHORTS = 3
DEFAULT_FEATHER_PX = 64
ACROSSFADE_FALLBACK_S = 2.5

# Gate 2 Hook 7.4 calibrated shortlist cutoff (2.80 / 4.0)
VLM_HOOK_STRENGTH_CUTOFF = 0.70

# Gate 1/2 RAM cap: cap Playwright workers to 2 on <= 8 GiB hosts
LOW_RAM_THRESHOLD_BYTES = 8 * 1024 * 1024 * 1024
LOW_RAM_MAX_WORKERS = 2

SHORT_TEMPLATES: tuple[str, ...] = (
    "short_plate_story",
    "short_math_widget",
    "short_workbench_clip",
)

# Strictly banned YouTube Shorts hashtag spam patterns
_BANNED_SHORTS_SPAM_RE = re.compile(
    r"^#?(?:youtube)?shorts?$",
    re.IGNORECASE,
)

SHORTS_MARKER = "<!-- CTL_SPEC3_SHORTS_LINKS -->"
SHORTS_BLOCK_START = "<!-- CTL_SPEC3_SHORTS_LINKS_START -->"
SHORTS_BLOCK_END = "<!-- CTL_SPEC3_SHORTS_LINKS_END -->"

_SPAN_RE = re.compile(r"^(s[0-9]{2}_b[0-9]{2})(?::(s[0-9]{2}_b[0-9]{2}))?$")


class ShortsCompileError(RuntimeError):
    """Base error for 9:16 YouTube Shorts compilation and QA gates."""


class ShortsQAGateError(ShortsCompileError):
    """Raised when ``SHORT_SAFE_BOX`` or ``SHORT_ART_COVERAGE`` fails."""


# ---------------------------------------------------------------------------
# Strictly Additive Manifest Schemas (Seam A)
# ---------------------------------------------------------------------------


class ShortBeatSpan(schemas.StrictModel):
    """Discovered or explicitly selected contiguous beat span for one 9:16 Short."""

    scene_id: str
    beat_ids: list[str] = Field(..., min_length=1)
    start_s: float = Field(..., ge=0.0)
    end_s: float = Field(..., gt=0.0)
    duration_s: float = Field(..., gt=0.0)
    scene_global_start_s: float = Field(0.0, ge=0.0)
    act: str = "act3_visual_discovery"
    score: float = 0.0
    template: Literal["short_plate_story", "short_math_widget", "short_workbench_clip"] = (
        "short_plate_story"
    )
    slug: str
    hook_title: str
    kicker: str = "VISUAL INSIGHT"
    short_clip_eligible: bool = False
    vlm_hook_strength: float | None = None
    chapter_title: str = ""
    chapter_timestamp_s: int = Field(0, ge=0)


class ShortArtifactRecord(schemas.StrictModel):
    """Per-Short compiled output record stored in ``05_output/shorts/shorts_manifest.json``."""

    short_index: int = Field(..., ge=1)
    slug: str
    template: Literal["short_plate_story", "short_math_widget", "short_workbench_clip"]
    scene_id: str
    beat_ids: list[str]
    duration_s: float = Field(..., gt=0.0)
    mp4_path: str
    vtt_path: str
    safezone_qa_png: str
    title: str
    tags: list[str] = Field(default_factory=list)
    safe_box_qa: dict[str, Any] = Field(default_factory=dict)
    art_coverage_qa: dict[str, Any] = Field(default_factory=dict)
    loudness: dict[str, Any] = Field(default_factory=dict)
    probe: dict[str, Any] = Field(default_factory=dict)
    hook_tts_used: bool = False
    music_strategy: str = "none"
    plate_feathered: bool = False
    lut_applied: bool = False
    chapter_title: str = ""
    chapter_timestamp_s: int = Field(0, ge=0)


class ShortsManifest(schemas.StrictModel):
    """Top-level manifest written to ``05_output/shorts/shorts_manifest.json``."""

    schema_version: Literal["1.0"] = "1.0"
    workspace: str
    shorts: list[ShortArtifactRecord] = Field(default_factory=list)
    upload_notes_path: str
    publish_pack_updated: bool = False
    created_at: datetime


# ---------------------------------------------------------------------------
# Host RAM & Template Resolution Helpers
# ---------------------------------------------------------------------------


def detect_host_ram_bytes() -> int | None:
    """Best-effort detection of total physical host RAM in bytes."""
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        return int(parts[1]) * 1024
        except OSError:
            pass
    if hasattr(os, "sysconf"):
        try:
            pages = int(os.sysconf("SC_PHYS_PAGES"))
            page_size = int(os.sysconf("SC_PAGE_SIZE"))
            if pages > 0 and page_size > 0:
                return pages * page_size
        except (OSError, ValueError):
            pass
    return None


def choose_short_worker_count(
    requested_workers: int | None = None,
    *,
    host_ram_bytes: int | None = None,
) -> int:
    """Cap Playwright ``web_scene_workers`` at 2 on ``<= 8 GiB`` RAM hosts (Gate 1/2)."""
    ram = host_ram_bytes if host_ram_bytes is not None else detect_host_ram_bytes()
    cap = (
        LOW_RAM_MAX_WORKERS
        if (ram is not None and ram <= LOW_RAM_THRESHOLD_BYTES)
        else render_assets.DEFAULT_WEB_SCENE_WORKERS
    )
    if requested_workers is None:
        return max(1, min(cap, 2 if ram is None else cap))
    return max(1, min(int(requested_workers), cap))


def resolve_shorts_templates_dir(plugin_root: Path | None = None) -> Path:
    root = (
        plugin_root.expanduser().resolve()
        if plugin_root is not None
        else Path(__file__).resolve().parents[3]
    )
    return root / "skills" / "chapter-to-lecture" / "templates" / "shorts"


def _coerce_shorts_theme(
    theme: Any | None = None,
    *,
    workspace: Path | str | None = None,
) -> dict[str, Any]:
    """Resolve active V6 ``ThemeManifest`` dict for 9:16 Short compilation and QA."""
    plugin_root = Path(__file__).resolve().parents[3]
    if theme is not None:
        if isinstance(theme, str):
            return ctl_tokens.load_theme_dict(theme, plugin_root=plugin_root)
        if hasattr(theme, "model_dump"):
            return dict(theme.model_dump(mode="json"))
        if isinstance(theme, Mapping) and "surfaces" in theme and "accents" in theme:
            return dict(theme)
    return ctl_tokens.resolve_theme_dict(workspace, plugin_root=plugin_root)


def compile_short_template(
    template_name: str,
    spec: Mapping[str, Any],
    *,
    width_px: int = SHORT_WIDTH_PX,
    height_px: int = SHORT_HEIGHT_PX,
    templates_dir: Path | None = None,
    workspace_dir: Path | None = None,
    theme: Any | None = None,
    tokens: Mapping[str, Any] | None = None,
) -> str:
    """Render one of the 9:16 Jinja2 Short templates into standalone themed HTML."""
    tpl_dir = templates_dir or resolve_shorts_templates_dir()
    file_name = template_name if template_name.endswith(".html") else f"{template_name}.html"
    if not (tpl_dir / file_name).is_file():
        raise ShortsCompileError(f"Short template not found: {tpl_dir / file_name}")
    resolved_theme = _coerce_shorts_theme(theme, workspace=workspace_dir)
    resolved_tokens = (
        dict(tokens) if tokens is not None else ctl_tokens.compile_tokens_dict(resolved_theme)
    )
    tokens_css = ctl_tokens.render_css_variables(resolved_tokens)
    plate_blend_mode = "multiply" if str(resolved_theme["polarity"]) == "light_paper" else "normal"
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(tpl_dir)),
        autoescape=jinja2.select_autoescape(["html", "xml"]),
    )
    tpl = env.get_template(file_name)
    return tpl.render(
        spec=dict(spec),
        width_px=int(width_px),
        height_px=int(height_px),
        theme=resolved_theme,
        tokens=resolved_tokens,
        tokens_css=tokens_css,
        plate_blend_mode=plate_blend_mode,
    )


def _slugify(text: str, max_len: int = 36) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned:
        return "short_clip"
    return cleaned[:max_len].strip("_") or "short_clip"


def _run_cmd(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip()[-2000:]
        raise ShortsCompileError(
            f"Command failed (exit {proc.returncode}): {' '.join(cmd[:10])} ...\n{tail}"
        )
    return proc


# ---------------------------------------------------------------------------
# Karaoke Word Grouping & Sidecar VTT
# ---------------------------------------------------------------------------


def _is_cjk_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x3040 <= cp <= 0x30FF
        or 0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0xAC00 <= cp <= 0xD7AF
        or 0xF900 <= cp <= 0xFAFF
    )


def _is_cjk_text(text: str) -> bool:
    non_ws = [c for c in text if not c.isspace()]
    if not non_ws:
        return False
    cjk_count = sum(1 for c in non_ws if _is_cjk_char(c))
    return (cjk_count / len(non_ws)) >= 0.35


def _line_display_units(words: Sequence[str], *, cjk_mode: bool) -> float:
    if not words:
        return 0.0
    if not cjk_mode:
        return float(len(" ".join(words)))
    joined = "".join(words)
    return sum(1.0 if _is_cjk_char(ch) else 0.5 for ch in joined)


def build_karaoke_cues(
    words: Sequence[Mapping[str, Any]],
    *,
    max_words_per_cue: int = 4,
    max_latin_chars: int = 18,
    max_cjk_chars: int = 10,
    max_lines: int = 2,
) -> list[dict[str, Any]]:
    """Group word timings into 2-4 word burned karaoke cues (<=18 Latin or <=10 CJK chars/line)."""
    norm: list[dict[str, Any]] = []
    for item in words:
        raw_txt = str(item.get("text") if "text" in item else item.get("word") or "").strip()
        if not raw_txt:
            continue
        start_s = max(0.0, float(item.get("start_s", 0.0)))
        end_s = max(start_s + 0.04, float(item.get("end_s", start_s + 0.25)))
        norm.append({"text": raw_txt, "start_s": round(start_s, 4), "end_s": round(end_s, 4)})

    if not norm:
        return []

    sample_text = "".join(w["text"] for w in norm[:40])
    cjk_mode = _is_cjk_text(sample_text)
    max_line_units = float(max_cjk_chars if cjk_mode else max_latin_chars)

    def _fit_lines(chunk: Sequence[dict[str, Any]]) -> list[list[dict[str, Any]]] | None:
        texts = [w["text"] for w in chunk]
        if _line_display_units(texts, cjk_mode=cjk_mode) <= max_line_units:
            return [list(chunk)]
        if max_lines < 2 or len(chunk) < 2:
            return None
        best_split: int | None = None
        best_balance = float("inf")
        for split_idx in range(1, len(chunk)):
            u1 = _line_display_units(texts[:split_idx], cjk_mode=cjk_mode)
            u2 = _line_display_units(texts[split_idx:], cjk_mode=cjk_mode)
            if u1 <= max_line_units and u2 <= max_line_units:
                bal = abs(u1 - u2)
                if bal < best_balance:
                    best_balance = bal
                    best_split = split_idx
        if best_split is None:
            return None
        return [list(chunk[:best_split]), list(chunk[best_split:])]

    cues: list[dict[str, Any]] = []
    buf: list[dict[str, Any]] = []

    def _flush(items: list[dict[str, Any]]) -> None:
        if not items:
            return
        fitted = _fit_lines(items)
        if fitted is None:
            # Force-split single oversized word cleanly so it never overflows
            if len(items) == 1:
                w0 = dict(items[0])
                cap_n = max_cjk_chars if cjk_mode else max_latin_chars
                if len(w0["text"]) > cap_n:
                    w0["text"] = w0["text"][:cap_n]
                fitted = [[w0]]
            else:
                mid = max(1, len(items) // 2)
                _flush(items[:mid])
                _flush(items[mid:])
                return
        cues.append(
            {
                "index": len(cues) + 1,
                "start_s": round(float(items[0]["start_s"]), 4),
                "end_s": round(float(items[-1]["end_s"]), 4),
                "lines": fitted,
                "text": "\n".join(
                    (
                        "".join(w["text"] for w in ln)
                        if cjk_mode
                        else " ".join(w["text"] for w in ln)
                    )
                    for ln in fitted
                ),
            }
        )

    for w in norm:
        if not buf:
            buf = [w]
            continue
        gap = w["start_s"] - buf[-1]["end_s"]
        cand = buf + [w]
        prev_punct = buf[-1]["text"][-1] in ".?!;。？！"
        if (
            len(cand) > max_words_per_cue
            or gap >= 0.45
            or (prev_punct and len(buf) >= 2)
            or _fit_lines(cand) is None
        ):
            _flush(buf)
            buf = [w]
        else:
            buf = cand

    _flush(buf)

    # Guarantee monotonic non-overlapping cue intervals
    for i in range(len(cues)):
        if i > 0 and cues[i]["start_s"] < cues[i - 1]["end_s"]:
            cues[i]["start_s"] = cues[i - 1]["end_s"]
        if cues[i]["end_s"] <= cues[i]["start_s"]:
            cues[i]["end_s"] = round(cues[i]["start_s"] + 0.08, 4)

    return cues


def _format_vtt_ts(seconds: float) -> str:
    ms_total = max(0, round(seconds * 1000))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1_000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d}.{ms:03d}"


def write_short_vtt(karaoke_cues: Sequence[Mapping[str, Any]], out_vtt: Path) -> Path:
    """Write clean sidecar WebVTT captions matching the Short's burned karaoke cues."""
    out_vtt.parent.mkdir(parents=True, exist_ok=True)
    blocks: list[str] = ["WEBVTT", ""]
    for cue in karaoke_cues:
        start_s = float(cue["start_s"])
        end_s = float(cue["end_s"])
        body = str(cue.get("text") or "").strip()
        if not body:
            continue
        blocks.append(f"{_format_vtt_ts(start_s)} --> {_format_vtt_ts(end_s)}\n{body}\n")
    content = "\n".join(blocks)
    if not content.endswith("\n"):
        content += "\n"
    out_vtt.write_text(content, encoding="utf-8", newline="\n")
    return out_vtt


# ---------------------------------------------------------------------------
# Plate Alpha Hygiene (RGBA Preferred + 64px Elliptical Radial-Alpha Feather)
# ---------------------------------------------------------------------------


def is_transparent_rgba_plate(image_path: Path) -> bool:
    """Return True iff ``image_path`` is RGBA with transparent corner border pixels."""
    if not image_path.is_file():
        return False
    with Image.open(image_path) as im:
        if im.mode != "RGBA":
            return False
        w, h = im.size
        if w < 4 or h < 4:
            return False
        corners = [
            im.getpixel((0, 0))[3],
            im.getpixel((w - 1, 0))[3],
            im.getpixel((0, h - 1))[3],
            im.getpixel((w - 1, h - 1))[3],
        ]
        return max(corners) <= 10


def feather_opaque_plate_elliptical(
    src_path: Path,
    out_png: Path,
    *,
    feather_px: int = DEFAULT_FEATHER_PX,
) -> dict[str, Any]:
    """Ensure a plate composites seamlessly onto 9:16 themed art with zero rectangular seam.

    - If ``src_path`` already has ``transparent_rgba=True`` (transparent RGBA corners),
      copies/saves as RGBA untouched (`feathered=False`).
    - If ``src_path`` is an opaque RGB/RGBA plate (e.g. legacy 4:3 plate), applies a
      smooth ``feather_px`` (default 64px) elliptical radial-alpha feather mask using
      pure Pillow + NumPy (zero scipy!).
    """
    if not src_path.is_file():
        raise FileNotFoundError(f"Plate image not found: {src_path}")
    out_png.parent.mkdir(parents=True, exist_ok=True)

    if is_transparent_rgba_plate(src_path):
        with Image.open(src_path) as im:
            im.convert("RGBA").save(out_png, format="PNG")
            w, h = im.size
        return {
            "source_path": str(src_path),
            "out_path": str(out_png),
            "width": w,
            "height": h,
            "transparent_rgba": True,
            "feathered": False,
            "feather_px": 0,
        }

    with Image.open(src_path) as im:
        rgba = im.convert("RGBA")
        arr = np.asarray(rgba, dtype=np.uint8).copy()

    h, w = arr.shape[:2]
    eff_feather = max(2, min(int(feather_px), max(2, min(w, h) // 2 - 1)))

    # Compute normalized radial distance on inner and outer inscribed ellipses
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx = (w - 1) * 0.5
    cy = (h - 1) * 0.5
    rx_out = max(1.0, w * 0.5)
    ry_out = max(1.0, h * 0.5)
    rx_in = max(1.0, rx_out - float(eff_feather))
    ry_in = max(1.0, ry_out - float(eff_feather))

    dx = xx - cx
    dy = yy - cy
    d_out = np.sqrt((dx / rx_out) ** 2 + (dy / ry_out) ** 2)
    d_in = np.sqrt((dx / rx_in) ** 2 + (dy / ry_in) ** 2)

    # Smooth cosine falloff across [d_in == 1.0 -> alpha=1] to [d_out == 1.0 -> alpha=0]
    alpha_mask = np.ones((h, w), dtype=np.float32)
    outside = d_out >= 1.0
    alpha_mask[outside] = 0.0

    band = (d_in > 1.0) & (~outside)
    if np.any(band):
        # Fractional radial interpolation along ray from inner ellipse to outer ellipse:
        # t_ray = (d_in - 1) / ((d_in / d_out) - 1) in [0, 1]
        denom = np.maximum((d_in[band] / np.maximum(d_out[band], 1e-6)) - 1.0, 1e-6)
        t_ray = np.clip((d_in[band] - 1.0) / denom, 0.0, 1.0)
        # Smoothstep/cosine falloff for zero harsh edge banding
        alpha_mask[band] = 0.5 * (1.0 + np.cos(np.pi * t_ray))

    # Guarantee outermost 1px frame is strictly alpha=0
    alpha_mask[0, :] = 0.0
    alpha_mask[-1, :] = 0.0
    alpha_mask[:, 0] = 0.0
    alpha_mask[:, -1] = 0.0

    arr[..., 3] = np.clip(
        np.round(arr[..., 3].astype(np.float32) * alpha_mask),
        0,
        255,
    ).astype(np.uint8)

    Image.fromarray(arr, mode="RGBA").save(out_png, format="PNG")
    return {
        "source_path": str(src_path),
        "out_path": str(out_png),
        "width": w,
        "height": h,
        "transparent_rgba": False,
        "feathered": True,
        "feather_px": eff_feather,
    }


def _normalize_light_paper_multiply_np(
    rgb_arr: np.ndarray,
    *,
    paper_shoulder_luma: float = 0.92,
    paper_shoulder_chroma: float = 0.08,
) -> np.ndarray:
    """Normalize off-white paper shoulders to pure ``#FFFFFF`` for seamless CSS ``multiply``."""
    f = rgb_arr[..., :3].astype(np.float32) / 255.0
    luma = 0.2126 * f[..., 0] + 0.7152 * f[..., 1] + 0.0722 * f[..., 2]
    chroma = np.max(f, axis=2) - np.min(f, axis=2)
    l_lo = max(0.70, float(paper_shoulder_luma) - 0.06)
    l_hi = min(0.995, float(paper_shoulder_luma))
    c_lo = max(0.02, float(paper_shoulder_chroma))
    c_hi = min(0.35, c_lo + 0.06)
    t_l = np.clip((luma - l_lo) / max(1e-5, l_hi - l_lo), 0.0, 1.0)
    t_c = np.clip((c_hi - chroma) / max(1e-5, c_hi - c_lo), 0.0, 1.0)
    w = (t_l * t_l * (3.0 - 2.0 * t_l)) * (t_c * t_c * (3.0 - 2.0 * t_c))
    out = f * (1.0 - w[..., None]) + w[..., None]
    return np.clip(np.round(out * 255.0), 0, 255).astype(np.uint8)


def _extract_chalk_rgba_np(
    rgba_arr: np.ndarray,
    *,
    edge_matte_hex: str = "#19231F",
    d_lo: float = 10.0,
    d_hi: float = 28.0,
) -> np.ndarray:
    """Pure-NumPy border-connected exterior chalk matte keying (preserves dark interiors)."""
    from collections import deque

    arr = rgba_arr.copy()
    h, w = arr.shape[:2]
    mr, mg, mb = ctl_tokens.hex_to_rgb(edge_matte_hex)
    matte = np.array([mr, mg, mb], dtype=np.float32)
    rgb = arr[..., :3].astype(np.float32)
    dist = np.sqrt(np.sum((rgb - matte) ** 2, axis=2))
    bg_cand = dist <= float(d_hi)

    # 4-connected border BFS so dark interior shapes inside the subject stay 100% opaque
    visited = np.zeros((h, w), dtype=bool)
    queue: deque[tuple[int, int]] = deque()
    for x in range(w):
        if bg_cand[0, x] and not visited[0, x]:
            visited[0, x] = True
            queue.append((0, x))
        if bg_cand[h - 1, x] and not visited[h - 1, x]:
            visited[h - 1, x] = True
            queue.append((h - 1, x))
    for y in range(1, h - 1):
        if bg_cand[y, 0] and not visited[y, 0]:
            visited[y, 0] = True
            queue.append((y, 0))
        if bg_cand[y, w - 1] and not visited[y, w - 1]:
            visited[y, w - 1] = True
            queue.append((y, w - 1))

    while queue:
        cy, cx = queue.popleft()
        if cy > 0 and bg_cand[cy - 1, cx] and not visited[cy - 1, cx]:
            visited[cy - 1, cx] = True
            queue.append((cy - 1, cx))
        if cy + 1 < h and bg_cand[cy + 1, cx] and not visited[cy + 1, cx]:
            visited[cy + 1, cx] = True
            queue.append((cy + 1, cx))
        if cx > 0 and bg_cand[cy, cx - 1] and not visited[cy, cx - 1]:
            visited[cy, cx - 1] = True
            queue.append((cy, cx - 1))
        if cx + 1 < w and bg_cand[cy, cx + 1] and not visited[cy, cx + 1]:
            visited[cy, cx + 1] = True
            queue.append((cy, cx + 1))

    if np.any(visited):
        span = max(1e-5, float(d_hi) - float(d_lo))
        ramp = np.clip((dist - float(d_lo)) / span, 0.0, 1.0)
        new_alpha = np.where(visited, ramp, 1.0)
        arr[..., 3] = np.clip(
            np.round(arr[..., 3].astype(np.float32) * new_alpha),
            0,
            255,
        ).astype(np.uint8)
    return arr


def prepare_short_plate_for_theme(
    src_path: Path,
    out_png: Path,
    *,
    theme: Any | None = None,
    feather_px: int = DEFAULT_FEATHER_PX,
) -> dict[str, Any]:
    """Prepare a hero plate for 9:16 Shorts using polarity-native dual-mode compositing.

    - Transparent RGBA plates pass through untouched.
    - ``light_paper`` (``compositing_mode == "multiply"``): normalizes the paper shoulder to
      ``#FFFFFF`` for seamless ``mix-blend-mode: multiply`` plus gentle elliptical alpha feathering.
    - ``dark_matte`` (``compositing_mode == "chalk_key"``): runs exterior-connected chalk matte
      keying preserving dark interiors, with elliptical feather fallback if corners remain opaque.
    """
    if not src_path.is_file():
        raise FileNotFoundError(f"Plate image not found: {src_path}")
    out_png.parent.mkdir(parents=True, exist_ok=True)
    resolved_theme = _coerce_shorts_theme(theme)
    compositing_mode = str(resolved_theme.get("compositing_mode", "chalk_key"))
    baker = resolved_theme["baker"]

    if is_transparent_rgba_plate(src_path):
        with Image.open(src_path) as im:
            im.convert("RGBA").save(out_png, format="PNG")
            w, h = im.size
        return {
            "source_path": str(src_path),
            "out_path": str(out_png),
            "width": w,
            "height": h,
            "transparent_rgba": True,
            "feathered": False,
            "feather_px": 0,
            "compositing_mode": compositing_mode,
        }

    with Image.open(src_path) as im:
        rgba_arr = np.asarray(im.convert("RGBA"), dtype=np.uint8)

    if compositing_mode == "multiply":
        norm_rgb = _normalize_light_paper_multiply_np(
            rgba_arr[..., :3],
            paper_shoulder_luma=float(baker.get("paper_shoulder_luma", 0.92)),
            paper_shoulder_chroma=float(baker.get("paper_shoulder_chroma", 0.08)),
        )
        rgba_arr = rgba_arr.copy()
        rgba_arr[..., :3] = norm_rgb
        tmp_norm = out_png.with_name(f"{out_png.stem}.paper_tmp.{os.getpid()}.png")
        try:
            Image.fromarray(rgba_arr, mode="RGBA").save(tmp_norm, format="PNG")
            info = feather_opaque_plate_elliptical(
                tmp_norm,
                out_png,
                feather_px=min(int(feather_px), int(baker.get("vignette_feather_px", 44))),
            )
            info["source_path"] = str(src_path)
            info["compositing_mode"] = "multiply"
            return info
        finally:
            tmp_norm.unlink(missing_ok=True)

    # dark_matte chalk_key: try exterior-aware matte keying, then feather only if corners stay opaque
    keyed = _extract_chalk_rgba_np(
        rgba_arr,
        edge_matte_hex=str(baker.get("edge_matte_hex", "#19231F")),
        d_lo=float(baker.get("chalk_key_d_lo", 10.0)),
        d_hi=float(baker.get("chalk_key_d_hi", 28.0)),
    )
    tmp_keyed = out_png.with_name(f"{out_png.stem}.chalk_tmp.{os.getpid()}.png")
    try:
        Image.fromarray(keyed, mode="RGBA").save(tmp_keyed, format="PNG")
        if is_transparent_rgba_plate(tmp_keyed):
            os.replace(tmp_keyed, out_png)
            h, w = keyed.shape[:2]
            return {
                "source_path": str(src_path),
                "out_path": str(out_png),
                "width": w,
                "height": h,
                "transparent_rgba": True,
                "feathered": False,
                "feather_px": 0,
                "compositing_mode": "chalk_key",
            }
        info = feather_opaque_plate_elliptical(tmp_keyed, out_png, feather_px=feather_px)
        info["source_path"] = str(src_path)
        info["compositing_mode"] = "chalk_key"
        return info
    finally:
        tmp_keyed.unlink(missing_ok=True)


def apply_book_unifier_lut(
    src_mp4: Path,
    out_mp4: Path,
    cube_path: Path | None,
) -> bool:
    """Apply verbatim ``book_unifier.cube`` via FFmpeg ``lut3d`` when slicing an Omni clip."""
    if cube_path is None or not cube_path.is_file() or not src_mp4.is_file():
        return False
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    escaped_cube = str(cube_path.resolve()).replace("\\", "/").replace(":", "\\:")
    vf = (
        f"lut3d=file='{escaped_cube}':interp=tetrahedral,"
        "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
        "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
    )
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_mp4),
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-profile:v",
            "high",
            "-level:v",
            "4.1",
            "-crf",
            "18",
            "-preset",
            "medium",
            "-pix_fmt",
            "yuv420p",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_range",
            "tv",
            "-an",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and out_mp4.is_file()


# ---------------------------------------------------------------------------
# Beat-Cluster Discovery, Scoring & Optional VLM Shortlist
# ---------------------------------------------------------------------------


def _load_scene_timings(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
) -> list[dict[str, Any]]:
    """Load per-scene beat timings from ReconciledTimeline when clips exist, else audio manifests."""
    # Prefer authoritative ReconciledTimeline if rendered 1080p clips exist
    has_all_final_clips = all(
        (workspace / "04_scenes" / sc.scene_id / "final_1080p30.mp4").is_file()
        for sc in storyboard.scenes
    )
    if has_all_final_clips:
        try:
            timeline = assemble.build_reconciled_timeline(
                workspace, storyboard, quality="final", strict_timing=False
            )
            scenes_out: list[dict[str, Any]] = []
            for rs in timeline.scenes:
                beat_entries: list[dict[str, Any]] = []
                sb_by_id = {b.beat_id: b for b in rs.scene.beats}
                for rb in rs.beats:
                    beat_entries.append(
                        {
                            "beat_id": rb.beat_id,
                            "storyboard_beat": sb_by_id.get(rb.beat_id),
                            "audio_file": rb.audio_file,
                            "timeline_start_s": float(rb.effective_timeline_start_s),
                            "timeline_end_s": float(rb.effective_timeline_end_s),
                            "speech_start_s": float(rb.effective_speech_start_s),
                            "speech_end_s": float(rb.effective_speech_end_s),
                            "visual_hold_s": float(rb.visual_hold_s),
                            "pause_and_ponder": bool(rb.pause_and_ponder),
                            "spoken_text": rb.spoken_text,
                            "caption_text": rb.caption_text,
                            "words": [w.model_dump(mode="python") for w in rb.words],
                            "caption_words": [
                                w.model_dump(mode="python") for w in rb.caption_words
                            ],
                            "chunk_audio_start_s": rb.chunk_audio_start_s,
                            "chunk_audio_end_s": rb.chunk_audio_end_s,
                        }
                    )
                scenes_out.append(
                    {
                        "scene": rs.scene,
                        "global_start_s": float(rs.global_start_s),
                        "duration_s": float(rs.global_end_s - rs.global_start_s),
                        "beats": beat_entries,
                    }
                )
            return scenes_out
        except Exception as exc:  # noqa: BLE001
            logger.debug(
                "Falling back from ReconciledTimeline to SceneAudioManifest loading: %s", exc
            )

    # Lightweight fallback: read 03_audio/<scene_id>_audio_manifest.json directly (or estimate)
    scenes_out = []
    cum_s = 0.0
    for sc in storyboard.scenes:
        manifest_path = workspace / "03_audio" / f"{sc.scene_id}_audio_manifest.json"
        sb_by_id = {b.beat_id: b for b in sc.beats}
        beat_entries = []
        if manifest_path.is_file():
            am = schemas.SceneAudioManifest.model_validate_json(
                manifest_path.read_text(encoding="utf-8")
            )
            scene_dur = float(am.total_scene_duration_s)
            for bt in am.beats:
                beat_entries.append(
                    {
                        "beat_id": bt.beat_id,
                        "storyboard_beat": sb_by_id.get(bt.beat_id),
                        "audio_file": bt.audio_file,
                        "timeline_start_s": float(bt.timeline_start_s),
                        "timeline_end_s": float(bt.timeline_end_s),
                        "speech_start_s": float(bt.speech_start_s),
                        "speech_end_s": float(bt.speech_end_s),
                        "visual_hold_s": float(bt.visual_hold_s),
                        "pause_and_ponder": bool(bt.pause_and_ponder),
                        "spoken_text": bt.spoken_text,
                        "caption_text": bt.caption_text,
                        "words": [w.model_dump(mode="python") for w in bt.words],
                        "caption_words": [w.model_dump(mode="python") for w in bt.caption_words],
                        "chunk_audio_start_s": bt.chunk_audio_start_s,
                        "chunk_audio_end_s": bt.chunk_audio_end_s,
                    }
                )
        else:
            cursor = 0.0
            for sb in sc.beats:
                sp = float(sb.audio_track.estimated_speech_sec)
                hold = float(sb.audio_track.visual_hold_s)
                beat_entries.append(
                    {
                        "beat_id": sb.beat_id,
                        "storyboard_beat": sb,
                        "audio_file": "",
                        "timeline_start_s": cursor,
                        "timeline_end_s": cursor + sp + hold,
                        "speech_start_s": cursor,
                        "speech_end_s": cursor + sp,
                        "visual_hold_s": hold,
                        "pause_and_ponder": bool(sb.audio_track.pause_and_ponder),
                        "spoken_text": sb.audio_track.spoken_text,
                        "caption_text": sb.audio_track.caption_text,
                        "words": [],
                        "caption_words": [],
                        "chunk_audio_start_s": None,
                        "chunk_audio_end_s": None,
                    }
                )
                cursor += sp + hold
            scene_dur = cursor
        scenes_out.append(
            {
                "scene": sc,
                "global_start_s": cum_s,
                "duration_s": scene_dur,
                "beats": beat_entries,
            }
        )
        cum_s += scene_dur
    return scenes_out


def select_short_template_for_span(
    scene: schemas.StoryboardScene,
    beats: Sequence[schemas.StoryboardBeat],
    *,
    experiments_by_id: Mapping[str, schemas.ExperimentArtifact] | None = None,
    override: str = "auto",
) -> Literal["short_plate_story", "short_math_widget", "short_workbench_clip"]:
    """Pick the most expressive 9:16 archetype for a discovered beat span."""
    if override in SHORT_TEMPLATES:
        return override  # type: ignore[return-value]

    exps = experiments_by_id or {}
    ref_ids = [scene.experiment_ref] + [b.visual_track.experiment_ref for b in beats]
    for rid in ref_ids:
        if rid and rid in exps:
            art = exps[rid]
            if art.traces:
                return "short_workbench_clip"
            if art.series:
                return "short_math_widget"

    tpl = str(scene.web_scene_template or "").strip()
    if tpl in {"eval_harness_replay", "trace_stream_panel", "terminal_notebook_replay"}:
        return "short_workbench_clip"
    if tpl in {"data_morph_katex", "sim_playground_canvas"}:
        return "short_math_widget"

    has_latex = any(bool(b.visual_track.display_latex) for b in beats)
    if has_latex:
        return "short_math_widget"

    return "short_plate_story"


def _derive_hook_title(scene: schemas.StoryboardScene, beats: Sequence[dict[str, Any]]) -> str:
    """Build a crisp, punchy <= 56-char upright Short hook title from scene/beat metadata."""
    for bt in beats:
        sb: schemas.StoryboardBeat | None = bt.get("storyboard_beat")
        if sb is not None:
            top = (sb.visual_track.layout_zones.top_header or "").strip()
            if top and 8 <= len(top) <= 56:
                return top
    title = " ".join(scene.title.split()).strip()
    if len(title) <= 56:
        return title
    return title[:53].rstrip() + "..."


def _derive_kicker(act: str, pause_and_ponder: bool) -> str:
    if pause_and_ponder:
        return "PAUSE & PONDER"
    mapping = {
        "act1_hook": "REAL-WORLD CLASH",
        "act2_concrete_example": "CONCRETE CASE",
        "act3_visual_discovery": "VISUAL DISCOVERY",
        "act4_formal_definition": "CORE MECHANISM",
        "act5_guided_application": "WORKED PROOF",
        "act6_caveats_misconceptions": "HIDDEN TRAP",
        "act7_synthesis": "KEY TAKEAWAY",
    }
    return mapping.get(act, "VISUAL INSIGHT")


def _score_cluster(
    scene: schemas.StoryboardScene,
    beat_slice: Sequence[dict[str, Any]],
    duration_s: float,
) -> tuple[float, bool]:
    """Score a contiguous beat cluster prioritizing Spec 3 §4.2 signals."""
    score = 0.0
    sb_beats = [b["storyboard_beat"] for b in beat_slice if b.get("storyboard_beat") is not None]
    eligible = bool(scene.short_clip_eligible) or any(
        bool(sb.visual_track.short_clip_eligible) for sb in sb_beats
    )
    if eligible:
        score += 4.0

    act_weights = {
        "act1_hook": 2.4,
        "act3_visual_discovery": 2.2,
        "act6_caveats_misconceptions": 1.9,
        "act4_formal_definition": 1.3,
        "act5_guided_application": 1.1,
    }
    score += act_weights.get(scene.act, 0.6)

    if any(bool(b.get("pause_and_ponder")) for b in beat_slice):
        score += 2.0
    if any(bool(sb.visual_track.display_latex) for sb in sb_beats):
        score += 0.6
    if scene.experiment_ref or any(bool(sb.visual_track.experiment_ref) for sb in sb_beats):
        score += 0.7

    # Prefer sweet-spot ~45s duration inside [35, 60]
    sweet_penalty = abs(duration_s - 45.0) / 30.0
    score += max(0.0, 0.8 - sweet_penalty)
    return round(score, 4), eligible


def _parse_select_spans(select_args: Sequence[str] | None) -> list[tuple[str, str]]:
    spans: list[tuple[str, str]] = []
    if not select_args:
        return spans
    for raw in select_args:
        for part in str(raw).split(","):
            tok = part.strip()
            if not tok:
                continue
            m = _SPAN_RE.match(tok)
            if not m:
                raise ShortsCompileError(
                    f"Invalid --select span {tok!r}; expected 'sXX_bYY' or 'sXX_bYY:sXX_bZZ'."
                )
            start_b = m.group(1)
            end_b = m.group(2) or start_b
            spans.append((start_b, end_b))
    return spans


def discover_short_candidates(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
    *,
    min_duration_s: float = DEFAULT_MIN_DURATION_S,
    max_duration_s: float = DEFAULT_MAX_DURATION_S,
    select_spans: Sequence[str] | None = None,
    max_shorts: int = DEFAULT_MAX_SHORTS,
    template_override: str = "auto",
    experiments_by_id: Mapping[str, schemas.ExperimentArtifact] | None = None,
) -> tuple[list[ShortBeatSpan], list[dict[str, Any]]]:
    """Discover contiguous 35-60s Short beat clusters (or honor explicit ``--select`` spans)."""
    scene_timings = _load_scene_timings(workspace, storyboard)
    explicit = _parse_select_spans(select_spans)

    if explicit:
        selected: list[ShortBeatSpan] = []
        for start_bid, end_bid in explicit:
            matched_span: ShortBeatSpan | None = None
            for st in scene_timings:
                beats = st["beats"]
                ids = [b["beat_id"] for b in beats]
                if start_bid in ids and end_bid in ids:
                    i0 = ids.index(start_bid)
                    i1 = ids.index(end_bid)
                    if i1 < i0:
                        raise ShortsCompileError(
                            f"Invalid --select span {start_bid}:{end_bid} (end precedes start)."
                        )
                    sl = beats[i0 : i1 + 1]
                    start_s = float(sl[0]["timeline_start_s"])
                    end_s = float(sl[-1]["timeline_end_s"])
                    dur_s = max(0.5, end_s - start_s)
                    if dur_s > max_duration_s + 0.5:
                        raise ShortsCompileError(
                            f"Selected span {start_bid}:{end_bid} duration {dur_s:.2f}s exceeds "
                            f"max_duration_s={max_duration_s:.1f}s."
                        )
                    scene: schemas.StoryboardScene = st["scene"]
                    sb_beats = [b["storyboard_beat"] for b in sl if b.get("storyboard_beat")]
                    score, eligible = _score_cluster(scene, sl, dur_s)
                    tpl = select_short_template_for_span(
                        scene,
                        sb_beats,
                        experiments_by_id=experiments_by_id,
                        override=template_override,
                    )
                    title = _derive_hook_title(scene, sl)
                    kicker = _derive_kicker(
                        scene.act, any(bool(b.get("pause_and_ponder")) for b in sl)
                    )
                    matched_span = ShortBeatSpan(
                        scene_id=scene.scene_id,
                        beat_ids=[b["beat_id"] for b in sl],
                        start_s=round(start_s, 4),
                        end_s=round(end_s, 4),
                        duration_s=round(dur_s, 4),
                        scene_global_start_s=round(float(st["global_start_s"]), 4),
                        act=scene.act,
                        score=score,
                        template=tpl,
                        slug=_slugify(f"{sl[0]['beat_id']}_{title}"),
                        hook_title=title,
                        kicker=kicker,
                        short_clip_eligible=eligible,
                        chapter_title=scene.chapter_marker_label or scene.title,
                        chapter_timestamp_s=max(0, round(st["global_start_s"] + start_s)),
                    )
                    break
            if matched_span is None:
                raise ShortsCompileError(
                    f"Could not find contiguous beat span {start_bid}:{end_bid} in any scene."
                )
            selected.append(matched_span)
        return selected[: max(1, max_shorts)], scene_timings

    # Auto-discovery across all scenes for contiguous [min_duration_s, max_duration_s] windows
    raw_candidates: list[ShortBeatSpan] = []
    for st in scene_timings:
        scene = st["scene"]
        beats = st["beats"]
        n = len(beats)
        for i in range(n):
            for j in range(i, n):
                sl = beats[i : j + 1]
                start_s = float(sl[0]["timeline_start_s"])
                end_s = float(sl[-1]["timeline_end_s"])
                dur_s = end_s - start_s
                if dur_s > max_duration_s + 1e-6:
                    break
                if dur_s < min_duration_s - 1e-6:
                    continue
                sb_beats = [b["storyboard_beat"] for b in sl if b.get("storyboard_beat")]
                score, eligible = _score_cluster(scene, sl, dur_s)
                tpl = select_short_template_for_span(
                    scene,
                    sb_beats,
                    experiments_by_id=experiments_by_id,
                    override=template_override,
                )
                title = _derive_hook_title(scene, sl)
                kicker = _derive_kicker(scene.act, any(bool(b.get("pause_and_ponder")) for b in sl))
                raw_candidates.append(
                    ShortBeatSpan(
                        scene_id=scene.scene_id,
                        beat_ids=[b["beat_id"] for b in sl],
                        start_s=round(start_s, 4),
                        end_s=round(end_s, 4),
                        duration_s=round(dur_s, 4),
                        scene_global_start_s=round(float(st["global_start_s"]), 4),
                        act=scene.act,
                        score=score,
                        template=tpl,
                        slug=_slugify(f"{sl[0]['beat_id']}_{title}"),
                        hook_title=title,
                        kicker=kicker,
                        short_clip_eligible=eligible,
                        chapter_title=scene.chapter_marker_label or scene.title,
                        chapter_timestamp_s=max(0, round(st["global_start_s"] + start_s)),
                    )
                )

    # Sort descending by score, greedily deduplicate overlapping beat spans
    raw_candidates.sort(key=lambda c: (-c.score, abs(c.duration_s - 45.0), c.scene_id, c.start_s))
    deduped: list[ShortBeatSpan] = []
    used_beats: set[str] = set()
    for cand in raw_candidates:
        if any(bid in used_beats for bid in cand.beat_ids):
            continue
        deduped.append(cand)
        used_beats.update(cand.beat_ids)

    return deduped, scene_timings


def shortlist_candidates_with_vlm(
    candidates: Sequence[ShortBeatSpan],
    *,
    scene_timings: Sequence[Mapping[str, Any]],
    client: Any,
    max_shorts: int = DEFAULT_MAX_SHORTS,
    cutoff: float = VLM_HOOK_STRENGTH_CUTOFF,
) -> tuple[list[ShortBeatSpan], dict[str, Any]]:
    """Use ``gemini_qa.run_decision_triage()`` when >3 candidates exist (cutoff >= 0.70)."""
    if len(candidates) <= max_shorts:
        return list(candidates), {"invoked": False, "cutoff": cutoff, "scores": {}}

    beats_by_id: dict[str, Mapping[str, Any]] = {}
    for st in scene_timings:
        for b in st["beats"]:
            beats_by_id[str(b["beat_id"])] = b

    transcript_lines: list[str] = []
    questions: dict[str, dict[str, Any]] = {}
    for idx, cand in enumerate(candidates):
        key_prefix = f"cand_{idx}"
        spoken = " ".join(
            str(beats_by_id.get(bid, {}).get("spoken_text") or "") for bid in cand.beat_ids
        ).strip()
        transcript_lines.append(
            f"[{key_prefix}] scene={cand.scene_id} beats={cand.beat_ids[0]}:{cand.beat_ids[-1]} "
            f"dur={cand.duration_s:.1f}s title={cand.hook_title!r}\n{spoken[:900]}"
        )
        questions[f"{key_prefix}_standalone_hook_strength"] = {
            "type": "score",
            "question": (
                f"Rate candidate [{key_prefix}] standalone_hook_strength on [0, 1]: "
                "does the first 3 seconds immediately grab a cold viewer with concrete tension?"
            ),
        }
        questions[f"{key_prefix}_aha_payoff_clarity"] = {
            "type": "score",
            "question": (
                f"Rate candidate [{key_prefix}] aha_payoff_clarity on [0, 1]: "
                "does the clip deliver a complete micro-payoff under 60 seconds?"
            ),
        }
        questions[f"{key_prefix}_visual_self_containment"] = {
            "type": "score",
            "question": (
                f"Rate candidate [{key_prefix}] visual_self_containment on [0, 1]: "
                "can it stand alone vertically without prior chapter context?"
            ),
        }

    shared_input = (
        "You are ranking candidate vertical 9:16 YouTube Shorts extracted from a technical lecture.\n"
        + "\n\n".join(transcript_lines)
    )
    answers, telemetry = gemini_qa.run_decision_triage(client, shared_input, questions)

    scored: list[tuple[float, ShortBeatSpan]] = []
    score_report: dict[str, dict[str, float]] = {}
    for idx, cand in enumerate(candidates):
        key_prefix = f"cand_{idx}"
        hook_s = float(answers.get(f"{key_prefix}_standalone_hook_strength", {}).get("score", 0.0))
        payoff_s = float(answers.get(f"{key_prefix}_aha_payoff_clarity", {}).get("score", 0.0))
        vis_s = float(answers.get(f"{key_prefix}_visual_self_containment", {}).get("score", 0.0))
        # Normalize 0..4 scores to 0..1 if model returned 4-point scale
        if hook_s > 1.0:
            hook_s = min(1.0, hook_s / 4.0)
        if payoff_s > 1.0:
            payoff_s = min(1.0, payoff_s / 4.0)
        if vis_s > 1.0:
            vis_s = min(1.0, vis_s / 4.0)

        combined = round(0.50 * hook_s + 0.30 * payoff_s + 0.20 * vis_s, 4)
        score_report[f"{cand.beat_ids[0]}:{cand.beat_ids[-1]}"] = {
            "standalone_hook_strength": round(hook_s, 4),
            "aha_payoff_clarity": round(payoff_s, 4),
            "visual_self_containment": round(vis_s, 4),
            "combined": combined,
        }
        updated = cand.model_copy(update={"vlm_hook_strength": round(hook_s, 4)})
        if hook_s >= cutoff:
            scored.append((combined, updated))

    scored.sort(key=lambda pair: (-pair[0], -pair[1].score))
    winners = [item[1] for item in scored[:max_shorts]]
    if not winners:
        # Preserve top deterministic fallback if all fell slightly below cutoff
        winners = list(candidates[:max_shorts])
    return winners, {
        "invoked": True,
        "cutoff": cutoff,
        "scores": score_report,
        "cost_usd": telemetry.cost_usd,
    }


# ---------------------------------------------------------------------------
# Locked Book-Voice Optional Cold-Open Hook TTS (NEVER calls bootstrap_voice!)
# ---------------------------------------------------------------------------


def synthesize_hook_tts(
    workspace: Path,
    hook_text: str,
    out_wav: Path,
    *,
    client: Any | None = None,
) -> tuple[Path, float]:
    """Synthesize a 2.5-3.5s standalone opening hook strictly on the locked Book Voice ID.

    HARD INVARIANT: Never calls ``tts_align.bootstrap_voice()`` or creates a new voice.
    """
    local_cfg = workspace / "03_audio" / "voice_config.json"
    book_cfg = workspace.parent / "voice_config.json"
    if not local_cfg.is_file() and not book_cfg.is_file():
        raise ShortsCompileError(
            "Cannot run --hook-tts without an existing locked voice_config.json "
            "(compile_shorts.py never creates a new voice via bootstrap_voice())."
        )

    voice_cfg = tts_align.resolve_voice_config(
        workspace,
        dry_run=False,
        auto_design_default=False,
        client=None,
    )
    active_client = client if client is not None else gemini_qa.make_v1beta_client()
    resolved_style = (
        voice_cfg.style_map.get("wonder")
        or voice_cfg.style_map.get("exposition")
        or "Warm, crisp, engaging educator hook"
    )
    kwargs = tts_align.build_tts_interaction_kwargs(
        model=voice_cfg.model,
        voice_id=voice_cfg.voice_id,
        language=None,
        tts_text_clean=hook_text.strip(),
        resolved_style=resolved_style,
        mode="standard",
    )
    interaction = gemini_qa.call_with_transport_retry(
        lambda: active_client.interactions.create(**kwargs)
    )
    raw_data, mime_type = tts_align.extract_audio_payload_and_mime_from_interaction(interaction)
    audio_bytes = base64.b64decode(raw_data) if isinstance(raw_data, str) else bytes(raw_data)

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ctl_hook_tts_") as tmpd:
        raw_path = Path(tmpd) / (
            "hook_raw.pcm" if (mime_type or "").startswith("audio/L16") else "hook_raw.wav"
        )
        raw_path.write_bytes(audio_bytes)
        if (mime_type or "").startswith("audio/L16") or not audio_bytes.startswith(b"RIFF"):
            _run_cmd(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "s16le",
                    "-ar",
                    "24000",
                    "-ac",
                    "1",
                    "-i",
                    str(raw_path),
                    "-ar",
                    str(assemble.MASTER_SAMPLE_RATE),
                    "-ac",
                    str(assemble.MASTER_CHANNELS),
                    "-c:a",
                    "pcm_s24le",
                    str(out_wav),
                ]
            )
        else:
            _run_cmd(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(raw_path),
                    "-ar",
                    str(assemble.MASTER_SAMPLE_RATE),
                    "-ac",
                    str(assemble.MASTER_CHANNELS),
                    "-c:a",
                    "pcm_s24le",
                    str(out_wav),
                ]
            )

    with wave.open(str(out_wav), "rb") as wf:
        dur_s = wf.getnframes() / float(max(1, wf.getframerate()))
    return out_wav, round(dur_s, 4)


# ---------------------------------------------------------------------------
# Automated QA Gates: SHORT_SAFE_BOX & SHORT_ART_COVERAGE + Safe-Zone Guide PNG
# ---------------------------------------------------------------------------


def audit_short_safe_box(
    page: Any,
    *,
    sample_times: Sequence[float],
    safe_left: int = SAFE_BOX_LEFT,
    safe_right: int = SAFE_BOX_RIGHT,
    safe_top: int = SAFE_BOX_TOP,
    safe_bottom: int = SAFE_BOX_BOTTOM,
    tolerance_px: float = 1.0,
) -> dict[str, Any]:
    """Run ``SHORT_SAFE_BOX`` across every 1.0s sample & karaoke word-cue timestamp.

    Asserts every visible ``[data-safe-ui]`` element lies strictly inside
    ``x: 48..888, y: 288..1248`` with zero overflow and zero pairwise overlap.
    """
    unique_times = sorted({round(max(0.0, float(t)), 3) for t in sample_times})
    if not unique_times:
        unique_times = [0.0]

    violations: list[dict[str, Any]] = []
    for t_s in unique_times:
        page.evaluate(
            "async (t) => { if (typeof window.__ctlSetTime === 'function') await Promise.resolve(window.__ctlSetTime(t)); }",
            float(t_s),
        )
        snap = page.evaluate(
            """(bounds) => {
                const nodes = Array.from(document.querySelectorAll('[data-safe-ui]'));
                const boxes = [];
                const issues = [];
                for (const el of nodes) {
                    const cs = window.getComputedStyle(el);
                    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) {
                        continue;
                    }
                    const r = el.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0) continue;
                    const id = el.getAttribute('data-safe-ui') || el.id || el.tagName.toLowerCase();
                    boxes.push({
                        el: el,
                        id: id,
                        left: r.left,
                        right: r.right,
                        top: r.top,
                        bottom: r.bottom,
                        width: r.width,
                        height: r.height,
                    });

                    if (
                        r.left < bounds.left - bounds.tol ||
                        r.right > bounds.right + bounds.tol ||
                        r.top < bounds.top - bounds.tol ||
                        r.bottom > bounds.bottom + bounds.tol
                    ) {
                        issues.push({
                            kind: 'out_of_safe_box',
                            id: id,
                            rect: {
                                left: Number(r.left.toFixed(1)),
                                right: Number(r.right.toFixed(1)),
                                top: Number(r.top.toFixed(1)),
                                bottom: Number(r.bottom.toFixed(1)),
                            },
                        });
                    }

                    // Check overflow on the safe-ui container itself
                    const ovX = Math.ceil(el.scrollWidth - el.clientWidth);
                    const ovY = Math.ceil(el.scrollHeight - el.clientHeight);
                    if (ovX > 2 || ovY > 2) {
                        issues.push({
                            kind: 'overflow',
                            id: id,
                            overflow_x_px: Math.max(0, ovX),
                            overflow_y_px: Math.max(0, ovY),
                        });
                    }
                }

                // Pairwise overlap among non-nested [data-safe-ui] elements
                for (let i = 0; i < boxes.length; i++) {
                    for (let j = i + 1; j < boxes.length; j++) {
                        const a = boxes[i];
                        const b = boxes[j];
                        if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
                        const ix = Math.min(a.right, b.right) - Math.max(a.left, b.left);
                        const iy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
                        if (ix > 1.0 && iy > 1.0) {
                            issues.push({
                                kind: 'pairwise_overlap',
                                a: a.id,
                                b: b.id,
                                overlap_w: Number(ix.toFixed(1)),
                                overlap_h: Number(iy.toFixed(1)),
                            });
                        }
                    }
                }
                return {
                    count: boxes.length,
                    issues: issues,
                };
            }""",
            {
                "left": safe_left,
                "right": safe_right,
                "top": safe_top,
                "bottom": safe_bottom,
                "tol": tolerance_px,
            },
        )
        if int(snap.get("count") or 0) == 0:
            violations.append({"t_s": t_s, "kind": "missing_safe_ui_elements"})
        for iss in snap.get("issues") or []:
            entry = dict(iss)
            entry["t_s"] = t_s
            violations.append(entry)

    return {
        "gate": "SHORT_SAFE_BOX",
        "passed": len(violations) == 0,
        "safe_box": {
            "left": safe_left,
            "right": safe_right,
            "top": safe_top,
            "bottom": safe_bottom,
        },
        "sampled_count": len(unique_times),
        "violations": violations,
    }


def _box_blur_4x4(plane: np.ndarray) -> np.ndarray:
    """Pure-NumPy 4x4 non-overlapping block-averaged low-pass filter (zero scipy).

    Suppresses uncorrelated +-2..4 LSB procedural paper/chalk grain ~4x (std / 4)
    while preserving macro artwork edges, drafting lines, charts, and shapes.
    """
    h, w = plane.shape[:2]
    h4, w4 = (h // 4) * 4, (w // 4) * 4
    if h4 == 0 or w4 == 0:
        return plane
    if plane.ndim == 3:
        c = plane.shape[2]
        return plane[:h4, :w4, :].reshape(h4 // 4, 4, w4 // 4, 4, c).mean(axis=(1, 3))
    return plane[:h4, :w4].reshape(h4 // 4, 4, w4 // 4, 4).mean(axis=(1, 3))


def _parse_hex_rgb_float(hex_str: str) -> tuple[float, float, float] | None:
    cleaned = str(hex_str or "").strip().lstrip("#")
    if len(cleaned) != 6:
        return None
    try:
        return (
            float(int(cleaned[0:2], 16)),
            float(int(cleaned[2:4], 16)),
            float(int(cleaned[4:6], 16)),
        )
    except ValueError:
        return None


def analyze_short_art_coverage_array(
    rgb_arr: np.ndarray,
    *,
    tile_px: int = 48,
    max_blank_void_ratio: float = 0.50,
    min_outside_luma_std: float = 1.5,
    polarity: str | None = None,
    theme: Mapping[str, Any] | str | None = None,
    canvas_bg_rgb: tuple[float, float, float] | None = None,
) -> dict[str, Any]:
    """Evaluate polarity-aware ``SHORT_ART_COVERAGE`` directly on a pre-scrim ``H×W×3`` RGB array.

    Applies a pure-NumPy ``4×4`` box-blur low-pass filter before measuring luminance,
    chroma variance, and distance to ``canvas_bg_rgb`` strictly outside the ``840×960``
    safe box (top 288px, right 192px, bottom 672px, left 48px), rejecting fixtures that
    collapse to ``> 50%`` flat or grain-only dead-void on either ``dark_matte`` chalkboard
    or ``light_paper`` archival paper substrates.
    """
    if rgb_arr.ndim != 3 or rgb_arr.shape[2] < 3:
        raise ValueError(f"Expected HxWx3 RGB array, got shape {rgb_arr.shape}")
    rgb = rgb_arr[..., :3].astype(np.float32)
    h, w = rgb.shape[:2]

    sx = w / float(SHORT_WIDTH_PX)
    sy = h / float(SHORT_HEIGHT_PX)
    sb_l = round(SAFE_BOX_LEFT * sx)
    sb_r = round(SAFE_BOX_RIGHT * sx)
    sb_t = round(SAFE_BOX_TOP * sy)
    sb_b = round(SAFE_BOX_BOTTOM * sy)

    outside_mask = np.ones((h, w), dtype=bool)
    outside_mask[sb_t:sb_b, sb_l:sb_r] = False

    # Pure-NumPy 4x4 block low-pass suppresses +-2..4 LSB procedural chalk/paper grain ~4x
    if h >= 16 and w >= 16:
        rgb_lp = _box_blur_4x4(rgb)
        h4, w4 = (h // 4) * 4, (w // 4) * 4
        outside_lp = (
            outside_mask[:h4, :w4]
            .astype(np.float32)
            .reshape(h4 // 4, 4, w4 // 4, 4)
            .mean(axis=(1, 3))
            >= 0.5
        )
        lp_div = 4.0
    else:
        rgb_lp = rgb
        outside_lp = outside_mask
        lp_div = 1.0

    lp_h, lp_w = rgb_lp.shape[:2]
    luma_lp = 0.2126 * rgb_lp[..., 0] + 0.7152 * rgb_lp[..., 1] + 0.0722 * rgb_lp[..., 2]
    chroma_lp = np.max(rgb_lp, axis=2) - np.min(rgb_lp, axis=2)

    out_luma = luma_lp[outside_lp]
    out_chroma = chroma_lp[outside_lp]
    outside_luma_std = float(np.std(out_luma)) if out_luma.size else 0.0
    outside_chroma_std = float(np.std(out_chroma)) if out_chroma.size else 0.0
    outside_mean_luma = float(np.mean(out_luma)) if out_luma.size else 0.0

    theme_dict: Mapping[str, Any] | None = None
    if isinstance(theme, str) and theme.strip():
        theme_dict = ctl_tokens.resolve_theme_dict(explicit_theme=theme.strip())
    elif isinstance(theme, Mapping):
        theme_dict = theme

    resolved_bg_rgb: np.ndarray | None = None
    if canvas_bg_rgb is not None:
        resolved_bg_rgb = np.asarray(canvas_bg_rgb, dtype=np.float32)
    elif theme_dict is not None:
        surfaces = theme_dict.get("surfaces")
        if isinstance(surfaces, Mapping):
            parsed = _parse_hex_rgb_float(str(surfaces.get("canvas_bg", "")))
            if parsed is not None:
                resolved_bg_rgb = np.asarray(parsed, dtype=np.float32)

    theme_polarity = str(theme_dict.get("polarity", "")) if theme_dict is not None else ""
    if polarity in ("dark_matte", "light_paper"):
        resolved_polarity = str(polarity)
    elif theme_polarity in ("dark_matte", "light_paper"):
        resolved_polarity = theme_polarity
    else:
        resolved_polarity = "light_paper" if outside_mean_luma > 160.0 else "dark_matte"

    # Tile-wise dead-void scan across top, right, bottom, and left outer bleed zones
    step = max(2, round(max(8, round(tile_px * min(sx, sy))) / lp_div))
    lp_sb_t = sb_t / lp_div
    lp_sb_b = sb_b / lp_div
    lp_sb_r = sb_r / lp_div

    total_tiles = 0
    void_tiles = 0
    zone_counts: dict[str, list[int]] = {
        "top": [0, 0],
        "right": [0, 0],
        "bottom": [0, 0],
        "left": [0, 0],
    }

    for y0 in range(0, lp_h, step):
        y1 = min(lp_h, y0 + step)
        for x0 in range(0, lp_w, step):
            x1 = min(lp_w, x0 + step)
            sub_mask = outside_lp[y0:y1, x0:x1]
            if not np.any(sub_mask):
                continue
            # Only score tiles predominantly outside the safe box
            if float(np.mean(sub_mask)) < 0.5:
                continue
            t_luma = luma_lp[y0:y1, x0:x1][sub_mask]
            t_chroma = chroma_lp[y0:y1, x0:x1][sub_mask]
            t_luma_std = float(np.std(t_luma))
            t_chroma_std = float(np.std(t_chroma))
            t_mean_luma = float(np.mean(t_luma))

            # Post-4x4-blur: +-4 LSB grain has luma_std ~0.48 and chroma_std ~0.85
            is_flat = t_luma_std < 1.1 and t_chroma_std < 1.35
            if resolved_bg_rgb is not None:
                t_mean_rgb = np.mean(rgb_lp[y0:y1, x0:x1][sub_mask], axis=0)
                dist_to_bg = float(np.linalg.norm(t_mean_rgb - resolved_bg_rgb))
                is_void = is_flat and (dist_to_bg < 18.0 or t_mean_luma < 14.0)
            elif resolved_polarity == "light_paper":
                is_void = is_flat and (t_mean_luma > 225.0 or t_mean_luma < 14.0)
            else:
                is_void = is_flat and t_mean_luma < 45.0
            total_tiles += 1
            if is_void:
                void_tiles += 1

            ym = (y0 + y1) * 0.5
            xm = (x0 + x1) * 0.5
            if ym < lp_sb_t:
                zkey = "top"
            elif ym >= lp_sb_b:
                zkey = "bottom"
            elif xm >= lp_sb_r:
                zkey = "right"
            else:
                zkey = "left"
            zone_counts[zkey][1] += 1
            if is_void:
                zone_counts[zkey][0] += 1

    blank_void_ratio = (void_tiles / float(total_tiles)) if total_tiles > 0 else 1.0
    zone_void_ratios = {
        zk: round((vd / float(tot)) if tot > 0 else 0.0, 4) for zk, (vd, tot) in zone_counts.items()
    }

    reasons: list[str] = []
    if blank_void_ratio > max_blank_void_ratio:
        reasons.append(
            f"outside blank_void_ratio={blank_void_ratio:.3f} exceeds max {max_blank_void_ratio:.2f}"
        )
    if outside_luma_std < min_outside_luma_std:
        reasons.append(
            f"outside_luma_std={outside_luma_std:.2f} below min {min_outside_luma_std:.2f}"
        )

    return {
        "gate": "SHORT_ART_COVERAGE",
        "polarity": resolved_polarity,
        "passed": len(reasons) == 0,
        "blank_void_ratio": round(blank_void_ratio, 4),
        "outside_luma_std": round(outside_luma_std, 4),
        "outside_chroma_std": round(outside_chroma_std, 4),
        "outside_mean_luma": round(outside_mean_luma, 4),
        "zone_void_ratios": zone_void_ratios,
        "reasons": reasons,
    }


def audit_short_art_coverage(
    page: Any,
    *,
    keyframe_t_s: float = 0.5,
    max_blank_void_ratio: float = 0.50,
    polarity: str | None = None,
    theme: Mapping[str, Any] | None = None,
    canvas_bg_rgb: tuple[float, float, float] | None = None,
) -> dict[str, Any]:
    """Capture pre-scrim 1080×1920 artwork from Playwright and verify ``SHORT_ART_COVERAGE``."""
    page.evaluate(
        "async (t) => { if (typeof window.__ctlSetTime === 'function') await Promise.resolve(window.__ctlSetTime(t)); }",
        float(keyframe_t_s),
    )
    # Temporarily hide Layer 2 scrims so we inspect true pre-scrim artwork luminance/chroma
    page.evaluate(
        """() => {
            for (const el of document.querySelectorAll('[data-short-scrim="true"]')) {
                el.dataset.prevDisplay = el.style.display || '';
                el.style.display = 'none';
            }
        }"""
    )
    try:
        png_bytes = page.screenshot(type="png", animations="disabled")
    finally:
        page.evaluate(
            """() => {
                for (const el of document.querySelectorAll('[data-short-scrim="true"]')) {
                    el.style.display = el.dataset.prevDisplay || '';
                    delete el.dataset.prevDisplay;
                }
            }"""
        )

    with Image.open(io.BytesIO(png_bytes)) as im:
        rgb_arr = np.asarray(im.convert("RGB"), dtype=np.uint8)
    return analyze_short_art_coverage_array(
        rgb_arr,
        max_blank_void_ratio=max_blank_void_ratio,
        polarity=polarity,
        theme=theme,
        canvas_bg_rgb=canvas_bg_rgb,
    )


def render_safezone_qa_overlay(keyframe_png: Path, out_qa_png: Path) -> Path:
    """Composite luma-adaptive dead-zone guides & safe-box border onto a Short keyframe."""
    out_qa_png.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(keyframe_png) as base_im:
        base = base_im.convert("RGBA")
        w, h = base.size

    rgb_arr = np.asarray(base.convert("RGB"), dtype=np.float32)
    mean_luma = float(
        np.mean(0.2126 * rgb_arr[..., 0] + 0.7152 * rgb_arr[..., 1] + 0.0722 * rgb_arr[..., 2])
    )
    is_light = mean_luma > 140.0

    sx = w / float(SHORT_WIDTH_PX)
    sy = h / float(SHORT_HEIGHT_PX)
    sb_l = round(SAFE_BOX_LEFT * sx)
    sb_r = round(SAFE_BOX_RIGHT * sx)
    sb_t = round(SAFE_BOX_TOP * sy)
    sb_b = round(SAFE_BOX_BOTTOM * sy)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    red_fill = (172, 43, 33, 86) if is_light else (250, 169, 155, 86)
    safe_outline = (27, 107, 74, 240) if is_light else (141, 212, 160, 240)

    # Top dead zone (y: 0..288)
    draw.rectangle([0, 0, w - 1, max(0, sb_t - 1)], fill=red_fill)
    # Bottom dead zone (y: 1248..1920)
    draw.rectangle([0, sb_b, w - 1, h - 1], fill=red_fill)
    # Left strip (x: 0..48, y: 288..1248)
    draw.rectangle([0, sb_t, max(0, sb_l - 1), max(sb_t, sb_b - 1)], fill=red_fill)
    # Right rail dead zone (x: 888..1080, y: 288..1248)
    draw.rectangle([sb_r, sb_t, w - 1, max(sb_t, sb_b - 1)], fill=red_fill)

    # Crisp safe-box border framing x: 48..888, y: 288..1248
    draw.rectangle([sb_l, sb_t, sb_r, sb_b], outline=safe_outline, width=4)

    composited = Image.alpha_composite(base, overlay)
    composited.save(out_qa_png, format="PNG")
    return out_qa_png


# ---------------------------------------------------------------------------
# Clean Stem Audio Slicing, Vertical Music Bed & Mastering (Seam D)
# ---------------------------------------------------------------------------


def _resolve_vertical_music_stem(
    workspace: Path,
    *,
    mood: str = "tension",
) -> tuple[Path | None, bool, str]:
    """Locate book-level ``lyria-4`` vertical stem & inspect ``vertical_manifest.json['phase_locked']``.

    Returns ``(stem_path, phase_locked, stem_label)``.
    """
    if mood in {"build", "tension", "climax", "drama"}:
        preferred_stems = ["stem_tension.wav", "full_arrangement.wav", "stem_derivation.wav"]
    elif mood == "derivation":
        preferred_stems = ["stem_derivation.wav", "full_arrangement.wav", "stem_tension.wav"]
    else:
        preferred_stems = ["full_arrangement.wav", "stem_derivation.wav", "stem_tension.wav"]
    candidate_dirs = [
        workspace.parent / "music_vertical",
        workspace / "03_audio" / "music_vertical",
    ]
    for mdir in candidate_dirs:
        if not mdir.is_dir():
            continue
        manifest_path = mdir / "vertical_manifest.json"
        phase_locked = False
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                phase_locked = bool(manifest.get("phase_locked", False))
            except (OSError, json.JSONDecodeError):
                phase_locked = False
        for stem_name in preferred_stems:
            cand = mdir / stem_name
            if cand.is_file():
                return cand, phase_locked, stem_name
    fallback_bed = workspace / "03_audio" / "music_bed_48k.wav"
    if fallback_bed.is_file():
        return fallback_bed, False, "music_bed_48k.wav"
    return None, False, "none"


def prepare_short_music_bed(
    workspace: Path,
    duration_s: float,
    out_wav: Path,
    *,
    mood: str = "tension",
) -> dict[str, Any]:
    """Prepare a clean 48 kHz stereo music stem for the Short, honoring Hook 7.7 ``phase_locked``.

    When ``vertical_manifest.json["phase_locked"] == False`` (or the stem is shorter than
    ``duration_s``), applies a 2.5s equal-power ``acrossfade`` loop before trimming cleanly.
    """
    stem_path, phase_locked, stem_label = _resolve_vertical_music_stem(workspace, mood=mood)
    if stem_path is None:
        return {"music_path": None, "strategy": "none", "phase_locked": False, "stem": "none"}

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(stem_path), "rb") as wf:
        stem_dur = wf.getnframes() / float(max(1, wf.getframerate()))

    total_samples = max(1, round(duration_s * assemble.MASTER_SAMPLE_RATE))
    fade_out_d = min(1.2, max(0.25, duration_s * 0.12))
    fade_out_st = max(0.0, duration_s - fade_out_d)

    needs_acrossfade_loop = (not phase_locked) and (
        stem_dur < duration_s + 0.5 or stem_dur < ACROSSFADE_FALLBACK_S * 2.5
    )

    if needs_acrossfade_loop and stem_dur > ACROSSFADE_FALLBACK_S + 0.5:
        # Loop using 2.5s equal-power acrossfade per Gate 2 Hook 7.7
        xfade_d = min(ACROSSFADE_FALLBACK_S, max(0.5, stem_dur * 0.35))
        step_dur = max(0.5, stem_dur - xfade_d)
        reps = max(2, math.ceil((duration_s + xfade_d) / step_dur))
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        for _ in range(reps):
            cmd.extend(["-i", str(stem_path)])
        parts: list[str] = []
        prev = "[0:a]"
        for idx in range(1, reps):
            nxt = f"[xf{idx}]"
            parts.append(f"{prev}[{idx}:a]acrossfade=d={xfade_d:.3f}:c1=qsin:c2=qsin{nxt}")
            prev = nxt
        parts.append(
            f"{prev}aresample={assemble.MASTER_SAMPLE_RATE},"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"apad,atrim=end_sample={total_samples},"
            f"afade=t=in:st=0:d=0.25:curve=qsin,"
            f"afade=t=out:st={fade_out_st:.3f}:d={fade_out_d:.3f}:curve=exp[m_out]"
        )
        cmd.extend(
            [
                "-filter_complex",
                ";".join(parts),
                "-map",
                "[m_out]",
                "-c:a",
                "pcm_s24le",
                "-ar",
                str(assemble.MASTER_SAMPLE_RATE),
                "-ac",
                str(assemble.MASTER_CHANNELS),
                str(out_wav),
            ]
        )
        _run_cmd(cmd)
        strategy = "acrossfade_2.5s_loop"
    elif not phase_locked:
        # Single-span non-phase-locked bed: apply smooth equal-power entry/exit fade
        _run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-stream_loop",
                "-1",
                "-i",
                str(stem_path),
                "-af",
                (
                    f"aresample={assemble.MASTER_SAMPLE_RATE},"
                    "aformat=sample_fmts=fltp:channel_layouts=stereo,"
                    f"atrim=end_sample={total_samples},"
                    "afade=t=in:st=0:d=0.35:curve=qsin,"
                    f"afade=t=out:st={fade_out_st:.3f}:d={fade_out_d:.3f}:curve=exp"
                ),
                "-c:a",
                "pcm_s24le",
                "-ar",
                str(assemble.MASTER_SAMPLE_RATE),
                "-ac",
                str(assemble.MASTER_CHANNELS),
                str(out_wav),
            ]
        )
        strategy = "acrossfade_fallback_trim"
    else:
        _run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-stream_loop",
                "-1",
                "-i",
                str(stem_path),
                "-af",
                (
                    f"aresample={assemble.MASTER_SAMPLE_RATE},"
                    "aformat=sample_fmts=fltp:channel_layouts=stereo,"
                    f"atrim=end_sample={total_samples},"
                    "afade=t=in:st=0:d=0.15:curve=qsin,"
                    f"afade=t=out:st={fade_out_st:.3f}:d={fade_out_d:.3f}:curve=exp"
                ),
                "-c:a",
                "pcm_s24le",
                "-ar",
                str(assemble.MASTER_SAMPLE_RATE),
                "-ac",
                str(assemble.MASTER_CHANNELS),
                str(out_wav),
            ]
        )
        strategy = "phase_locked_direct"

    return {
        "music_path": out_wav,
        "strategy": strategy,
        "phase_locked": phase_locked,
        "stem": stem_label,
    }


def _slice_wav_segment(
    src_wav: Path,
    out_wav: Path,
    *,
    start_s: float,
    duration_s: float,
) -> Path:
    """Slice an exact sample-accurate 48 kHz stereo PCM segment from ``src_wav``."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    total_samples = max(1, round(duration_s * assemble.MASTER_SAMPLE_RATE))
    _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{max(0.0, start_s):.6f}",
            "-t",
            f"{max(0.05, duration_s):.6f}",
            "-i",
            str(src_wav),
            "-af",
            (
                f"aresample={assemble.MASTER_SAMPLE_RATE},"
                "aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"apad,atrim=end_sample={total_samples}"
            ),
            "-c:a",
            "pcm_s24le",
            "-ar",
            str(assemble.MASTER_SAMPLE_RATE),
            "-ac",
            str(assemble.MASTER_CHANNELS),
            str(out_wav),
        ]
    )
    return out_wav


def _build_voice_slice_from_beats(
    workspace: Path,
    beats: Sequence[Mapping[str, Any]],
    out_wav: Path,
    *,
    span_start_s: float,
    duration_s: float,
) -> Path:
    """Fallback voice stem builder directly from per-beat ``audio_file`` WAV chunks."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    total_samples = max(1, round(duration_s * assemble.MASTER_SAMPLE_RATE))

    # Collect unique beat WAV files
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    filter_parts: list[str] = []
    mix_labels: list[str] = []
    input_idx = 0

    for bt in beats:
        rel_audio = str(bt.get("audio_file") or "").strip()
        if not rel_audio:
            continue
        wav_path = workspace / rel_audio
        if not wav_path.is_file():
            continue
        rel_start = max(0.0, float(bt["speech_start_s"]) - span_start_s)
        delay_samples = max(0, round(rel_start * assemble.MASTER_SAMPLE_RATE))
        c_start = bt.get("chunk_audio_start_s")
        c_end = bt.get("chunk_audio_end_s")
        cmd.extend(["-i", str(wav_path)])
        chain: list[str] = []
        if c_start is not None and c_end is not None and float(c_end) > float(c_start):
            chain.append(f"atrim=start={float(c_start):.6f}:end={float(c_end):.6f}")
            chain.append("asetpts=PTS-STARTPTS")
        chain.extend(
            [
                f"aresample={assemble.MASTER_SAMPLE_RATE}",
                "aformat=sample_fmts=fltp:channel_layouts=stereo",
                f"adelay={delay_samples}S:all=1",
            ]
        )
        lbl = f"[vb{input_idx}]"
        filter_parts.append(f"[{input_idx}:a]{','.join(chain)}{lbl}")
        mix_labels.append(lbl)
        input_idx += 1

    if not mix_labels:
        # Generate clean silence if no voice audio exists
        _run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=r={assemble.MASTER_SAMPLE_RATE}:cl=stereo",
                "-af",
                f"atrim=end_sample={total_samples}",
                "-c:a",
                "pcm_s24le",
                "-ar",
                str(assemble.MASTER_SAMPLE_RATE),
                "-ac",
                str(assemble.MASTER_CHANNELS),
                str(out_wav),
            ]
        )
        return out_wav

    if len(mix_labels) == 1:
        filter_parts.append(f"{mix_labels[0]}apad,atrim=end_sample={total_samples}[vout]")
    else:
        weights = " ".join("1" for _ in mix_labels)
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=longest:"
            f"weights='{weights}':normalize=0,apad,atrim=end_sample={total_samples}[vout]"
        )

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-c:a",
            "pcm_s24le",
            "-ar",
            str(assemble.MASTER_SAMPLE_RATE),
            "-ac",
            str(assemble.MASTER_CHANNELS),
            str(out_wav),
        ]
    )
    _run_cmd(cmd)
    return out_wav


def _prepend_hook_wav_with_qsin_splice(
    hook_wav: Path,
    body_wav: Path,
    out_wav: Path,
    *,
    total_duration_s: float,
) -> Path:
    """Prepend synthesized cold-open hook WAV with a clean 15ms ``qsin`` crossfade splice."""
    total_samples = max(1, round(total_duration_s * assemble.MASTER_SAMPLE_RATE))
    _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(hook_wav),
            "-i",
            str(body_wav),
            "-filter_complex",
            (
                "[0:a][1:a]acrossfade=d=0.015:c1=qsin:c2=qsin,"
                f"aresample={assemble.MASTER_SAMPLE_RATE},"
                "aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"apad,atrim=end_sample={total_samples}[vcat]"
            ),
            "-map",
            "[vcat]",
            "-c:a",
            "pcm_s24le",
            "-ar",
            str(assemble.MASTER_SAMPLE_RATE),
            "-ac",
            str(assemble.MASTER_CHANNELS),
            str(out_wav),
        ]
    )
    return out_wav


def master_short_audio(
    workspace: Path,
    *,
    span: ShortBeatSpan,
    beats: Sequence[Mapping[str, Any]],
    out_m4a: Path,
    hook_wav: Path | None = None,
    hook_duration_s: float = 0.0,
    music_mood: str = "tension",
) -> dict[str, Any]:
    """Slice exact voice/SFX/music stems and master via ``assemble.mix_pre_master`` + ``loudnorm``."""
    total_duration_s = float(span.duration_s) + max(0.0, float(hook_duration_s))
    total_frames = max(1, round(total_duration_s * SHORT_FPS))

    with tempfile.TemporaryDirectory(prefix="ctl_short_audio_") as tmpd:
        tmp_ws = Path(tmpd)
        (tmp_ws / "03_audio").mkdir(parents=True, exist_ok=True)

        body_voice_wav = tmp_ws / "03_audio" / "short_voice_body.wav"
        voice_master_src = workspace / "03_audio" / "voice_master_48k.wav"
        global_slice_start = float(span.scene_global_start_s) + float(span.start_s)

        if voice_master_src.is_file():
            _slice_wav_segment(
                voice_master_src,
                body_voice_wav,
                start_s=global_slice_start,
                duration_s=span.duration_s,
            )
        else:
            _build_voice_slice_from_beats(
                workspace,
                beats,
                body_voice_wav,
                span_start_s=span.start_s,
                duration_s=span.duration_s,
            )

        final_voice_wav = tmp_ws / "03_audio" / "short_voice_48k.wav"
        if hook_wav is not None and hook_wav.is_file() and hook_duration_s > 0.0:
            _prepend_hook_wav_with_qsin_splice(
                hook_wav,
                body_voice_wav,
                final_voice_wav,
                total_duration_s=total_duration_s,
            )
        else:
            shutil.copyfile(body_voice_wav, final_voice_wav)

        sfx_slice_path: Path | None = None
        sfx_src = workspace / "03_audio" / "sfx_bus_48k.wav"
        if sfx_src.is_file():
            sfx_body = tmp_ws / "03_audio" / "short_sfx_48k.wav"
            _slice_wav_segment(
                sfx_src,
                sfx_body,
                start_s=global_slice_start,
                duration_s=total_duration_s,
            )
            sfx_slice_path = sfx_body

        music_wav = tmp_ws / "03_audio" / "short_music_48k.wav"
        music_info = prepare_short_music_bed(
            workspace,
            total_duration_s,
            music_wav,
            mood=music_mood,
        )
        music_path = music_info["music_path"]

        # Build minimal ReconciledTimeline shim for assemble.mix_pre_master()
        mini_timeline = assemble.ReconciledTimeline(
            quality="final",
            fps=SHORT_FPS,
            samples_per_frame=SHORT_SAMPLES_PER_FRAME,
            total_frames=total_frames,
            scenes=[],
        )
        pre_master_wav = assemble.mix_pre_master(
            tmp_ws,
            mini_timeline,
            final_voice_wav,
            music_bed_path=music_path,
            enable_ponder_chime=False,
            sfx_bus_path=sfx_slice_path,
        )
        out_m4a.parent.mkdir(parents=True, exist_ok=True)
        loudness = assemble.run_two_pass_loudnorm(
            pre_master_wav,
            out_m4a,
            target_lufs=-14.0,
            target_tp=-1.0,
            target_lra=11.0,
            fast_draft=False,
        )

    return {
        "master_m4a": str(out_m4a),
        "total_duration_s": round(total_frames / float(SHORT_FPS), 4),
        "loudness": loudness,
        "music_strategy": str(music_info["strategy"]),
        "music_stem": str(music_info["stem"]),
        "music_phase_locked": bool(music_info["phase_locked"]),
        "sfx_mixed": sfx_slice_path is not None,
    }


def mux_short_mp4(
    raw_video_mp4: Path,
    master_audio_m4a: Path,
    out_mp4: Path,
    *,
    duration_s: float,
) -> dict[str, Any]:
    """Encode/mux final ``1080×1920 @ 30fps CFR bt709`` + AAC 48 kHz stereo 192k Short MP4."""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_mp4.with_name(f"{out_mp4.stem}.tmp.{os.getpid()}.mp4")
    try:
        _run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(raw_video_mp4),
                "-i",
                str(master_audio_m4a),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-vf",
                (
                    f"scale={SHORT_WIDTH_PX}:{SHORT_HEIGHT_PX}:flags=bicubic:"
                    "out_color_matrix=bt709:out_range=tv,"
                    "format=yuv420p,"
                    "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
                ),
                "-r",
                str(SHORT_FPS),
                "-fps_mode",
                "cfr",
                "-c:v",
                "libx264",
                "-profile:v",
                "high",
                "-level:v",
                "4.1",
                "-crf",
                "18",
                "-preset",
                "medium",
                "-g",
                "60",
                "-pix_fmt",
                "yuv420p",
                "-colorspace",
                "bt709",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-color_range",
                "tv",
                "-video_track_timescale",
                "30000",
                "-c:a",
                "aac",
                "-ar",
                str(assemble.MASTER_SAMPLE_RATE),
                "-ac",
                str(assemble.MASTER_CHANNELS),
                "-b:a",
                "192k",
                "-t",
                f"{duration_s:.6f}",
                "-shortest",
                "-movflags",
                "+faststart",
                str(tmp_mp4),
            ]
        )
        os.replace(tmp_mp4, out_mp4)
    except BaseException:
        tmp_mp4.unlink(missing_ok=True)
        raise

    return probe_short_mp4(out_mp4)


def probe_short_mp4(mp4_path: Path) -> dict[str, Any]:
    """Probe a compiled 9:16 Short MP4 with ``ffprobe``."""
    proc = _run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(mp4_path),
        ]
    )
    info = json.loads(proc.stdout)
    streams = info.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    a = next((s for s in streams if s.get("codec_type") == "audio"), {})
    return {
        "video_codec": str(v.get("codec_name") or ""),
        "video_profile": str(v.get("profile") or ""),
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "r_frame_rate": str(v.get("r_frame_rate") or ""),
        "pix_fmt": str(v.get("pix_fmt") or ""),
        "color_space": str(v.get("color_space") or ""),
        "color_primaries": str(v.get("color_primaries") or ""),
        "color_transfer": str(v.get("color_transfer") or ""),
        "video_duration_s": round(float(v.get("duration") or 0.0), 4),
        "audio_codec": str(a.get("codec_name") or ""),
        "audio_sample_rate": int(a.get("sample_rate") or 0),
        "audio_channels": int(a.get("channels") or 0),
        "audio_duration_s": round(float(a.get("duration") or 0.0), 4),
        "size_bytes": mp4_path.stat().st_size,
    }


# ---------------------------------------------------------------------------
# Upload Notes, Anti-#shorts Sanitization & Publish Pack Integration
# ---------------------------------------------------------------------------


def sanitize_short_tags(raw_tags: Sequence[str]) -> list[str]:
    """Strip banned ``#shorts`` / ``#short`` spam while preserving clean domain topic tags."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for tag in raw_tags:
        tok = re.sub(r"\s+", " ", str(tag or "").strip()).lstrip("#")
        if not tok:
            continue
        if (
            _BANNED_SHORTS_SPAM_RE.fullmatch(tok)
            or "short" == tok.lower()
            or "shorts" == tok.lower()
        ):
            continue
        key = tok.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(tok)
    return cleaned


def _format_mmss(seconds: int) -> str:
    sec = max(0, int(seconds))
    mins, rem = divmod(sec, 60)
    return f"{mins:02d}:{rem:02d}"


def write_shorts_upload_notes(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
    records: Sequence[ShortArtifactRecord],
    out_md: Path,
) -> Path:
    """Emit ``05_output/shorts/shorts_upload_notes.md`` (zero ``#shorts`` spam + Related Video funnel)."""
    out_md.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = [
        f"# YouTube Shorts Upload Notes — {storyboard.title}",
        "",
        (
            "> **Platform Policy Note:** YouTube automatically classifies vertical 9:16 videos under 3 minutes as Shorts. "
            "Do **NOT** add `#shorts` spam hashtags to titles or descriptions."
        ),
        "",
    ]
    for rec in records:
        ts_str = _format_mmss(rec.chapter_timestamp_s)
        clean_title = rec.title[:60].strip()
        clean_tags = sanitize_short_tags(rec.tags)
        tag_str = ", ".join(clean_tags) if clean_tags else "AI engineering, visual intuition"
        lines.extend(
            [
                f"## Short {rec.short_index:02d}: {clean_title}",
                "",
                f"- **Video File:** `{rec.mp4_path}` ({rec.duration_s:.1f}s, `1080×1920 @ 30fps bt709`)",
                f"- **Sidecar Captions (`.vtt`):** `{rec.vtt_path}` (upload in YouTube Studio Subtitles for search indexing & accessibility)",
                f"- **Safe-Zone QA Sheet:** `{rec.safezone_qa_png}` (`840×960` UI-clear box verified)",
                f"- **Suggested Title (`<= 60` chars):** `{clean_title}`",
                f"- **Topic Tags:** {tag_str}",
                f"- **Source Scene / Beats:** `{rec.scene_id}` (`{rec.beat_ids[0]}`..`{rec.beat_ids[-1]}`)",
                "",
                "### Related Video Studio Funnel Checklist",
                "",
                f"- [ ] In YouTube Studio → **Details → Related video**, link directly to the full lecture: **{storyboard.title}**",
                f"- [ ] Anchor pinned/follow-up context to chapter **{rec.chapter_title or storyboard.title}** (`{ts_str}` / `?t={rec.chapter_timestamp_s}`)",
                f"- [ ] Upload sidecar `{Path(rec.vtt_path).name}` alongside burned word-synced karaoke captions",
                "- [ ] Confirm zero `#shorts` hashtag spam in title/description",
                "",
            ]
        )

    out_md.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return out_md


def update_publish_pack_shorts_marker(
    workspace: Path,
    records: Sequence[ShortArtifactRecord],
) -> bool:
    """Populate ``<!-- CTL_SPEC3_SHORTS_LINKS -->`` inside ``05_output/youtube_publish_pack.md``."""
    pack_path = workspace / "05_output" / "youtube_publish_pack.md"
    if not pack_path.is_file() or not records:
        return False

    raw = pack_path.read_text(encoding="utf-8")
    snippet_lines = [
        SHORTS_BLOCK_START,
        "Vertical Shorts Highlights (Link via YouTube Studio Related Video):",
    ]
    for rec in records:
        ts_str = _format_mmss(rec.chapter_timestamp_s)
        snippet_lines.append(
            f"- Short {rec.short_index:02d}: {rec.title} ({rec.duration_s:.0f}s · jump {ts_str}) — `{rec.mp4_path}`"
        )
    snippet_lines.append(SHORTS_BLOCK_END)
    replacement = "\n".join(snippet_lines)

    if SHORTS_BLOCK_START in raw and SHORTS_BLOCK_END in raw:
        pattern = re.compile(
            re.escape(SHORTS_BLOCK_START) + r".*?" + re.escape(SHORTS_BLOCK_END),
            re.DOTALL,
        )
        updated = pattern.sub(replacement, raw, count=1)
    elif SHORTS_MARKER in raw:
        updated = raw.replace(SHORTS_MARKER, replacement, 1)
    else:
        return False

    pack_path.write_text(updated, encoding="utf-8", newline="\n")
    return True


# ---------------------------------------------------------------------------
# Workspace Asset & Experiment Resolution Helpers
# ---------------------------------------------------------------------------


def _load_workspace_experiments(workspace: Path) -> dict[str, schemas.ExperimentArtifact]:
    out: dict[str, schemas.ExperimentArtifact] = {}
    exp_dir = workspace / "02_pedagogy" / "experiments"
    if not exp_dir.is_dir():
        return out
    for json_path in sorted(exp_dir.glob("*.json")):
        try:
            art = run_experiments.load_and_verify_experiment(json_path)
            out[art.exp_id] = art
        except Exception as exc:  # noqa: BLE001
            logger.warning("Skipping unverified experiment %s: %s", json_path, exc)
    return out


def _find_plate_and_poses(
    workspace: Path,
    scene: schemas.StoryboardScene,
    beats: Sequence[Mapping[str, Any]],
) -> tuple[Path | None, list[Path]]:
    """Locate best candidate plate image (preferring RGBA transparent) & silhouette pose PNGs."""
    candidate_plates: list[Path] = []
    scene_assets_dir = workspace / "04_scenes" / scene.scene_id / "assets"
    if scene_assets_dir.is_dir():
        # Prefer explicit asset_refs on beats first
        referenced_ids: list[str] = []
        for bt in beats:
            sb: schemas.StoryboardBeat | None = bt.get("storyboard_beat")
            if sb is not None:
                referenced_ids.extend(sb.visual_track.asset_refs)
        for aid in referenced_ids:
            for ext in (".png", ".webp"):
                p = scene_assets_dir / f"{aid}{ext}"
                if p.is_file():
                    candidate_plates.append(p)
        for p in sorted(scene_assets_dir.glob("*.png")):
            if p not in candidate_plates and not p.name.endswith("_qa.png"):
                candidate_plates.append(p)

    # Check V6 canonical visual_bible plates as secondary fallback
    for vb_dir in (workspace.parent / "visual_bible", workspace / "visual_bible"):
        if vb_dir.is_dir():
            for name in (
                "ref_metaphor_object.png",
                "ref_world_campus.png",
                "ref_human_cast.png",
                "ref_backdrop_texture.png",
            ):
                p = vb_dir / name
                if p.is_file() and p not in candidate_plates:
                    candidate_plates.append(p)

    # Prefer RGBA transparent plate first
    chosen_plate: Path | None = None
    for p in candidate_plates:
        if is_transparent_rgba_plate(p):
            chosen_plate = p
            break
    if chosen_plate is None and candidate_plates:
        chosen_plate = candidate_plates[0]

    # Collect transparent silhouette poses (visual_bible/poses/*.png)
    poses: list[Path] = []
    for poses_dir in (
        workspace.parent / "visual_bible" / "poses",
        workspace / "visual_bible" / "poses",
    ):
        if poses_dir.is_dir():
            for p in sorted(poses_dir.glob("pose_*.png")):
                if is_transparent_rgba_plate(p):
                    poses.append(p)
            if poses:
                break

    return chosen_plate, poses


def _extract_span_words(
    beats: Sequence[Mapping[str, Any]],
    *,
    span_start_s: float,
    time_offset_s: float = 0.0,
) -> list[dict[str, Any]]:
    """Extract word timings from ``caption_words[]`` (falling back to ``words[]`` / text)."""
    words_out: list[dict[str, Any]] = []
    for bt in beats:
        cap_words = bt.get("caption_words") or []
        raw_words = bt.get("words") or []
        if cap_words:
            for item in cap_words:
                txt = str(item.get("text") or "").strip()
                if not txt:
                    continue
                s = max(0.0, float(item.get("start_s", 0.0)) - span_start_s + time_offset_s)
                e = max(s + 0.04, float(item.get("end_s", s + 0.2)) - span_start_s + time_offset_s)
                words_out.append({"text": txt, "start_s": round(s, 4), "end_s": round(e, 4)})
        elif raw_words:
            for item in raw_words:
                txt = str(item.get("word") or item.get("text") or "").strip()
                if not txt:
                    continue
                s = max(0.0, float(item.get("start_s", 0.0)) - span_start_s + time_offset_s)
                e = max(s + 0.04, float(item.get("end_s", s + 0.2)) - span_start_s + time_offset_s)
                words_out.append({"text": txt, "start_s": round(s, 4), "end_s": round(e, 4)})
        else:
            fallback_txt = str(bt.get("caption_text") or bt.get("spoken_text") or "").strip()
            toks = fallback_txt.split()
            if toks:
                sp_s = max(0.0, float(bt["speech_start_s"]) - span_start_s + time_offset_s)
                sp_e = max(sp_s + 0.2, float(bt["speech_end_s"]) - span_start_s + time_offset_s)
                step = (sp_e - sp_s) / len(toks)
                for idx, tok in enumerate(toks):
                    words_out.append(
                        {
                            "text": tok,
                            "start_s": round(sp_s + idx * step, 4),
                            "end_s": round(sp_s + (idx + 1) * step, 4),
                        }
                    )
    return words_out


def _build_short_sample_times(
    duration_s: float,
    karaoke_cues: Sequence[Mapping[str, Any]],
) -> list[float]:
    """Build QA sample timestamps: every 1.0s plus karaoke cue midpoints."""
    times: set[float] = {0.0, round(max(0.0, duration_s - 0.05), 3)}
    t = 0.0
    while t <= duration_s:
        times.add(round(t, 3))
        t += 1.0
    for cue in karaoke_cues:
        cs = float(cue["start_s"])
        ce = float(cue["end_s"])
        times.add(round(min(duration_s, (cs + ce) * 0.5), 3))
    return sorted(times)


# ---------------------------------------------------------------------------
# Single-Short Compilation & End-to-End Pipeline
# ---------------------------------------------------------------------------


def compile_single_short(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
    span: ShortBeatSpan,
    scene_entry: Mapping[str, Any],
    *,
    short_index: int,
    out_dir: Path,
    experiments_by_id: Mapping[str, schemas.ExperimentArtifact] | None = None,
    hook_tts: bool = False,
    hook_tts_client: Any | None = None,
    workers: int | None = None,
    renderer: render_assets.PlaywrightCardRenderer | None = None,
    theme: Any | None = None,
) -> ShortArtifactRecord:
    """Compile, QA-verify, master, and mux a single full-bleed 9:16 YouTube Short."""
    out_dir.mkdir(parents=True, exist_ok=True)
    resolved_theme = _coerce_shorts_theme(theme, workspace=workspace)
    resolved_polarity = str(resolved_theme["polarity"])
    tokens_dict = ctl_tokens.compile_tokens_dict(resolved_theme)
    plate_blend_mode = "multiply" if resolved_polarity == "light_paper" else "normal"

    scene: schemas.StoryboardScene = scene_entry["scene"]
    all_beats: list[dict[str, Any]] = list(scene_entry["beats"])
    beat_set = set(span.beat_ids)
    span_beats = [b for b in all_beats if b["beat_id"] in beat_set]
    if not span_beats:
        raise ShortsCompileError(f"No beats matched {span.beat_ids} in {scene.scene_id}")

    exps = experiments_by_id or {}
    linked_exp: schemas.ExperimentArtifact | None = None
    for ref in [scene.experiment_ref] + [
        b["storyboard_beat"].visual_track.experiment_ref
        for b in span_beats
        if b.get("storyboard_beat") is not None
    ]:
        if ref and ref in exps:
            linked_exp = exps[ref]
            break

    # Optional cold-open hook TTS (strictly locked Book Voice ID)
    hook_wav_path: Path | None = None
    hook_dur_s = 0.0
    hook_words: list[dict[str, Any]] = []
    tmp_hook_dir = tempfile.TemporaryDirectory(prefix="ctl_short_hook_")
    try:
        if hook_tts:
            hook_text = f"{span.hook_title}."
            hook_wav_path, hook_dur_s = synthesize_hook_tts(
                workspace,
                hook_text,
                Path(tmp_hook_dir.name) / "hook_tts.wav",
                client=hook_tts_client,
            )
            toks = hook_text.split()
            if toks and hook_dur_s > 0.0:
                step = hook_dur_s / len(toks)
                for idx, tok in enumerate(toks):
                    hook_words.append(
                        {
                            "text": tok,
                            "start_s": round(idx * step, 4),
                            "end_s": round((idx + 1) * step, 4),
                        }
                    )

        total_duration_s = round(span.duration_s + hook_dur_s, 4)

        # Build word-synced karaoke captions & sidecar VTT
        body_words = _extract_span_words(
            span_beats,
            span_start_s=span.start_s,
            time_offset_s=hook_dur_s,
        )
        all_words = hook_words + body_words
        karaoke_cues = build_karaoke_cues(all_words)
        base_stem = f"short_{short_index:02d}_{span.slug}"
        out_vtt = out_dir / f"{base_stem}.vtt"
        write_short_vtt(karaoke_cues, out_vtt)

        # Prepare plate using polarity-native compositing (multiply vs chalk_key) & poses
        plate_feathered = False
        lut_applied = False
        work_assets_dir = Path(tmp_hook_dir.name) / "short_assets"
        work_assets_dir.mkdir(parents=True, exist_ok=True)
        plate_src_url: str | None = None
        pose_src_urls: list[str] = []

        src_plate, src_poses = _find_plate_and_poses(workspace, scene, span_beats)
        if src_plate is not None:
            prepared_plate = work_assets_dir / "hero_plate_rgba.png"
            plate_info = prepare_short_plate_for_theme(
                src_plate,
                prepared_plate,
                theme=resolved_theme,
                feather_px=DEFAULT_FEATHER_PX,
            )
            plate_feathered = bool(plate_info["feathered"])
            plate_src_url = "https://ctl.local/scene/hero_plate_rgba.png"

        for p_idx, pose_p in enumerate(src_poses[:2]):
            dst_pose = work_assets_dir / f"pose_{p_idx}.png"
            shutil.copyfile(pose_p, dst_pose)
            pose_src_urls.append(f"https://ctl.local/scene/pose_{p_idx}.png")

        # Check optional Omni clip LUT hook (Gate 2 Hook 7.4)
        cube_path = render_scene.resolve_book_unifier_cube(workspace)
        scene_assets_dir = workspace / "04_scenes" / scene.scene_id / "assets"
        if cube_path is not None and scene_assets_dir.is_dir():
            omni_clips = sorted(scene_assets_dir.glob("*omni*.mp4"))
            if omni_clips:
                graded_omni = work_assets_dir / "omni_graded.mp4"
                lut_applied = apply_book_unifier_lut(omni_clips[0], graded_omni, cube_path)

        # Build template spec payload
        formula_tex = r"\kappa = \frac{P_o - P_e}{1 - P_e}"
        for bt in span_beats:
            sb = bt.get("storyboard_beat")
            if sb is not None and sb.visual_track.display_latex:
                formula_tex = sb.visual_track.display_latex[0].latex
                break

        spec_payload: dict[str, Any] = {
            "title": span.hook_title,
            "hook_title": span.hook_title,
            "kicker": span.kicker,
            "duration_s": total_duration_s,
            "theme_id": str(resolved_theme["theme_id"]),
            "polarity": resolved_polarity,
            "plate_blend_mode": plate_blend_mode,
            "accent_hex": str(resolved_theme["accents"]["primary"]),
            "secondary_accent_hex": str(resolved_theme["accents"]["secondary"]),
            "karaoke_cues": karaoke_cues,
            "plate_src": plate_src_url,
            "pose_srcs": pose_src_urls,
            "formula_tex": formula_tex,
        }
        if linked_exp is not None:
            spec_payload["traces"] = list(linked_exp.traces)
            spec_payload["series"] = dict(linked_exp.series)
            spec_payload["metrics"] = dict(linked_exp.metrics)
            if linked_exp.disclosure_note:
                spec_payload["disclosure_label"] = (
                    linked_exp.disclosure_note[:42]
                    if len(linked_exp.disclosure_note) > 42
                    else linked_exp.disclosure_note
                )

        compiled_html = compile_short_template(
            span.template,
            spec_payload,
            width_px=SHORT_WIDTH_PX,
            height_px=SHORT_HEIGHT_PX,
            workspace_dir=workspace,
            theme=resolved_theme,
            tokens=tokens_dict,
        )

        # Run automated DOM QA gates (SHORT_SAFE_BOX & SHORT_ART_COVERAGE) + render 1080x1920 MP4
        sample_times = _build_short_sample_times(total_duration_s, karaoke_cues)
        keyframe_t = round(min(total_duration_s * 0.5, max(0.25, total_duration_s * 0.35)), 3)
        raw_video_mp4 = Path(tmp_hook_dir.name) / f"{base_stem}_raw.mp4"
        raw_keyframe_png = Path(tmp_hook_dir.name) / f"{base_stem}_kf.png"
        out_qa_png = out_dir / f"short_{short_index:02d}_safezone_qa.png"

        qa_holder: dict[str, Any] = {}

        def _gate_c_short_qa(page: Any) -> dict[str, Any]:
            sb_rep = audit_short_safe_box(page, sample_times=sample_times)
            art_rep = audit_short_art_coverage(
                page,
                keyframe_t_s=keyframe_t,
                polarity=resolved_polarity,
                theme=resolved_theme,
            )
            qa_holder["safe_box"] = sb_rep
            qa_holder["art_coverage"] = art_rep
            return {
                "passed": bool(sb_rep["passed"] and art_rep["passed"]),
                "safe_box": sb_rep,
                "art_coverage": art_rep,
            }

        eff_workers = choose_short_worker_count(workers)
        render_assets.render_web_scene_sharded(
            compiled_html,
            out_mp4=raw_video_mp4,
            duration_s=total_duration_s,
            width_px=SHORT_WIDTH_PX,
            height_px=SHORT_HEIGHT_PX,
            fps=SHORT_FPS,
            tokens=tokens_dict,
            data=spec_payload,
            anchors={
                "scene_id": scene.scene_id,
                "fps": SHORT_FPS,
                "total_scene_duration_s": total_duration_s,
                "cues": {},
                "beats": [],
            },
            mode="render",
            scene_dir=work_assets_dir,
            workspace_dir=workspace,
            uses_webgl=False,
            max_workers=eff_workers,
            gate_c_fn=_gate_c_short_qa,
            out_keyframe_png=raw_keyframe_png,
            keyframe_t_s=keyframe_t,
            renderer=renderer,
            ffmpeg_crf=16,
            ffmpeg_preset="fast",
            ffmpeg_gop=60,
        )

        safe_box_qa = qa_holder.get("safe_box") or {"gate": "SHORT_SAFE_BOX", "passed": False}
        art_coverage_qa = qa_holder.get("art_coverage") or {
            "gate": "SHORT_ART_COVERAGE",
            "passed": False,
        }

        if raw_keyframe_png.is_file():
            render_safezone_qa_overlay(raw_keyframe_png, out_qa_png)

        if not safe_box_qa.get("passed"):
            raise ShortsQAGateError(
                f"SHORT_SAFE_BOX failed for {base_stem}: {safe_box_qa.get('violations')}"
            )
        if not art_coverage_qa.get("passed"):
            raise ShortsQAGateError(
                f"SHORT_ART_COVERAGE failed for {base_stem}: {art_coverage_qa.get('reasons')}"
            )

        # Master audio stems & mux final 1080x1920 @ 30fps CFR bt709 Short MP4
        master_m4a = Path(tmp_hook_dir.name) / f"{base_stem}_master.m4a"
        audio_res = master_short_audio(
            workspace,
            span=span,
            beats=span_beats,
            out_m4a=master_m4a,
            hook_wav=hook_wav_path,
            hook_duration_s=hook_dur_s,
            music_mood=scene.music_mood,
        )

        out_mp4 = out_dir / f"{base_stem}.mp4"
        probe_res = mux_short_mp4(
            raw_video_mp4,
            master_m4a,
            out_mp4,
            duration_s=audio_res["total_duration_s"],
        )

        raw_tags = list(scene.new_technical_terms) + [
            storyboard.book_id.replace("_", " "),
            span.kicker.lower(),
        ]
        clean_tags = sanitize_short_tags(raw_tags)

        rel_mp4 = (
            out_mp4.relative_to(workspace).as_posix()
            if out_mp4.is_relative_to(workspace)
            else str(out_mp4)
        )
        rel_vtt = (
            out_vtt.relative_to(workspace).as_posix()
            if out_vtt.is_relative_to(workspace)
            else str(out_vtt)
        )
        rel_qa = (
            out_qa_png.relative_to(workspace).as_posix()
            if out_qa_png.is_relative_to(workspace)
            else str(out_qa_png)
        )

        return ShortArtifactRecord(
            short_index=short_index,
            slug=span.slug,
            template=span.template,
            scene_id=span.scene_id,
            beat_ids=list(span.beat_ids),
            duration_s=round(float(audio_res["total_duration_s"]), 4),
            mp4_path=rel_mp4,
            vtt_path=rel_vtt,
            safezone_qa_png=rel_qa,
            title=span.hook_title[:60],
            tags=clean_tags,
            safe_box_qa=safe_box_qa,
            art_coverage_qa=art_coverage_qa,
            loudness=audio_res["loudness"],
            probe=probe_res,
            hook_tts_used=bool(hook_tts),
            music_strategy=str(audio_res["music_strategy"]),
            plate_feathered=plate_feathered,
            lut_applied=lut_applied,
            chapter_title=span.chapter_title,
            chapter_timestamp_s=span.chapter_timestamp_s,
        )
    finally:
        tmp_hook_dir.cleanup()


def compile_shorts(
    workspace: str | Path,
    *,
    select_spans: Sequence[str] | None = None,
    max_shorts: int = DEFAULT_MAX_SHORTS,
    min_duration_s: float = DEFAULT_MIN_DURATION_S,
    max_duration_s: float = DEFAULT_MAX_DURATION_S,
    template_override: str = "auto",
    hook_tts: bool = False,
    use_vlm_shortlist: bool = False,
    workers: int | None = None,
    dry_run: bool = False,
    vlm_client: Any | None = None,
    hook_tts_client: Any | None = None,
) -> dict[str, Any]:
    """Run full Milestone 3B discovery, optional VLM shortlist, 9:16 compilation, QA & packaging."""
    ws = Path(workspace).expanduser().resolve()
    sb_path = ws / "02_pedagogy" / "director_storyboard.json"
    if not sb_path.is_file():
        raise ShortsCompileError(f"director_storyboard.json not found at {sb_path}")
    storyboard = schemas.DirectorStoryboard.model_validate_json(sb_path.read_text(encoding="utf-8"))
    experiments = _load_workspace_experiments(ws)

    candidates, scene_timings = discover_short_candidates(
        ws,
        storyboard,
        min_duration_s=min_duration_s,
        max_duration_s=max_duration_s,
        select_spans=select_spans,
        max_shorts=max_shorts,
        template_override=template_override,
        experiments_by_id=experiments,
    )

    vlm_report: dict[str, Any] = {"invoked": False, "cutoff": VLM_HOOK_STRENGTH_CUTOFF}
    if use_vlm_shortlist and len(candidates) > max_shorts and not dry_run:
        active_client = vlm_client if vlm_client is not None else gemini_qa.make_v1beta_client()
        selected_spans, vlm_report = shortlist_candidates_with_vlm(
            candidates,
            scene_timings=scene_timings,
            client=active_client,
            max_shorts=max_shorts,
            cutoff=VLM_HOOK_STRENGTH_CUTOFF,
        )
    else:
        selected_spans = candidates[: max(1, max_shorts)]

    if dry_run:
        return {
            "dry_run": True,
            "workspace": str(ws),
            "worker_cap": choose_short_worker_count(workers),
            "candidates_found": len(candidates),
            "selected": [s.model_dump(mode="json") for s in selected_spans],
            "vlm_shortlist": vlm_report,
        }

    if not selected_spans:
        raise ShortsCompileError(
            f"No eligible Short beat clusters found in [{min_duration_s:.1f}s, {max_duration_s:.1f}s]. "
            "Pass --select sXX_bYY:sXX_bZZ or adjust --min-duration-s."
        )

    out_dir = ws / "05_output" / "shorts"
    out_dir.mkdir(parents=True, exist_ok=True)
    scene_entry_by_id = {st["scene"].scene_id: st for st in scene_timings}

    records: list[ShortArtifactRecord] = []
    renderer = render_assets.PlaywrightCardRenderer()
    try:
        for idx, span in enumerate(selected_spans, start=1):
            rec = compile_single_short(
                ws,
                storyboard,
                span,
                scene_entry_by_id[span.scene_id],
                short_index=idx,
                out_dir=out_dir,
                experiments_by_id=experiments,
                hook_tts=hook_tts,
                hook_tts_client=hook_tts_client,
                workers=workers,
                renderer=renderer,
            )
            records.append(rec)
    finally:
        renderer.close()

    upload_notes_path = out_dir / "shorts_upload_notes.md"
    write_shorts_upload_notes(ws, storyboard, records, upload_notes_path)
    pack_updated = update_publish_pack_shorts_marker(ws, records)

    manifest = ShortsManifest(
        workspace=str(ws),
        shorts=records,
        upload_notes_path=upload_notes_path.relative_to(ws).as_posix(),
        publish_pack_updated=pack_updated,
        created_at=datetime.now(UTC),
    )
    manifest_path = out_dir / "shorts_manifest.json"
    schemas.save_json_atomic(manifest_path, manifest)

    return {
        "dry_run": False,
        "workspace": str(ws),
        "manifest_path": str(manifest_path),
        "upload_notes_path": str(upload_notes_path),
        "publish_pack_updated": pack_updated,
        "vlm_shortlist": vlm_report,
        "shorts": [r.model_dump(mode="json") for r in records],
    }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Compile full-bleed 9:16 YouTube Shorts with strict 840x960 UI-clear safe-box QA."
    )
    p.add_argument("--workspace", required=True, help="Path to chapter workspace directory")
    p.add_argument(
        "--select",
        action="append",
        default=None,
        help="Explicit beat span(s), e.g. s03_b05:s03_b06 (repeatable or comma-separated)",
    )
    p.add_argument(
        "--max-shorts",
        type=int,
        default=DEFAULT_MAX_SHORTS,
        help=f"Maximum Shorts to compile (default: {DEFAULT_MAX_SHORTS})",
    )
    p.add_argument(
        "--min-duration-s",
        type=float,
        default=DEFAULT_MIN_DURATION_S,
        help=f"Minimum auto-discovered Short duration in seconds (default: {DEFAULT_MIN_DURATION_S})",
    )
    p.add_argument(
        "--max-duration-s",
        type=float,
        default=DEFAULT_MAX_DURATION_S,
        help=f"Maximum Short duration in seconds (default: {DEFAULT_MAX_DURATION_S})",
    )
    p.add_argument(
        "--template",
        choices=("auto", *SHORT_TEMPLATES),
        default="auto",
        help="Force a specific 9:16 Short template or 'auto'",
    )
    p.add_argument(
        "--hook-tts",
        action="store_true",
        help="Synthesize a 2.5-3.5s cold-open hook strictly on the locked Book Voice ID",
    )
    p.add_argument(
        "--use-vlm-shortlist",
        action="store_true",
        help="Rank >3 candidates via gemini_qa.run_decision_triage() (cutoff >= 0.70)",
    )
    p.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Playwright frame sharding workers (auto-capped at 2 on <= 8 GiB RAM hosts)",
    )
    p.add_argument("--dry-run", action="store_true", help="Discover and print Short plan only")
    p.add_argument("--json", action="store_true", dest="json_output", help="Emit JSON summary")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    try:
        result = compile_shorts(
            args.workspace,
            select_spans=args.select,
            max_shorts=args.max_shorts,
            min_duration_s=args.min_duration_s,
            max_duration_s=args.max_duration_s,
            template_override=args.template,
            hook_tts=bool(args.hook_tts),
            use_vlm_shortlist=bool(args.use_vlm_shortlist),
            workers=args.workers,
            dry_run=bool(args.dry_run),
        )
    except Exception as exc:  # noqa: BLE001
        if args.json_output:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        print(json.dumps({"ok": True, **result}, indent=2))
    else:
        if result.get("dry_run"):
            print(
                f"[dry-run] Found {result['candidates_found']} candidate(s), "
                f"selected {len(result['selected'])} (worker_cap={result['worker_cap']})"
            )
            for item in result["selected"]:
                print(
                    f"  - {item['scene_id']} {item['beat_ids'][0]}:{item['beat_ids'][-1]} "
                    f"({item['duration_s']:.1f}s, {item['template']}, score={item['score']})"
                )
        else:
            print(f"Compiled {len(result['shorts'])} YouTube Short(s) -> {result['manifest_path']}")
            for s in result["shorts"]:
                print(
                    f"  - Short {s['short_index']:02d}: {s['mp4_path']} "
                    f"({s['duration_s']:.1f}s, safe_box=PASS, art_coverage=PASS)"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
