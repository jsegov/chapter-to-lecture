"""Isolated ManimCE v0.22.1 scene renderer, color-grade encoder & 3x3 QA sheet builder (Stage 5).

Key invariants:
  - Pre-flight stdlib AST gate (``lint_scene.lint_file``) before spawning Manim.
  - Strictly isolated ``04_scenes/<scene_id>/.manim_media/{draft_480p15,final_1080p30}/``.
  - Manim fast near-lossless intermediate (``crf=10, preset=ultrafast, --disable_caching``)
    -> single-pass FFmpeg ``eq=saturation=1.30`` + canonical H.264 stream normalization.
  - Programmatic ``ffprobe`` stream verification -> ``render_meta.json`` (Pydantic ``RenderMeta``).
  - 3x3 Code2Video coordinate-grid ``qa_contact_sheet.png`` generation.
  - Parallel ``ProcessPoolExecutor`` batching with atomic parent-only ``project.json`` merge.
  - RITL-DOC traceback enrichment for ``AttributeError`` / ``TypeError`` / ``NameError``.

CLI usage:
    python render_scene.py --workspace <dir> --scenes all|<ids> --quality draft|final
        [--workers 3] [--saturation 1.30] [--skip-qa-sheet] [--strict-timing] [--force] [--json]
"""

from __future__ import annotations

import argparse
import ast
import concurrent.futures
import contextlib
import inspect
import io
import json
import multiprocessing
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import lint_scene
from schemas import (
    RenderMeta,
    StreamSpec,
    compute_assets_bundle_hash,
    compute_render_input_hash,
    file_sha256,
    load_project_manifest,
    save_json_atomic,
    save_project_manifest,
)

# ---------------------------------------------------------------------------
# Constants & Quality Profiles
# ---------------------------------------------------------------------------

QUALITY_PROFILES: dict[str, dict[str, Any]] = {
    "draft": {
        "tier_name": "draft_480p15",
        "width": 854,
        "height": 480,
        "fps": 15,
        "manim_crf": 18,
        "ffmpeg_crf": 23,
        "ffmpeg_preset": "veryfast",
        "level": "3.1",
        "gop": 30,
        "timescale": 15000,
        "timeout_s": 180,
        "mp4_name": "draft_480p15.mp4",
    },
    "final": {
        "tier_name": "final_1080p30",
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "manim_crf": 10,
        "ffmpeg_crf": 18,
        "ffmpeg_preset": "medium",
        "level": "4.1",
        "gop": 60,
        "timescale": 30000,
        "timeout_s": 600,
        "mp4_name": "final_1080p30.mp4",
    },
}

MANIM_FRAME_W = 14.2222222222
MANIM_FRAME_H = 8.0
SAFE_X_MIN, SAFE_X_MAX = -6.60, 6.60
SAFE_Y_MIN, SAFE_Y_MAX = -2.85, 3.55
CAPTION_Y_MAX = -2.90


def resolve_plugin_root() -> Path:
    for env_var in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        root = os.environ.get(env_var)
        if root and Path(root).is_dir():
            return Path(root).resolve()
    return Path(__file__).resolve().parents[3]


def _get_manim_version() -> str:
    try:
        import manim

        return str(getattr(manim, "__version__", "0.22.1"))
    except ImportError:
        return "unknown"


# ---------------------------------------------------------------------------
# AST Scene Class Discovery & RITL-DOC Traceback Enrichment
# ---------------------------------------------------------------------------


def discover_scene_class(scene_py: Path) -> str:
    """Discover the ``LectureScene`` (or ``Scene``) subclass defined in ``scene.py``.

    Transitively tracks indirect subclasses defined in the same module (for example,
    ``class _Base(LectureScene)`` -> ``class Scene01(_Base)``).
    """
    tree = ast.parse(scene_py.read_text(encoding="utf-8"), filename=str(scene_py))
    class_defs = [node for node in tree.body if isinstance(node, ast.ClassDef)]

    def _base_names(cls_node: ast.ClassDef) -> set[str]:
        names: set[str] = set()
        for b in cls_node.bases:
            if isinstance(b, ast.Name):
                names.add(b.id)
            elif isinstance(b, ast.Attribute):
                names.add(b.attr)
        return names

    lecture_set: set[str] = {"LectureScene"}
    fallback_set: set[str] = {"MovingCameraScene", "Scene", "ZoomedScene"}

    changed = True
    while changed:
        changed = False
        for node in class_defs:
            bases = _base_names(node)
            if node.name not in lecture_set and (bases & lecture_set):
                lecture_set.add(node.name)
                fallback_set.discard(node.name)
                changed = True
            elif (
                node.name not in lecture_set
                and node.name not in fallback_set
                and (bases & fallback_set)
            ):
                fallback_set.add(node.name)
                changed = True

    lecture_classes = [node.name for node in class_defs if node.name in lecture_set]
    fallback_classes = [node.name for node in class_defs if node.name in fallback_set]

    all_parent_names: set[str] = set()
    for node in class_defs:
        all_parent_names.update(_base_names(node))

    def _pick_best(candidates: list[str]) -> str | None:
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        leaves = [c for c in candidates if c not in all_parent_names]
        pool = leaves or candidates
        public_pool = [c for c in pool if not c.startswith("_")]
        final_pool = public_pool or pool
        return final_pool[-1]

    chosen = _pick_best(lecture_classes) or _pick_best(fallback_classes)
    if chosen is not None:
        return chosen
    raise ValueError(f"No LectureScene/Scene subclass found in {scene_py}")


_ERR_ATTR_RE = re.compile(
    r"AttributeError:\s*'([A-Za-z_][A-Za-z0-9_]*)'\s*object has no attribute\s*'([A-Za-z_][A-Za-z0-9_]*)'"
)
_ERR_NAME_RE = re.compile(r"NameError:\s*name\s*'([A-Za-z_][A-Za-z0-9_]*)'\s*is not defined")
_ERR_TYPE_RE = re.compile(r"TypeError:\s*([A-Za-z_][A-Za-z0-9_.]*)\(\)")


def build_ritl_docstring_hint(stderr_text: str) -> str | None:
    """Inspect ManimCE / ``lecture_kit`` signatures & docstrings for common traceback errors."""
    if not stderr_text:
        return None
    modules: list[tuple[str, Any]] = []
    for mod_name in ("lecture_kit", "manim"):
        with contextlib.suppress(ImportError):
            modules.append((mod_name, __import__(mod_name)))

    def _lookup_symbol(sym: str) -> str | None:
        parts = sym.split(".")
        for mod_name, mod in modules:
            obj: Any = mod
            ok = True
            for part in parts:
                if hasattr(obj, part):
                    obj = getattr(obj, part)
                else:
                    ok = False
                    break
            if ok and obj is not None:
                try:
                    sig = str(inspect.signature(obj))
                except (TypeError, ValueError):
                    sig = ""
                doc = (inspect.getdoc(obj) or "").splitlines()
                summary = "\n".join(doc[:6])
                return f"{mod_name}.{sym}{sig}\n{summary}".strip()
        return None

    m_attr = _ERR_ATTR_RE.search(stderr_text)
    if m_attr:
        cls_name, bad_attr = m_attr.group(1), m_attr.group(2)
        for mod_name, mod in modules:
            cls = getattr(mod, cls_name, None)
            if cls is not None:
                public = [a for a in dir(cls) if not a.startswith("_")]
                close = [
                    a
                    for a in public
                    if bad_attr.lower() in a.lower() or a.lower() in bad_attr.lower()
                ]
                hint_info = _lookup_symbol(cls_name) or f"{mod_name}.{cls_name}"
                return (
                    f"{hint_info}\nNo attribute `{bad_attr}`. "
                    f"Related attributes: {', '.join(close[:10]) or ', '.join(public[:12])}"
                )

    m_type = _ERR_TYPE_RE.search(stderr_text)
    if m_type:
        sym = m_type.group(1)
        hint = _lookup_symbol(sym)
        if hint:
            return hint

    m_name = _ERR_NAME_RE.search(stderr_text)
    if m_name:
        missing = m_name.group(1)
        for mod_name, mod in modules:
            exports = [a for a in dir(mod) if not a.startswith("_")]
            close = [
                a for a in exports if missing.lower() in a.lower() or a.lower() in missing.lower()
            ]
            if close:
                return f"`{missing}` not defined. Did you mean in `{mod_name}`: {', '.join(close[:8])}?"

    return None


# ---------------------------------------------------------------------------
# FFprobe Stream Inspection & FFmpeg Normalization
# ---------------------------------------------------------------------------


def probe_video_stream(mp4_path: Path) -> StreamSpec:
    """Run ``ffprobe`` on ``mp4_path`` and return a validated ``StreamSpec``."""
    ffprobe_bin = shutil.which("ffprobe") or "ffprobe"
    res = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(mp4_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(res.stdout)
    streams = info.get("streams") or []
    vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if vstream is None:
        raise RuntimeError(f"No video stream found in {mp4_path}")
    has_audio = any(s.get("codec_type") == "audio" for s in streams)

    r_fps = str(vstream.get("r_frame_rate") or vstream.get("avg_frame_rate") or "30/1")
    if "/" in r_fps:
        num, den = r_fps.split("/", 1)
        fps_val = float(num) / max(float(den), 1.0)
    else:
        fps_val = float(r_fps)

    tb = str(vstream.get("time_base") or "1/30000")
    timescale = int(tb.split("/", 1)[1]) if "/" in tb else 30000

    dur_raw = vstream.get("duration") or (info.get("format") or {}).get("duration") or 0.0
    duration_s = round(float(dur_raw), 4)
    nb_frames_raw = vstream.get("nb_frames")
    frame_count = (
        int(nb_frames_raw)
        if nb_frames_raw and str(nb_frames_raw).isdigit()
        else round(duration_s * fps_val)
    )

    return StreamSpec(
        codec=str(vstream.get("codec_name", "h264")),
        profile=str(vstream.get("profile", "High")),
        level=int(vstream.get("level", 41)),
        width=int(vstream["width"]),
        height=int(vstream["height"]),
        fps=round(fps_val, 4),
        pix_fmt=str(vstream.get("pix_fmt", "yuv420p")),
        video_track_timescale=timescale,
        color_space=str(vstream.get("color_space") or "bt709"),
        has_audio=has_audio,
        duration_s=duration_s,
        frame_count=frame_count,
    )


def _normalize_video_with_ffmpeg(
    raw_mp4: Path,
    out_mp4: Path,
    *,
    profile: dict[str, Any],
    saturation: float,
) -> StreamSpec:
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    tmp_mp4 = out_mp4.with_name(f"{out_mp4.stem}.tmp.{os.getpid()}.mp4")
    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(raw_mp4),
        "-vf",
        f"eq=saturation={saturation:.2f},format=yuv420p",
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-level:v",
        str(profile["level"]),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(profile["fps"]),
        "-fps_mode",
        "cfr",
        "-crf",
        str(profile["ffmpeg_crf"]),
        "-preset",
        str(profile["ffmpeg_preset"]),
        "-g",
        str(profile["gop"]),
        "-keyint_min",
        str(profile["gop"]),
        "-sc_threshold",
        "0",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-video_track_timescale",
        str(profile["timescale"]),
        "-an",
        "-movflags",
        "+faststart",
        str(tmp_mp4),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg normalization failed (rc={res.returncode}):\n{res.stderr}")
        os.replace(tmp_mp4, out_mp4)
    except BaseException:
        tmp_mp4.unlink(missing_ok=True)
        raise

    return probe_video_stream(out_mp4)


# ---------------------------------------------------------------------------
# 3x3 Visual Anchor-Grid Contact-Sheet Generator (`qa_contact_sheet.png`)
# ---------------------------------------------------------------------------


def extract_keyframes(
    scene_py: Path,
    mp4_path: Path,
    timestamps: list[float],
) -> list[Image.Image]:
    """Pluggable keyframe extractor (v1: fast FFmpeg input-seeking)."""
    _ = scene_py  # Reserved for ManimCE v0.30 Manager.evaluate(frame_times=...) seam
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    frames: list[Image.Image] = []
    for ts in timestamps:
        t_clamped = max(0.0, float(ts))
        res = subprocess.run(
            [
                ffmpeg_bin,
                "-v",
                "error",
                "-ss",
                f"{t_clamped:.3f}",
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
            check=False,
        )
        if res.returncode == 0 and res.stdout:
            with Image.open(io.BytesIO(res.stdout)) as im:
                frames.append(im.convert("RGB"))
        else:
            frames.append(Image.new("RGB", (640, 360), (13, 17, 23)))
    return frames


def _load_pil_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    fonts_dir = resolve_plugin_root() / "assets" / "fonts"
    for name in ("Inter-SemiBold.ttf", "Inter-Regular.ttf", "JetBrainsMonoNL-Regular.ttf"):
        cand = fonts_dir / name
        if cand.is_file():
            try:
                return ImageFont.truetype(str(cand), size=size)
            except OSError:
                pass
    return ImageFont.load_default()


def _manim_to_tile_px(mx: float, my: float, tile_w: int, tile_h: int) -> tuple[int, int]:
    u = (mx + MANIM_FRAME_W / 2.0) / MANIM_FRAME_W
    v = (MANIM_FRAME_H / 2.0 - my) / MANIM_FRAME_H
    return round(u * tile_w), round(v * tile_h)


def _annotate_tile(
    frame: Image.Image,
    *,
    tile_index: int,
    beat_id: str,
    timestamp_s: float,
    geo_status: str,
    geo_ok: bool,
    tile_w: int = 640,
    tile_h: int = 360,
) -> Image.Image:
    base = frame.resize((tile_w, tile_h), Image.Resampling.BICUBIC).convert("RGBA")
    overlay = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font_small = _load_pil_font(10)
    font_hdr = _load_pil_font(11)
    hdr_h = 18  # Maps to y in [3.60, 4.00], strictly above TOP_HEADER (y_max=3.60)

    # Coordinate ruler grid every 2.0 Manim units
    for gx in (-6, -4, -2, 0, 2, 4, 6):
        px, _ = _manim_to_tile_px(gx, 0.0, tile_w, tile_h)
        draw.line([(px, hdr_h), (px, tile_h)], fill=(255, 255, 255, 42), width=1)
        draw.text(
            (px + 2, tile_h - 13),
            f"{gx:+d}" if gx else "0",
            fill=(200, 200, 200, 150),
            font=font_small,
        )
    for gy in (-2, 0, 2):
        _, py = _manim_to_tile_px(0.0, gy, tile_w, tile_h)
        draw.line([(0, py), (tile_w, py)], fill=(255, 255, 255, 42), width=1)
        draw.text(
            (3, py + 2), f"{gy:+d}" if gy else "0", fill=(200, 200, 200, 150), font=font_small
        )

    # Dashed cyan SAFE_FRAME boundary
    sx0, sy0 = _manim_to_tile_px(SAFE_X_MIN, SAFE_Y_MAX, tile_w, tile_h)
    sx1, sy1 = _manim_to_tile_px(SAFE_X_MAX, SAFE_Y_MIN, tile_w, tile_h)
    cyan = (88, 196, 221, 180)
    dash = 8
    for x in range(sx0, sx1, dash * 2):
        draw.line([(x, sy0), (min(x + dash, sx1), sy0)], fill=cyan, width=1)
        draw.line([(x, sy1), (min(x + dash, sx1), sy1)], fill=cyan, width=1)
    for y in range(sy0, sy1, dash * 2):
        draw.line([(sx0, y), (sx0, min(y + dash, sy1))], fill=cyan, width=1)
        draw.line([(sx1, y), (sx1, min(y + dash, sy1))], fill=cyan, width=1)

    # Faint red hatched BOTTOM_CAPTION_SAFE strip
    _, cap_y0 = _manim_to_tile_px(0.0, CAPTION_Y_MAX, tile_w, tile_h)
    draw.rectangle([(0, cap_y0), (tile_w, tile_h)], fill=(252, 98, 85, 40))
    for hx in range(-tile_h, tile_w, 16):
        draw.line([(hx, tile_h), (hx + (tile_h - cap_y0), cap_y0)], fill=(252, 98, 85, 75), width=1)
    draw.text((tile_w - 96, cap_y0 + 4), "CAPTION SAFE", fill=(252, 98, 85, 220), font=font_small)

    # Top header status bar (18px, above TOP_HEADER)
    draw.rectangle([(0, 0), (tile_w, hdr_h)], fill=(0, 0, 0, 215))
    status_color = (131, 193, 103, 255) if geo_ok else (252, 98, 85, 255)
    left_txt = f"[#{tile_index}] {beat_id} | t={timestamp_s:.2f}s | "
    draw.text((6, 2), left_txt, fill=(240, 246, 252, 255), font=font_hdr)
    bbox = draw.textbbox((6, 2), left_txt, font=font_hdr)
    draw.text((bbox[2], 2), geo_status, fill=status_color, font=font_hdr)

    # Crisp tile border
    draw.rectangle([(0, 0), (tile_w - 1, tile_h - 1)], outline=(48, 54, 61, 255), width=1)
    return Image.alpha_composite(base, overlay).convert("RGB")


def generate_contact_sheets(
    scene_py: Path,
    mp4_path: Path,
    scene_dir: Path,
    *,
    duration_s: float,
    geometry_report: dict[str, Any],
    audio_manifest: dict[str, Any] | None,
    workspace: Path,
) -> list[str]:
    """Generate 1920x1080 3x3 visual anchor-grid contact sheet(s)."""
    samples: list[tuple[str, float]] = []
    beat_ts = geometry_report.get("beat_timestamps_s") or []
    if beat_ts:
        for b in beat_ts:
            bid = str(b.get("beat_id", "beat"))
            start_s = float(b.get("start_s", 0.0))
            end_s = float(b.get("end_s", start_s))
            climax_s = float(b.get("climax_s", max(start_s, end_s - 0.15)))
            if end_s - start_s > 12.0:
                samples.append((f"{bid}_mid", (start_s + end_s) / 2.0))
            samples.append((bid, climax_s))
    elif audio_manifest and audio_manifest.get("beats"):
        for b in audio_manifest["beats"]:
            bid = str(b["beat_id"])
            start_s = float(b["timeline_start_s"])
            end_s = float(b["timeline_end_s"])
            climax_s = max(start_s, float(b.get("speech_end_s", end_s)) - 0.15)
            if end_s - start_s > 12.0:
                samples.append((f"{bid}_mid", (start_s + end_s) / 2.0))
            samples.append((bid, climax_s))

    if not samples:
        n_default = 3 if duration_s >= 1.0 else 1
        for i in range(n_default):
            frac = (i + 0.5) / n_default
            samples.append((f"frame_{i + 1}", max(0.0, duration_s * frac)))

    max_ts = max(0.0, duration_s - 0.05)
    clamped_ts = [min(max(0.0, ts), max_ts) for _, ts in samples]
    frames = extract_keyframes(scene_py, mp4_path, clamped_ts)

    violations = [
        v for v in (geometry_report.get("violations") or []) if v.get("severity") == "ERROR"
    ]

    sheet_paths: list[str] = []
    sheet_w, sheet_h = 1920, 1080
    tile_w, tile_h = 640, 360

    for old_sheet in scene_dir.glob("qa_contact_sheet*.png"):
        old_sheet.unlink(missing_ok=True)

    for page_idx in range(0, len(samples), 9):
        chunk_samples = samples[page_idx : page_idx + 9]
        chunk_frames = frames[page_idx : page_idx + 9]
        sheet = Image.new("RGB", (sheet_w, sheet_h), (8, 11, 16))
        for local_idx, ((bid, ts), frame) in enumerate(
            zip(chunk_samples, chunk_frames, strict=True)
        ):
            base_bid = bid.removesuffix("_mid")
            beat_errs = [
                v
                for v in violations
                if str(v.get("label", "")).startswith(base_bid)
                or abs(float(v.get("time_s", -999.0)) - ts) <= 0.5
            ]
            if beat_errs:
                codes = sorted({str(v.get("code", "ERR")) for v in beat_errs})
                geo_status = f"GEO: {len(beat_errs)} {codes[0]}"
                geo_ok = False
            else:
                geo_status = "GEO: OK"
                geo_ok = True
            tile = _annotate_tile(
                frame,
                tile_index=page_idx + local_idx + 1,
                beat_id=bid,
                timestamp_s=ts,
                geo_status=geo_status,
                geo_ok=geo_ok,
                tile_w=tile_w,
                tile_h=tile_h,
            )
            col = local_idx % 3
            row = local_idx // 3
            sheet.paste(tile, (col * tile_w, row * tile_h))

        suffix = "" if page_idx == 0 else f"_{(page_idx // 9) + 1}"
        out_path = scene_dir / f"qa_contact_sheet{suffix}.png"
        tmp_png = out_path.with_name(f"{out_path.stem}.tmp.{os.getpid()}.png")
        try:
            sheet.save(tmp_png, format="PNG")
            os.replace(tmp_png, out_path)
        except BaseException:
            tmp_png.unlink(missing_ok=True)
            raise
        try:
            sheet_paths.append(out_path.resolve().relative_to(workspace.resolve()).as_posix())
        except ValueError:
            sheet_paths.append(out_path.as_posix())

    return sheet_paths


# ---------------------------------------------------------------------------
# Single-Scene Worker (Never Mutates project.json Directly!)
# ---------------------------------------------------------------------------


def _find_manim_intermediate_mp4(media_dir: Path, scene_class: str) -> Path:
    candidates = sorted(
        media_dir.rglob(f"{scene_class}.mp4"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    # Exclude partial_movie_files
    full_videos = [p for p in candidates if "partial_movie_files" not in p.parts]
    if full_videos:
        return full_videos[0]
    any_mp4 = [
        p
        for p in sorted(media_dir.rglob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        if "partial_movie_files" not in p.parts
    ]
    if any_mp4:
        return any_mp4[0]
    raise FileNotFoundError(f"Manim did not produce an output MP4 under {media_dir}")


def _tier_render_meta_path(scene_dir: Path, quality: str) -> Path:
    """Return tier-scoped metadata path (``render_meta_draft.json`` / ``render_meta_final.json``)."""
    return scene_dir / f"render_meta_{quality}.json"


def _scene_needs_asset_build(
    workspace: Path,
    scene_entry: dict[str, Any],
    *,
    symbol_palette: dict[str, Any],
    fonts_hash: str | None = None,
) -> bool:
    """Return True if any declared storyboard asset for ``scene_entry`` is missing or stale."""
    assets = scene_entry.get("assets") or []
    if not assets:
        return False
    scene_id = str(scene_entry["scene_id"])
    assets_dir = workspace / "04_scenes" / scene_id / "assets"
    index_path = assets_dir / "asset_index.json"
    if not index_path.is_file():
        return True
    try:
        idx_data = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True
    if not isinstance(idx_data, dict):
        return True
    indexed_assets = idx_data.get("assets")
    if not isinstance(indexed_assets, dict):
        return True

    import render_assets

    t_dir = render_assets.resolve_templates_dir()
    f_hash = (
        fonts_hash
        if fonts_hash is not None
        else render_assets._compute_font_dir_hash(render_assets.resolve_fonts_dir())
    )
    for asset in assets:
        aid = str(asset["asset_id"])
        if (
            not (assets_dir / f"{aid}.png").is_file()
            or not (assets_dir / f"{aid}.anchors.json").is_file()
        ):
            return True
        rec = indexed_assets.get(aid)
        if not isinstance(rec, dict):
            return True
        expected_spec_hash = render_assets.compute_asset_spec_hash(
            {
                "producer": str(asset["producer"]),
                "template": asset.get("template"),
                "spec": dict(asset.get("spec") or {}),
                "width_px": int(asset.get("width_px", 1200)),
                "dpr": int(asset.get("dpr", 3)),
            },
            template_sha256=render_assets._template_file_hash(
                str(asset["producer"]), asset.get("template"), t_dir
            ),
            symbol_palette=symbol_palette,
            fonts_sha256=f_hash,
        )
        if rec.get("spec_hash") != expected_spec_hash:
            return True
    return False


def _prebuild_missing_scene_assets(workspace: Path, scene_ids: list[str]) -> list[str]:
    """Compile missing/stale storyboard assets once in parent before spawning workers."""
    storyboard_path = workspace / "02_pedagogy" / "director_storyboard.json"
    if not storyboard_path.is_file():
        return []
    try:
        sb = json.loads(storyboard_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    scenes_by_id = {str(s["scene_id"]): s for s in (sb.get("scenes") or []) if s.get("scene_id")}
    symbol_palette = sb.get("symbol_palette") or {}
    fonts_hash: str | None = None
    missing_ids: list[str] = []
    for sid in scene_ids:
        scene_py = workspace / "04_scenes" / sid / "scene.py"
        audio_manifest_path = workspace / "03_audio" / f"{sid}_audio_manifest.json"
        if not scene_py.is_file() or not audio_manifest_path.is_file():
            continue
        sc = scenes_by_id.get(sid)
        if not sc or not sc.get("assets"):
            continue
        if fonts_hash is None:
            import render_assets

            fonts_hash = render_assets._compute_font_dir_hash(render_assets.resolve_fonts_dir())
        if _scene_needs_asset_build(
            workspace, sc, symbol_palette=symbol_palette, fonts_hash=fonts_hash
        ):
            missing_ids.append(sid)

    if missing_ids:
        import render_assets

        render_assets.render_workspace_assets(
            workspace,
            scenes_arg=",".join(missing_ids),
            update_project=True,
        )
    return missing_ids


def _ensure_scene_assets(
    workspace: Path,
    scene_id: str,
    *,
    update_project: bool = False,
) -> None:
    storyboard_path = workspace / "02_pedagogy" / "director_storyboard.json"
    if not storyboard_path.is_file():
        return
    try:
        sb = json.loads(storyboard_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    sc = next((s for s in (sb.get("scenes") or []) if s.get("scene_id") == scene_id), None)
    if not sc or not sc.get("assets"):
        return
    symbol_palette = sb.get("symbol_palette") or {}
    if _scene_needs_asset_build(workspace, sc, symbol_palette=symbol_palette):
        import render_assets

        render_assets.render_workspace_assets(
            workspace,
            scenes_arg=scene_id,
            update_project=update_project,
        )


def render_single_scene(
    workspace_str: str,
    scene_id: str,
    *,
    quality: str = "draft",
    saturation: float = 1.30,
    skip_qa_sheet: bool = False,
    strict_timing: bool = False,
    force: bool = False,
    math_engine: str = "typst",
    ensure_assets: bool = True,
) -> dict[str, Any]:
    """Render one scene inside its isolated ``.manim_media/<tier>/`` directory.

    Writes ONLY per-scene artifacts (MP4, ``render_meta_<tier>.json``, ``render_meta.json``,
    ``qa_contact_sheet.png``, plus ``geometry_report.json`` and ``actual_beat_offsets.json``
    via ``LectureScene``). Never mutates ``project.json``.
    """
    t0 = time.monotonic()
    workspace = Path(workspace_str).resolve()
    profile = QUALITY_PROFILES[quality]
    tier_name = str(profile["tier_name"])
    scene_dir = workspace / "04_scenes" / scene_id
    scene_py = scene_dir / "scene.py"
    audio_manifest_path = workspace / "03_audio" / f"{scene_id}_audio_manifest.json"

    if not scene_py.is_file():
        return {"ok": False, "scene_id": scene_id, "error": f"Missing scene script: {scene_py}"}
    if not audio_manifest_path.is_file():
        return {
            "ok": False,
            "scene_id": scene_id,
            "error": f"Missing audio manifest: {audio_manifest_path}",
        }

    # Step 0: Ensure storyboard assets exist if invoked standalone (never mutates project.json)
    if ensure_assets:
        _ensure_scene_assets(workspace, scene_id, update_project=False)

    # Step 1: Mandatory pre-flight AST gate
    lint_report = lint_scene.lint_file(
        scene_py,
        audio_manifest=audio_manifest_path,
        math_engine=math_engine,
    )
    if not lint_report.passed:
        return {
            "ok": False,
            "scene_id": scene_id,
            "stage": "ast_lint",
            "error": f"AST lint failed with {lint_report.error_count} error(s).",
            "lint_report": lint_report.to_dict(),
        }

    # Step 2: Scene-level SHA-256 cache check (matching schemas.py Node N4 DAG hash)
    code_hash = file_sha256(scene_py)
    asset_index_path = scene_dir / "assets" / "asset_index.json"
    assets_bundle_hash = compute_assets_bundle_hash({})
    if asset_index_path.is_file():
        try:
            idx_data = json.loads(asset_index_path.read_text(encoding="utf-8"))
            if isinstance(idx_data.get("assets_bundle_hash"), str):
                assets_bundle_hash = idx_data["assets_bundle_hash"]
            else:
                assets_bundle_hash = file_sha256(asset_index_path)
        except (OSError, json.JSONDecodeError):
            assets_bundle_hash = file_sha256(asset_index_path)

    render_input_hash = compute_render_input_hash(
        code_sha256=code_hash,
        lecture_kit_sha256=file_sha256(SCRIPTS_DIR / "lecture_kit.py"),
        audio_manifest_sha256=file_sha256(audio_manifest_path),
        assets_bundle_sha256=assets_bundle_hash,
        fps=int(profile["fps"]),
        resolution=(int(profile["width"]), int(profile["height"])),
        math_engine=math_engine,
        saturation_boost=saturation,
        quality=tier_name,  # type: ignore[arg-type]
    )

    out_mp4 = scene_dir / str(profile["mp4_name"])
    tier_meta_path = _tier_render_meta_path(scene_dir, quality)
    render_meta_path = scene_dir / "render_meta.json"
    if not force and out_mp4.is_file():
        for candidate_meta_path in (tier_meta_path, render_meta_path):
            if not candidate_meta_path.is_file():
                continue
            try:
                existing = RenderMeta.model_validate_json(
                    candidate_meta_path.read_text(encoding="utf-8")
                )
                if (
                    existing.quality == tier_name
                    and existing.render_input_hash == render_input_hash
                    and file_sha256(out_mp4) == existing.mp4_sha256
                ):
                    if candidate_meta_path != tier_meta_path:
                        save_json_atomic(tier_meta_path, existing)
                    return {
                        "ok": True,
                        "scene_id": scene_id,
                        "status": "cached",
                        "cached": True,
                        "render_meta": existing.model_dump(mode="json"),
                    }
            except (OSError, ValueError, KeyError, RuntimeError):
                continue

    # Step 3: Isolated per-scene, per-tier ManimCE render
    try:
        scene_class = discover_scene_class(scene_py)
    except (OSError, SyntaxError, ValueError) as exc:
        return {"ok": False, "scene_id": scene_id, "stage": "discover", "error": str(exc)}

    media_dir = scene_dir / ".manim_media" / tier_name
    media_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{SCRIPTS_DIR}{os.pathsep}{existing_pp}" if existing_pp else str(SCRIPTS_DIR)
    )
    env["CTL_AUDIO_MANIFEST"] = str(audio_manifest_path)
    env["CTL_SCENE_DIR"] = str(scene_dir)
    env["CTL_PLUGIN_ROOT"] = str(resolve_plugin_root())
    env["CTL_MATH_ENGINE"] = math_engine

    manim_cmd = [
        sys.executable,
        "-m",
        "manim",
        "render",
        "--resolution",
        f"{profile['width']},{profile['height']}",
        "--fps",
        str(profile["fps"]),
        "--media_dir",
        str(media_dir),
        "--format",
        "mp4",
        "--video-codec",
        "libx264",
        "--pixel-format",
        "yuv420p",
        "--encoder-option",
        f"crf={profile['manim_crf']}",
        "--encoder-option",
        "preset=ultrafast",
        "--disable_caching",
        "--progress_bar",
        "none",
        "--verbosity",
        "WARNING",
        str(scene_py),
        scene_class,
    ]
    # Remove stale per-render sidecars immediately before Manim executes so prior-run
    # geometry violations or cross-tier beat offsets can never leak into this render.
    (scene_dir / "geometry_report.json").unlink(missing_ok=True)
    (scene_dir / "actual_beat_offsets.json").unlink(missing_ok=True)
    try:
        proc = subprocess.run(
            manim_cmd,
            cwd=str(scene_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=int(profile["timeout_s"]),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "scene_id": scene_id,
            "stage": "manim_render",
            "error": f"Manim render timed out after {profile['timeout_s']}s.",
        }

    if proc.returncode != 0:
        combined_err = (proc.stderr or "") + "\n" + (proc.stdout or "")
        hint = build_ritl_docstring_hint(combined_err)
        payload: dict[str, Any] = {
            "ok": False,
            "scene_id": scene_id,
            "stage": "manim_render",
            "returncode": proc.returncode,
            "error": f"Manim failed rendering {scene_class} (rc={proc.returncode}).",
            "stderr_tail": combined_err.strip()[-2500:],
        }
        if hint:
            payload["docstring_hint"] = hint
        return payload

    # Step 4: Single-pass FFmpeg color grade + canonical H.264 stream normalization
    try:
        raw_mp4 = _find_manim_intermediate_mp4(media_dir, scene_class)
        stream_spec = _normalize_video_with_ffmpeg(
            raw_mp4,
            out_mp4,
            profile=profile,
            saturation=saturation,
        )
        raw_mp4.unlink(missing_ok=True)
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
        return {
            "ok": False,
            "scene_id": scene_id,
            "stage": "ffmpeg_normalize",
            "error": str(exc),
        }

    # Step 5: Read geometry_report.json & actual_beat_offsets.json
    geo_path = scene_dir / "geometry_report.json"
    geo_report = (
        json.loads(geo_path.read_text(encoding="utf-8"))
        if geo_path.is_file()
        else {
            "schema_version": "1.0",
            "scene_id": scene_id,
            "passed": True,
            "error_count": 0,
            "warning_count": 0,
            "beat_timestamps_s": [],
            "violations": [],
        }
    )

    offsets_path = scene_dir / "actual_beat_offsets.json"
    offsets_data = (
        json.loads(offsets_path.read_text(encoding="utf-8"))
        if offsets_path.is_file()
        else {"has_overrun": False, "max_overrun_s": 0.0}
    )

    audio_manifest = json.loads(audio_manifest_path.read_text(encoding="utf-8"))

    # Step 6: 3x3 Visual Anchor-Grid Contact Sheet
    contact_sheet_paths: list[str] = []
    if not skip_qa_sheet:
        contact_sheet_paths = generate_contact_sheets(
            scene_py,
            out_mp4,
            scene_dir,
            duration_s=stream_spec.duration_s,
            geometry_report=geo_report,
            audio_manifest=audio_manifest,
            workspace=workspace,
        )

    wall_s = round(time.monotonic() - t0, 3)
    try:
        artifact_rel = out_mp4.resolve().relative_to(workspace).as_posix()
    except ValueError:
        artifact_rel = out_mp4.as_posix()

    meta = RenderMeta(
        schema_version="1.0",
        scene_id=scene_id,
        quality=tier_name,  # type: ignore[arg-type]
        artifact_path=artifact_rel,
        code_hash=code_hash,
        render_input_hash=render_input_hash,
        mp4_sha256=file_sha256(out_mp4),
        color_graded=True,
        saturation=round(float(saturation), 2),
        stream_spec=stream_spec,
        geometry_passed=bool(geo_report.get("passed", True)),
        geometry_error_count=int(geo_report.get("error_count", 0)),
        has_timing_overrun=bool(offsets_data.get("has_overrun", False)),
        max_overrun_s=float(offsets_data.get("max_overrun_s", 0.0)),
        contact_sheet_paths=contact_sheet_paths,
        render_wall_s=wall_s,
    )
    save_json_atomic(tier_meta_path, meta)
    save_json_atomic(render_meta_path, meta)

    timing_failed = strict_timing and meta.has_timing_overrun
    return {
        "ok": not timing_failed,
        "scene_id": scene_id,
        "status": "timing_overrun" if timing_failed else "rendered",
        "cached": False,
        "render_meta": meta.model_dump(mode="json"),
        **(
            {"error": f"Timing overrun of {meta.max_overrun_s:.3f}s under --strict-timing."}
            if timing_failed
            else {}
        ),
    }


# ---------------------------------------------------------------------------
# Parent Process Orchestrator & Atomic project.json Merge
# ---------------------------------------------------------------------------


def _discover_workspace_scene_ids(workspace: Path) -> list[str]:
    storyboard = workspace / "02_pedagogy" / "director_storyboard.json"
    if storyboard.is_file():
        sb = json.loads(storyboard.read_text(encoding="utf-8"))
        ids = [str(s["scene_id"]) for s in sb.get("scenes") or [] if s.get("scene_id")]
        if ids:
            return ids
    scenes_root = workspace / "04_scenes"
    if scenes_root.is_dir():
        return sorted(
            d.name for d in scenes_root.iterdir() if d.is_dir() and (d / "scene.py").is_file()
        )
    return []


def _merge_render_meta_into_project(
    workspace: Path,
    results: list[dict[str, Any]],
) -> None:
    """Atomically merge worker ``render_meta`` dicts into ``project.json`` (parent-only)."""
    project_json = workspace / "project.json"
    if not project_json.is_file():
        return
    manifest = load_project_manifest(project_json)
    changed = False
    for res in results:
        meta_dict = res.get("render_meta")
        sid = res.get("scene_id")
        if not meta_dict or sid not in manifest.scenes:
            continue
        entry = manifest.scenes[sid]
        entry.code_hash = meta_dict["code_hash"]
        entry.render_input_hash = meta_dict["render_input_hash"]
        entry.duration_s = float(meta_dict["stream_spec"]["duration_s"])
        entry.geometry_passed = bool(meta_dict["geometry_passed"])
        if meta_dict["quality"] == "draft_480p15":
            entry.draft_mp4_path = meta_dict["artifact_path"]
            entry.draft_render_hash = meta_dict["render_input_hash"]
            if entry.status in ("pending", "stale", "audio_ready", "assets_ready"):
                entry.status = "draft_rendered" if entry.geometry_passed else "qa_failed"
        else:
            entry.final_mp4_path = meta_dict["artifact_path"]
            entry.final_render_hash = meta_dict["render_input_hash"]
            entry.final_mp4_sha256 = meta_dict["mp4_sha256"]
            entry.status = "final_rendered" if entry.geometry_passed else "qa_failed"
        changed = True

    if changed:
        manifest.updated_at = datetime.now(UTC)
        save_project_manifest(manifest, project_json)


def render_scenes_batch(
    workspace: Path,
    *,
    scenes_arg: str = "all",
    quality: str = "draft",
    workers: int | None = None,
    saturation: float = 1.30,
    skip_qa_sheet: bool = False,
    strict_timing: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Render one or more scenes concurrently, atomically merging results into ``project.json``."""
    ws = workspace.resolve()
    if scenes_arg.strip().lower() == "all":
        scene_ids = list(dict.fromkeys(_discover_workspace_scene_ids(ws)))
    else:
        scene_ids = list(dict.fromkeys(s.strip() for s in scenes_arg.split(",") if s.strip()))
    if not scene_ids:
        raise ValueError(f"No scenes resolved for --scenes {scenes_arg!r} in {ws}")

    math_engine = os.environ.get("CTL_MATH_ENGINE", "typst")
    project_json = ws / "project.json"
    if project_json.is_file():
        try:
            proj = load_project_manifest(project_json)
            math_engine = proj.config.math_engine
        except (OSError, ValueError):
            math_engine = os.environ.get("CTL_MATH_ENGINE", "typst")

    # Pre-build missing/stale storyboard assets once in the parent process before spawning
    # workers (single browser launch, atomic parent-only project.json update).
    _prebuild_missing_scene_assets(ws, scene_ids)

    default_workers = min(4, max(1, (os.cpu_count() or 4) // 2))
    n_workers = max(1, min(4, int(workers if workers is not None else default_workers)))

    results: list[dict[str, Any]] = []
    if n_workers == 1 or len(scene_ids) == 1:
        for sid in scene_ids:
            res = render_single_scene(
                str(ws),
                sid,
                quality=quality,
                saturation=saturation,
                skip_qa_sheet=skip_qa_sheet,
                strict_timing=strict_timing,
                force=force,
                math_engine=math_engine,
                ensure_assets=False,
            )
            results.append(res)
            _merge_render_meta_into_project(ws, [res])
    else:
        mp_ctx = multiprocessing.get_context("spawn")
        with concurrent.futures.ProcessPoolExecutor(
            max_workers=n_workers, mp_context=mp_ctx
        ) as pool:
            future_map = {
                pool.submit(
                    render_single_scene,
                    str(ws),
                    sid,
                    quality=quality,
                    saturation=saturation,
                    skip_qa_sheet=skip_qa_sheet,
                    strict_timing=strict_timing,
                    force=force,
                    math_engine=math_engine,
                    ensure_assets=False,
                ): sid
                for sid in scene_ids
            }
            by_id: dict[str, dict[str, Any]] = {}
            for fut in concurrent.futures.as_completed(future_map):
                sid = future_map[fut]
                try:
                    res = fut.result()
                except Exception as exc:  # noqa: BLE001  # Isolate individual worker crashes
                    res = {"ok": False, "scene_id": sid, "error": str(exc)}
                by_id[sid] = res
                _merge_render_meta_into_project(ws, [res])
            results = [by_id[sid] for sid in scene_ids]

    all_ok = all(r.get("ok") for r in results)
    return {
        "ok": all_ok,
        "workspace": str(ws),
        "quality": QUALITY_PROFILES[quality]["tier_name"],
        "workers": n_workers,
        "results": results,
    }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="render_scene.py",
        description="Render ManimCE v0.22.1 lecture scenes with isolated caches, eq=saturation=1.30, and 3x3 QA sheets.",
    )
    parser.add_argument(
        "--workspace", type=Path, required=True, help="Chapter workspace directory."
    )
    parser.add_argument(
        "--scenes",
        required=True,
        help="Target scenes: 'all' or comma-separated scene IDs.",
    )
    parser.add_argument(
        "--quality",
        choices=("draft", "final"),
        default="draft",
        help="Render quality tier ('draft' -> 480p15, 'final' -> 1080p30).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Parallel worker count (clamped [1, 4]; default min(4, cpu//2)).",
    )
    parser.add_argument(
        "--saturation",
        type=float,
        default=1.30,
        help="FFmpeg eq=saturation multiplier (default: 1.30).",
    )
    parser.add_argument(
        "--skip-qa-sheet",
        action="store_true",
        help="Skip 3x3 contact sheet PNG generation.",
    )
    parser.add_argument(
        "--strict-timing",
        action="store_true",
        help="Fail with exit code 1 if any scene has a beat timing overrun.",
    )
    parser.add_argument("--force", action="store_true", help="Ignore SHA-256 scene cache.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print JSON output.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        summary = render_scenes_batch(
            args.workspace,
            scenes_arg=args.scenes,
            quality=args.quality,
            workers=args.workers,
            saturation=args.saturation,
            skip_qa_sheet=args.skip_qa_sheet,
            strict_timing=args.strict_timing,
            force=args.force,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        for r in summary["results"]:
            sid = r["scene_id"]
            if r.get("ok"):
                meta = r["render_meta"]
                tag = "CACHED" if r.get("cached") else "OK"
                geo = (
                    "GEO:OK"
                    if meta["geometry_passed"]
                    else f"GEO:{meta['geometry_error_count']}ERR"
                )
                print(
                    f"{tag} {sid} ({meta['quality']}, {meta['stream_spec']['duration_s']:.2f}s, {geo})"
                )
            else:
                print(f"FAIL {sid}: {r.get('error')}", file=sys.stderr)
                if r.get("docstring_hint"):
                    print(f"  RITL-DOC hint:\n{r['docstring_hint']}", file=sys.stderr)
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
