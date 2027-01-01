"""Dual-engine ManimCE v0.22.1 & Playwright WebScene renderer, Step 4 post-prod & 3x3 QA (Stage 5).

Key invariants:
  - Engine dispatch via ``_resolve_scene_engine()``:
      * ``"manim"``: Pre-flight stdlib AST gate (``lint_scene.lint_file``) -> isolated
        ``04_scenes/<scene_id>/.manim_media/{draft_480p15,final_1080p30}/`` render with
        ``CTL_THEME`` and ``CTL_THEME_JSON`` injected from the active V6 theme.
      * ``"web"``: Tier-B ``scene.html`` or Tier-A Jinja2 archetype -> ``.web_build/index.html``,
        static Web Gate C (``lint_web_scene.lint_web_source``), Playwright CDP render + runtime
        DOM Gate C (``run_dom_gate_c``), and Step-4 FFmpeg normalization at ``saturation=1.00``
        for exact ``bt709`` ``-c:v copy`` stream parity with Manim scenes.
  - Single-pass Step 4 FFmpeg pipeline (optical bloom permanently disabled across all V6 themes):
      1. Theme-driven ``eq=saturation`` grade (``1.04`` chalkboard, ``1.02`` light paper;
         ``1.00x`` untouched for ``WebScene``).
      2. ``video_overlays.json`` compositing at untouched 1.00x saturation (``final``-only),
         applying ``book_unifier.cube`` via ``lut3d`` (or polarity-calibrated ``lutrgb`` fallback).
      3. Theme-native edge dip fades (``postprod.edge_dip_hex``) + canonical ``bt709`` H.264 output.
  - Programmatic ``ffprobe`` stream verification -> ``render_meta.json`` (Pydantic ``RenderMeta``).
  - Luma-adaptive 3x3 Code2Video coordinate-grid ``qa_contact_sheet.png`` generation.
  - Parallel ``ProcessPoolExecutor`` batching with atomic parent-only ``project.json`` merge.
  - RITL-DOC traceback enrichment for ``AttributeError`` / ``TypeError`` / ``NameError``.

CLI usage:
    python render_scene.py --workspace <dir> --scenes all|<ids> --quality draft|final
        [--workers 3] [--saturation 1.04]
        [--ambient-canvas | --no-ambient-canvas] [--edge-dip-s 0.25]
        [--edge-fade-in 0.25] [--edge-fade-out 0.25]
        [--skip-qa-sheet] [--strict-timing] [--force] [--json]
"""

from __future__ import annotations

import argparse
import ast
import concurrent.futures
import contextlib
import inspect
import io
import json
import logging
import multiprocessing
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageDraw, ImageFont

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ctl_tokens
import lint_scene
import lint_web_scene
from schemas import (
    ActualBeatOffsetEntry,
    ActualBeatOffsets,
    ExperimentRefsManifest,
    RenderMeta,
    SceneEngine,
    SfxEventManifest,
    StreamSpec,
    VideoOverlayManifest,
    VideoOverlaySpec,
    canonical_sha256,
    compute_assets_bundle_hash,
    compute_render_input_hash,
    file_sha256,
    file_sha256_or_none,
    load_project_manifest,
    save_json_atomic,
    save_project_manifest,
)

logger = logging.getLogger(__name__)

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


DEFAULT_EDGE_FADE_HEX = "0x19231F"
DEFAULT_EDGE_FADE_S = 0.25
VALID_BACKDROP_MOODS: tuple[str, ...] = ("curiosity", "build", "derivation", "resolution")


def _coerce_theme_dict(
    theme: Any | None = None,
    *,
    workspace: Path | str | None = None,
) -> dict[str, Any]:
    """Resolve a V6 ``ThemeManifest`` dict from an explicit theme, workspace, or default."""
    if theme is not None:
        if isinstance(theme, str):
            return ctl_tokens.load_theme_dict(theme, plugin_root=resolve_plugin_root())
        if hasattr(theme, "model_dump"):
            return dict(theme.model_dump(mode="json"))
        if isinstance(theme, Mapping) and "postprod" in theme and "baker" in theme:
            return dict(theme)
    return ctl_tokens.resolve_theme_dict(workspace, plugin_root=resolve_plugin_root())


def theme_edge_fade_hex(theme: Any | None = None, *, workspace: Path | str | None = None) -> str:
    """Return FFmpeg ``0xRRGGBB`` edge-dip fade color for the active V6 theme."""
    resolved = _coerce_theme_dict(theme, workspace=workspace)
    raw = str(resolved["postprod"]["edge_dip_hex"]).strip().lstrip("#").upper()
    return f"0x{raw}"


def build_book_lut_fallback_lutrgb(
    theme: Any | None = None,
    *,
    workspace: Path | str | None = None,
) -> str:
    """Build polarity-calibrated FFmpeg ``lutrgb`` fallback when ``lut3d`` is unavailable."""
    resolved = _coerce_theme_dict(theme, workspace=workspace)
    baker = resolved["baker"]
    r0, g0, b0 = (int(v) for v in baker["lut_floor_rgb"])
    r1, g1, b1 = (int(v) for v in baker["lut_ceil_rgb"])
    return f"lutrgb=r='clip(val,{r0},{r1})':g='clip(val,{g0},{g1})':b='clip(val,{b0},{b1})'"


def resolve_ambient_backdrop_path(
    theme: Any | None = None,
    mood: str = "curiosity",
    *,
    workspace: Path | str | None = None,
) -> Path | None:
    """Resolve bundled ``assets/backgrounds/{theme_id}_{mood}.png`` backdrop path."""
    resolved = _coerce_theme_dict(theme, workspace=workspace)
    tid = str(resolved["theme_id"])
    mood_key = str(mood or "curiosity").strip().lower()
    if mood_key not in VALID_BACKDROP_MOODS:
        mood_key = "curiosity"
    bg_dir = resolve_plugin_root() / "assets" / "backgrounds"
    cand = bg_dir / f"{tid}_{mood_key}.png"
    if cand.is_file():
        return cand
    fallback = bg_dir / f"{tid}_curiosity.png"
    return fallback if fallback.is_file() else None


def _ensure_rounded_rect_mask(
    width: int,
    height: int,
    corner_radius_px: int,
    cache_dir: Path,
) -> Path:
    """Create or reuse a cached 4x-supersampled 1-channel rounded-rectangle alpha mask PNG."""
    w = max(2, int(width))
    h = max(2, int(height))
    rad = max(0, min(int(corner_radius_px), w // 2, h // 2))
    cache_dir.mkdir(parents=True, exist_ok=True)
    mask_path = cache_dir / f"mask_{w}x{h}_r{rad}.png"
    if mask_path.is_file():
        try:
            with Image.open(mask_path) as existing:
                if existing.size == (w, h) and existing.mode == "L":
                    return mask_path
        except OSError:
            pass

    scale = 4
    hi = Image.new("L", (w * scale, h * scale), 0)
    draw = ImageDraw.Draw(hi)
    if rad > 0:
        draw.rounded_rectangle(
            [(0, 0), (w * scale - 1, h * scale - 1)],
            radius=rad * scale,
            fill=255,
        )
    else:
        draw.rectangle([(0, 0), (w * scale - 1, h * scale - 1)], fill=255)
    # 4x4 box downsampling gives exact 16x MSAA with zero ringing overshoot in rounded corners.
    mask = hi.resize((w, h), Image.Resampling.BOX)

    tmp_png = mask_path.with_name(f"{mask_path.stem}.tmp.{os.getpid()}.png")
    try:
        mask.save(tmp_png, format="PNG")
        os.replace(tmp_png, mask_path)
    except BaseException:
        tmp_png.unlink(missing_ok=True)
        raise
    return mask_path


def _resolve_overlay_mp4_path(
    raw_mp4_path: str,
    *,
    workspace: Path | None,
    scene_dir: Path,
) -> Path | None:
    """Resolve a ``VideoOverlaySpec.mp4_path`` relative to workspace or scene directory."""
    cand = Path(raw_mp4_path)
    if cand.is_absolute():
        return cand if cand.is_file() else None
    search_order: list[Path] = []
    if workspace is not None:
        search_order.append(workspace / cand)
    search_order.append(scene_dir / cand)
    search_order.append(scene_dir / "assets" / cand.name)
    for p in search_order:
        if p.is_file():
            return p
    return None


_FFMPEG_FILTER_CACHE: dict[tuple[str, str], bool] = {}
BOOK_LUT_FALLBACK_LUTRGB = build_book_lut_fallback_lutrgb()


def ffmpeg_has_filter(filter_name: str, *, ffmpeg_bin: str | None = None) -> bool:
    """Return True iff the active FFmpeg binary supports ``filter_name`` (cached per binary)."""
    resolved_bin = ffmpeg_bin or shutil.which("ffmpeg") or "ffmpeg"
    cache_key = (resolved_bin, filter_name)
    if cache_key in _FFMPEG_FILTER_CACHE:
        return _FFMPEG_FILTER_CACHE[cache_key]
    try:
        proc = subprocess.run(
            [resolved_bin, "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        found = proc.returncode == 0 and bool(
            re.search(rf"\b{re.escape(filter_name)}\b", proc.stdout or "")
        )
    except (OSError, subprocess.SubprocessError):
        found = False
    _FFMPEG_FILTER_CACHE[cache_key] = found
    return found


def _escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a filesystem path for FFmpeg single-quoted ``file='...'`` filtergraph options."""
    s = path.resolve().as_posix().replace("\\", "/")
    s = s.replace(":", r"\:")
    s = s.replace("'", r"'\\\''")
    return s


def resolve_book_unifier_cube(
    workspace: Path | None,
    *,
    book_dir: Path | None = None,
) -> Path | None:
    """Locate ``<book_dir>/visual_bible/book_unifier.cube`` when present on disk."""
    candidates: list[Path] = []
    if book_dir is not None:
        candidates.append(Path(book_dir) / "visual_bible" / "book_unifier.cube")

    if workspace is not None:
        ws = Path(workspace).resolve()
        try:
            import visual_bible as visual_bible_mod

            bible, found_book_dir = visual_bible_mod.resolve_book_visual_bible(ws)
            if (
                bible is not None
                and bible.world_kit is not None
                and bible.world_kit.book_lut_cube_path
            ):
                raw_cube = Path(bible.world_kit.book_lut_cube_path)
                if raw_cube.is_absolute():
                    candidates.append(raw_cube)
                elif found_book_dir is not None:
                    candidates.append(found_book_dir / raw_cube)
            if found_book_dir is not None:
                candidates.append(found_book_dir / "visual_bible" / "book_unifier.cube")
        except Exception as exc:  # noqa: BLE001
            logger.debug("Skipping visual_bible LUT discovery for %s: %s", ws, exc)
        candidates.append(ws.parent / "visual_bible" / "book_unifier.cube")
        candidates.append(ws / "visual_bible" / "book_unifier.cube")

    for cand in candidates:
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    return None


def _overlays_require_book_lut(overlays: VideoOverlayManifest | None) -> bool:
    return overlays is not None and any(bool(ov.apply_book_lut) for ov in overlays.overlays)


def _resolve_experiment_refs_state(
    workspace: Path,
    exp_refs_path: Path,
) -> tuple[str | None, bool]:
    """Read ``experiment_refs.json`` & verify current on-disk ``artifact_sha256`` matches.

    Returns ``(experiment_refs_sha256_or_none, all_refs_valid_and_fresh)``.
    When ``experiment_refs.json`` is absent (or empty), returns ``(None, True)`` so legacy
    V1–V5.1 scenes omit ``experiment_refs_sha256`` and remain 100% hash-identical.
    """
    if not exp_refs_path.is_file():
        return None, True
    try:
        manifest = ExperimentRefsManifest.model_validate_json(
            exp_refs_path.read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return canonical_sha256({"schema": "experiment_refs_v1", "corrupt": True}), False

    if not manifest.experiments:
        return None, True

    import run_experiments

    disk_hashes: dict[str, str] = {}
    all_valid = True
    for ref in sorted(manifest.experiments, key=lambda item: item.exp_id):
        art_p = Path(ref.artifact_path)
        if not art_p.is_absolute():
            art_p = workspace / art_p
        if not art_p.is_file():
            art_p = run_experiments.resolve_experiment_artifact_path(workspace, ref.exp_id)
        try:
            artifact = run_experiments.load_and_verify_experiment(art_p)
            disk_hashes[ref.exp_id] = artifact.artifact_sha256
            if artifact.artifact_sha256 != ref.artifact_sha256:
                all_valid = False
        except (OSError, ValueError):
            disk_hashes[ref.exp_id] = f"invalid:{ref.exp_id}"
            all_valid = False

    digest = canonical_sha256({"schema": "experiment_refs_v1", "experiments": disk_hashes})
    return digest, all_valid


def build_step4_filtergraph(
    *,
    raw_spec: StreamSpec,
    profile: dict[str, Any],
    saturation: float,
    enable_bloom: bool = False,
    edge_fade_in_s: float = DEFAULT_EDGE_FADE_S,
    edge_fade_out_s: float = DEFAULT_EDGE_FADE_S,
    resolved_overlays: list[tuple[VideoOverlaySpec, Path, int, int, int, int, int, Path | None]]
    | None = None,
    overlay_fps: int = 30,
    book_lut_path: Path | None = None,
    theme: Any | None = None,
    edge_fade_hex: str | None = None,
    lut_fallback_filter: str | None = None,
) -> tuple[list[Path], str]:
    """Build the single-pass Step 4 FFmpeg ``-filter_complex`` graph in strict V6 stage order.

    Optical bloom is permanently disabled across all V6 matte chalkboard and archival paper
    themes (``enable_bloom=True`` logs a warning and is forced off; never emits optical glow stages).

    Exact stage order (single H.264 encode — zero double-encoding):
      1. Theme-driven ``eq=saturation`` on the Manim canvas (skipped when ``saturation == 1.0``).
      2. ``video_overlays.json`` compositing at untouched ``1.00x`` saturation (``final``-only),
         applying ``book_unifier.cube`` via ``lut3d`` (or polarity-calibrated ``lutrgb`` fallback)
         on overlays with ``apply_book_lut=True``.
      3. Theme-matched edge dip fades (``postprod.edge_dip_hex``) + canonical ``bt709`` output.

    Returns ``(extra_input_paths, filter_complex_str)`` where ``extra_input_paths`` are
    passed via ``-i`` starting at input index ``1`` (index ``0`` is always ``raw_mp4``).
    """
    is_final = str(profile.get("tier_name", "")) == "final_1080p30"
    fps = int(profile["fps"])
    raw_w = max(2, int(raw_spec.width))
    raw_h = max(2, int(raw_spec.height))

    resolved_theme = (
        _coerce_theme_dict(theme)
        if (edge_fade_hex is None or lut_fallback_filter is None)
        else None
    )
    if edge_fade_hex is not None and edge_fade_hex.strip():
        cleaned_hex = edge_fade_hex.strip()
        fade_color = (
            cleaned_hex
            if cleaned_hex.lower().startswith("0x")
            else f"0x{cleaned_hex.lstrip('#').upper()}"
        )
    else:
        fade_color = theme_edge_fade_hex(resolved_theme)
    fallback_lutrgb = (
        lut_fallback_filter
        if lut_fallback_filter is not None
        else build_book_lut_fallback_lutrgb(resolved_theme)
    )

    if enable_bloom:
        logger.warning(
            "Optical bloom is permanently disabled across all V6 matte chalkboard and archival "
            "paper themes; forcing enable_bloom=False."
        )

    dur = (
        float(raw_spec.duration_s)
        if raw_spec.duration_s > 0.0
        else (raw_spec.frame_count / max(float(raw_spec.fps), 1.0))
    )
    frame_dt = 1.0 / max(float(fps), 1.0)
    fi = (
        min(max(0.0, float(edge_fade_in_s)), dur * 0.25)
        if (edge_fade_in_s > 0.0 and dur > 0.0)
        else 0.0
    )
    fo = (
        min(max(0.0, float(edge_fade_out_s)), dur * 0.25)
        if (edge_fade_out_s > 0.0 and dur > 0.0)
        else 0.0
    )
    if fo > 0.0:
        est_frames = (
            raw_spec.frame_count
            if raw_spec.frame_count > 1 and abs(raw_spec.fps - fps) < 0.5
            else max(1, round(dur * fps))
        )
        last_frame_t = max(0.0, (est_frames - 1) * frame_dt)
        fo_st = max(0.0, dur - fo)
        fo_d = max(frame_dt * 0.5, last_frame_t - fo_st)
    else:
        fo_st = 0.0
        fo_d = 0.0

    apply_sat = abs(float(saturation) - 1.0) > 1e-4
    overlays = list(resolved_overlays or []) if is_final else []
    has_overlays = bool(overlays)
    extra_inputs: list[Path] = []

    # Fast pure-YUV single-pass path when no video overlays are active.
    if not has_overlays:
        yuv_chain: list[str] = []
        if apply_sat:
            yuv_chain.append(f"eq=saturation={saturation:.2f}")
        if fi > 0.0:
            yuv_chain.append(f"fade=t=in:st=0:d={fi:.6f}:color={fade_color}")
        if fo > 0.0:
            yuv_chain.append(f"fade=t=out:st={fo_st:.6f}:d={fo_d:.6f}:color={fade_color}")
        yuv_chain.append("format=yuv420p")
        yuv_chain.append(
            "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
        )
        return extra_inputs, f"[0:v]{','.join(yuv_chain)}[vout]"

    parts: list[str] = []
    # Stage 1: Manim saturation grade
    if apply_sat:
        parts.append(f"[0:v]eq=saturation={saturation:.2f}[manim_sat]")
        cur = "manim_sat"
    else:
        cur = "0:v"

    # Stage 2: Composite video_overlays.json clips AFTER saturation grade (untouched 1.00x!)
    parts.append(f"[{cur}]scale=in_color_matrix=bt709:in_range=tv,format=rgba[comp_0]")

    ov_fps_f = max(1.0, float(overlay_fps))
    lut_file = Path(book_lut_path) if book_lut_path is not None else None
    lut_file_exists = lut_file is not None and lut_file.is_file()
    for idx, (entry, ov_mp4, rx, ry, rw, rh, _rad, mask_png) in enumerate(overlays):
        v_idx = 1 + len(extra_inputs)
        extra_inputs.append(ov_mp4)

        is_full_bleed = (
            entry.corner_radius_px == 0 and rx == 0 and ry == 0 and rw == raw_w and rh == raw_h
        )
        effective_mask_png = None if is_full_bleed else mask_png

        start_s = entry.start_frame / ov_fps_f
        end_s = entry.end_frame / ov_fps_f
        clip_dur_s = max(0.0, end_s - start_s)
        fade_in_s = min(entry.fade_in_frames / ov_fps_f, clip_dur_s * 0.5)
        fade_out_s = min(entry.fade_out_frames / ov_fps_f, clip_dur_s * 0.5)
        fade_out_st = max(start_s, end_s - fade_out_s)
        end_excl_s = max(start_s, end_s - 0.5 * frame_dt)

        use_book_lut = bool(entry.apply_book_lut) and lut_file_exists and lut_file is not None
        scale_filter = (
            f"scale={rw}:{rh}:force_original_aspect_ratio=increase:flags=bicubic"
            ":in_color_matrix=bt709:in_range=tv"
            if use_book_lut
            else f"scale={rw}:{rh}:force_original_aspect_ratio=increase:flags=bicubic"
        )
        ov_chain = [
            scale_filter,
            f"crop={rw}:{rh}",
            f"fps={fps}",
        ]
        if use_book_lut and lut_file is not None:
            if ffmpeg_has_filter("lut3d"):
                escaped_cube = _escape_ffmpeg_filter_path(lut_file)
                ov_chain.append(f"lut3d=file='{escaped_cube}':interp=tetrahedral")
            else:
                logger.warning(
                    "FFmpeg 'lut3d' filter unavailable; falling back cleanly to polarity-calibrated "
                    "lutrgb floor/ceiling clamp for overlay %r.",
                    entry.asset_id,
                )
                ov_chain.append(fallback_lutrgb)
        if not is_full_bleed and entry.apply_saturation_grade and apply_sat:
            ov_chain.append(f"eq=saturation={saturation:.2f}")
        ov_chain.append(f"setpts=PTS-STARTPTS+{start_s:.6f}/TB")
        ov_chain.append("format=rgba")
        parts.append(f"[{v_idx}:v]{','.join(ov_chain)}[ov_rgb_{idx}]")

        alpha_fades: list[str] = []
        if fade_in_s > 0.0:
            alpha_fades.append(f"fade=t=in:st={start_s:.6f}:d={fade_in_s:.6f}:alpha=1")
        if fade_out_s > 0.0:
            alpha_fades.append(f"fade=t=out:st={fade_out_st:.6f}:d={fade_out_s:.6f}:alpha=1")

        if effective_mask_png is not None:
            m_idx = 1 + len(extra_inputs)
            extra_inputs.append(effective_mask_png)
            parts.append(f"[{m_idx}:v]format=gray[ov_mask_{idx}]")
            fade_tail = ("," + ",".join(alpha_fades)) if alpha_fades else ""
            parts.append(f"[ov_rgb_{idx}][ov_mask_{idx}]alphamerge{fade_tail}[ov_a_{idx}]")
            ov_label = f"ov_a_{idx}"
        elif alpha_fades:
            parts.append(f"[ov_rgb_{idx}]{','.join(alpha_fades)}[ov_a_{idx}]")
            ov_label = f"ov_a_{idx}"
        else:
            ov_label = f"ov_rgb_{idx}"

        ov_x, ov_y = (0, 0) if is_full_bleed else (rx, ry)
        parts.append(
            f"[comp_{idx}][{ov_label}]overlay={ov_x}:{ov_y}:format=rgb:eof_action=pass:"
            f"enable='between(t,{start_s:.6f},{end_excl_s:.6f})'[comp_{idx + 1}]"
        )
    cur = f"comp_{len(overlays)}"

    # Stage 3: Theme-native edge dip fades + bt709 yuv420p conversion
    tail_filters: list[str] = ["format=rgb24"]
    if fi > 0.0:
        tail_filters.append(f"fade=t=in:st=0:d={fi:.6f}:color={fade_color}")
    if fo > 0.0:
        tail_filters.append(f"fade=t=out:st={fo_st:.6f}:d={fo_d:.6f}:color={fade_color}")
    tail_filters.append("scale=out_color_matrix=bt709:out_range=tv")
    tail_filters.append("format=yuv420p")
    tail_filters.append("setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv")
    parts.append(f"[{cur}]{','.join(tail_filters)}[vout]")

    return extra_inputs, ";".join(parts)


def _normalize_video_with_ffmpeg(
    raw_mp4: Path,
    out_mp4: Path,
    *,
    profile: dict[str, Any],
    saturation: float,
    enable_bloom: bool = False,
    edge_fade_in_s: float = DEFAULT_EDGE_FADE_S,
    edge_fade_out_s: float = DEFAULT_EDGE_FADE_S,
    video_overlays: VideoOverlayManifest | None = None,
    workspace: Path | None = None,
    mask_cache_dir: Path | None = None,
    book_lut_path: Path | None = None,
    theme: Any | None = None,
) -> StreamSpec:
    """Single-pass Step 4 FFmpeg theme-calibrated grade, overlay composite & H.264 encode."""
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    raw_spec = probe_video_stream(raw_mp4)
    is_final = str(profile.get("tier_name", "")) == "final_1080p30"
    resolved_theme = _coerce_theme_dict(theme, workspace=workspace)

    resolved_overlays: list[
        tuple[VideoOverlaySpec, Path, int, int, int, int, int, Path | None]
    ] = []
    temp_mask_dir: tempfile.TemporaryDirectory[str] | None = None
    try:
        if is_final and video_overlays is not None and video_overlays.overlays:
            active_mask_dir = mask_cache_dir

            raw_w = max(2, int(raw_spec.width))
            raw_h = max(2, int(raw_spec.height))
            man_w = max(1, int(video_overlays.resolution[0]))
            man_h = max(1, int(video_overlays.resolution[1]))
            sx = raw_w / man_w
            sy = raw_h / man_h

            for entry in video_overlays.overlays:
                ov_mp4 = _resolve_overlay_mp4_path(
                    entry.mp4_path,
                    workspace=workspace,
                    scene_dir=out_mp4.parent,
                )
                if ov_mp4 is None:
                    continue
                x, y, w, h = entry.rect_px
                rx = max(0, min(raw_w - 2, round(x * sx)))
                ry = max(0, min(raw_h - 2, round(y * sy)))
                rw = max(2, min(raw_w - rx, round(w * sx)))
                rh = max(2, min(raw_h - ry, round(h * sy)))
                is_full_bleed = (
                    entry.corner_radius_px == 0
                    and rx == 0
                    and ry == 0
                    and rw == raw_w
                    and rh == raw_h
                )
                rad = (
                    0
                    if is_full_bleed
                    else max(
                        0,
                        min(round(entry.corner_radius_px * min(sx, sy)), rw // 2, rh // 2),
                    )
                )
                if is_full_bleed or rad <= 0:
                    mask_png = None
                else:
                    if active_mask_dir is None:
                        temp_mask_dir = tempfile.TemporaryDirectory(prefix="ctl_ov_masks_")
                        active_mask_dir = Path(temp_mask_dir.name)
                    mask_png = _ensure_rounded_rect_mask(rw, rh, rad, active_mask_dir)
                resolved_overlays.append((entry, ov_mp4, rx, ry, rw, rh, rad, mask_png))

        effective_book_lut = book_lut_path
        if effective_book_lut is None and is_final and _overlays_require_book_lut(video_overlays):
            effective_book_lut = resolve_book_unifier_cube(workspace)

        extra_inputs, filter_complex = build_step4_filtergraph(
            raw_spec=raw_spec,
            profile=profile,
            saturation=saturation,
            enable_bloom=enable_bloom,
            edge_fade_in_s=edge_fade_in_s,
            edge_fade_out_s=edge_fade_out_s,
            resolved_overlays=resolved_overlays,
            overlay_fps=video_overlays.fps if video_overlays is not None else int(profile["fps"]),
            book_lut_path=effective_book_lut,
            theme=resolved_theme,
        )

        tmp_mp4 = out_mp4.with_name(f"{out_mp4.stem}.tmp.{os.getpid()}.mp4")
        cmd: list[str] = [ffmpeg_bin, "-y", "-i", str(raw_mp4)]
        for extra_in in extra_inputs:
            cmd.extend(["-i", str(extra_in)])
        cmd.extend(
            [
                "-filter_complex",
                filter_complex,
                "-map",
                "[vout]",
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
        )
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise RuntimeError(
                    f"FFmpeg normalization failed (rc={res.returncode}):\n{res.stderr}"
                )
            os.replace(tmp_mp4, out_mp4)
        except BaseException:
            tmp_mp4.unlink(missing_ok=True)
            raise
    finally:
        if temp_mask_dir is not None:
            temp_mask_dir.cleanup()

    return probe_video_stream(out_mp4)


def _call_normalize_video_with_ffmpeg(
    raw_mp4: Path,
    out_mp4: Path,
    *,
    profile: dict[str, Any],
    saturation: float,
    enable_bloom: bool,
    edge_fade_in_s: float,
    edge_fade_out_s: float,
    video_overlays: VideoOverlayManifest | None,
    workspace: Path,
    mask_cache_dir: Path,
    book_lut_path: Path | None = None,
    theme: Any | None = None,
) -> StreamSpec:
    """Dispatch to ``_normalize_video_with_ffmpeg`` preserving legacy monkeypatch compatibility."""
    fn = _normalize_video_with_ffmpeg
    if enable_bloom:
        logger.warning(
            "Optical bloom is permanently disabled across all V6 themes; passing enable_bloom=False."
        )
    v4_kwargs: dict[str, Any] = {
        "enable_bloom": False,
        "edge_fade_in_s": edge_fade_in_s,
        "edge_fade_out_s": edge_fade_out_s,
        "video_overlays": video_overlays,
        "workspace": workspace,
        "mask_cache_dir": mask_cache_dir,
        "book_lut_path": book_lut_path,
        "theme": theme,
    }
    try:
        params = inspect.signature(fn).parameters
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        filtered = v4_kwargs if has_var_kw else {k: v for k, v in v4_kwargs.items() if k in params}
    except (TypeError, ValueError):
        filtered = v4_kwargs
    return fn(
        raw_mp4,
        out_mp4,
        profile=profile,
        saturation=saturation,
        **filtered,
    )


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
            frames.append(Image.new("RGB", (640, 360), (25, 35, 31)))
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


def _frame_mean_luma_255(img: Image.Image) -> float:
    import numpy as np

    arr = np.asarray(img.convert("RGB"), dtype=np.float32)
    return float(np.mean(0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]))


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
    is_light_frame = _frame_mean_luma_255(base) > 140.0

    if is_light_frame:
        grid_color = (27, 25, 23, 52)
        tick_color = (45, 42, 38, 195)
        safe_color = (30, 77, 123, 210)
        cap_fill = (181, 54, 38, 34)
        cap_hatch = (181, 54, 38, 88)
        cap_label = (155, 38, 26, 230)
        hdr_bg = (243, 239, 230, 232)
        hdr_fg = (27, 25, 23, 255)
        ok_color = (27, 107, 74, 255)
        err_color = (172, 43, 33, 255)
        border_color = (199, 191, 176, 255)
    else:
        grid_color = (242, 237, 226, 46)
        tick_color = (188, 194, 183, 175)
        safe_color = (147, 210, 236, 195)
        cap_fill = (250, 169, 155, 36)
        cap_hatch = (250, 169, 155, 82)
        cap_label = (250, 169, 155, 230)
        hdr_bg = (20, 28, 25, 225)
        hdr_fg = (242, 237, 226, 255)
        ok_color = (141, 212, 160, 255)
        err_color = (250, 169, 155, 255)
        border_color = (70, 92, 82, 255)

    overlay = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font_small = _load_pil_font(10)
    font_hdr = _load_pil_font(11)
    hdr_h = 18  # Maps to y in [3.60, 4.00], strictly above TOP_HEADER (y_max=3.60)

    # Coordinate ruler grid every 2.0 Manim units
    for gx in (-6, -4, -2, 0, 2, 4, 6):
        px, _ = _manim_to_tile_px(gx, 0.0, tile_w, tile_h)
        draw.line([(px, hdr_h), (px, tile_h)], fill=grid_color, width=1)
        draw.text(
            (px + 2, tile_h - 13),
            f"{gx:+d}" if gx else "0",
            fill=tick_color,
            font=font_small,
        )
    for gy in (-2, 0, 2):
        _, py = _manim_to_tile_px(0.0, gy, tile_w, tile_h)
        draw.line([(0, py), (tile_w, py)], fill=grid_color, width=1)
        draw.text((3, py + 2), f"{gy:+d}" if gy else "0", fill=tick_color, font=font_small)

    # Dashed SAFE_FRAME boundary (luma-adaptive Prussian cobalt vs chalk sky blue)
    sx0, sy0 = _manim_to_tile_px(SAFE_X_MIN, SAFE_Y_MAX, tile_w, tile_h)
    sx1, sy1 = _manim_to_tile_px(SAFE_X_MAX, SAFE_Y_MIN, tile_w, tile_h)
    dash = 8
    for x in range(sx0, sx1, dash * 2):
        draw.line([(x, sy0), (min(x + dash, sx1), sy0)], fill=safe_color, width=1)
        draw.line([(x, sy1), (min(x + dash, sx1), sy1)], fill=safe_color, width=1)
    for y in range(sy0, sy1, dash * 2):
        draw.line([(sx0, y), (sx0, min(y + dash, sy1))], fill=safe_color, width=1)
        draw.line([(sx1, y), (sx1, min(y + dash, sy1))], fill=safe_color, width=1)

    # Hatched BOTTOM_CAPTION_SAFE strip
    _, cap_y0 = _manim_to_tile_px(0.0, CAPTION_Y_MAX, tile_w, tile_h)
    draw.rectangle([(0, cap_y0), (tile_w, tile_h)], fill=cap_fill)
    for hx in range(-tile_h, tile_w, 16):
        draw.line([(hx, tile_h), (hx + (tile_h - cap_y0), cap_y0)], fill=cap_hatch, width=1)
    draw.text((tile_w - 96, cap_y0 + 4), "CAPTION SAFE", fill=cap_label, font=font_small)

    # Top header status bar (18px, above TOP_HEADER)
    draw.rectangle([(0, 0), (tile_w, hdr_h)], fill=hdr_bg)
    status_color = ok_color if geo_ok else err_color
    left_txt = f"[#{tile_index}] {beat_id} | t={timestamp_s:.2f}s | "
    draw.text((6, 2), left_txt, fill=hdr_fg, font=font_hdr)
    bbox = draw.textbbox((6, 2), left_txt, font=font_hdr)
    draw.text((bbox[2], 2), geo_status, fill=status_color, font=font_hdr)

    # Crisp tile border
    draw.rectangle([(0, 0), (tile_w - 1, tile_h - 1)], outline=border_color, width=1)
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
    """Generate luma-adaptive 1920x1080 3x3 visual anchor-grid contact sheet(s)."""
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
        is_light_sheet = bool(chunk_frames) and (_frame_mean_luma_255(chunk_frames[0]) > 140.0)
        sheet_gutter = (232, 226, 213) if is_light_sheet else (20, 28, 25)
        sheet = Image.new("RGB", (sheet_w, sheet_h), sheet_gutter)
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
        producer = str(asset["producer"])
        anchors_file = assets_dir / f"{aid}.anchors.json"
        if producer in render_assets.MOTION_PRODUCERS:
            mp4_file = assets_dir / f"{aid}.mp4"
            png_ok = (assets_dir / f"{aid}.png").is_file() or (
                assets_dir / f"{aid}_keyframe.png"
            ).is_file()
            if (
                not mp4_file.is_file()
                or mp4_file.stat().st_size <= 0
                or not png_ok
                or not anchors_file.is_file()
            ):
                return True
        elif not (assets_dir / f"{aid}.png").is_file() or not anchors_file.is_file():
            return True
        rec = indexed_assets.get(aid)
        if not isinstance(rec, dict):
            return True
        expected_spec_hash = render_assets.expected_asset_spec_hash(
            asset,
            workspace=workspace,
            symbol_palette=symbol_palette,
            templates_dir=t_dir,
            fonts_hash=f_hash,
            assets_dir=assets_dir,
            scene_dir=workspace / "04_scenes" / scene_id,
        )
        if rec.get("spec_hash") != expected_spec_hash:
            return True
    return False


_scene_assets_need_rebuild = _scene_needs_asset_build


def _resolve_project_render_defaults(workspace: Path) -> dict[str, Any]:
    """Read render defaults from active V6 theme and ``project.json`` (bloom permanently off)."""
    theme = ctl_tokens.resolve_theme_dict(workspace, plugin_root=resolve_plugin_root())
    postprod = theme["postprod"]
    theme_sat = float(postprod["saturation_boost"])
    theme_fade_s = float(postprod["scene_edge_fade_s"])
    defaults: dict[str, Any] = {
        "theme_id": str(theme["theme_id"]),
        "theme": theme,
        "math_engine": os.environ.get("CTL_MATH_ENGINE", "typst"),
        "saturation_boost": theme_sat,
        "enable_ambient_canvas": True,
        "enable_bloom": False,
        "scene_edge_fade_s": theme_fade_s,
        "web_scene_workers": 4,
        "enable_web_gate_c": True,
    }
    project_json = workspace / "project.json"
    if project_json.is_file():
        with contextlib.suppress(OSError, ValueError):
            cfg = load_project_manifest(project_json).config
            defaults["math_engine"] = str(cfg.math_engine)
            cfg_sat = float(cfg.saturation_boost)
            # ProjectConfig defaults saturation_boost to 1.00 (defer to active V6 theme)
            if abs(cfg_sat - 1.0) > 1e-6:
                defaults["saturation_boost"] = cfg_sat
            defaults["enable_ambient_canvas"] = bool(cfg.enable_ambient_canvas)
            if cfg.enable_bloom:
                logger.warning(
                    "project.json requests enable_bloom=True, but optical bloom is permanently "
                    "disabled across all V6 themes; forcing enable_bloom=False."
                )
            defaults["enable_bloom"] = False
            defaults["scene_edge_fade_s"] = float(cfg.scene_edge_fade_s)
            defaults["web_scene_workers"] = int(cfg.web_scene_workers)
            defaults["enable_web_gate_c"] = bool(cfg.enable_web_gate_c)
    return defaults


def _load_storyboard_scene(workspace: Path, scene_id: str) -> dict[str, Any] | None:
    """Return raw scene dict for ``scene_id`` from ``director_storyboard.json`` if present."""
    storyboard_path = workspace / "02_pedagogy" / "director_storyboard.json"
    if not storyboard_path.is_file():
        return None
    with contextlib.suppress(OSError, json.JSONDecodeError, ValueError, TypeError):
        sb = json.loads(storyboard_path.read_text(encoding="utf-8"))
        for sc in sb.get("scenes") or []:
            if isinstance(sc, dict) and str(sc.get("scene_id", "")) == scene_id:
                return sc
    return None


def _resolve_scene_engine(workspace: Path, scene_id: str) -> Literal["manim", "web"]:
    """Resolve scene render engine: storyboard ``scene_engine`` -> ``scene.html`` fallback -> ``"manim"``."""
    sc = _load_storyboard_scene(workspace, scene_id)
    if sc is not None:
        raw_engine = sc.get("scene_engine")
        if raw_engine in ("manim", "web"):
            return raw_engine  # type: ignore[return-value]
    scene_dir = workspace / "04_scenes" / scene_id
    if (scene_dir / "scene.html").is_file() and not (scene_dir / "scene.py").is_file():
        return "web"
    return "manim"


def _resolve_scene_moods(workspace: Path) -> dict[str, str]:
    """Map ``scene_id -> music_mood`` from ``director_storyboard.json`` if available."""
    storyboard_path = workspace / "02_pedagogy" / "director_storyboard.json"
    moods: dict[str, str] = {}
    if not storyboard_path.is_file():
        return moods
    with contextlib.suppress(OSError, json.JSONDecodeError, ValueError, TypeError):
        sb = json.loads(storyboard_path.read_text(encoding="utf-8"))
        for sc in sb.get("scenes") or []:
            if isinstance(sc, dict) and sc.get("scene_id"):
                raw_mood = sc.get("music_mood")
                if isinstance(raw_mood, str) and raw_mood.strip():
                    moods[str(sc["scene_id"])] = raw_mood.strip()
    return moods


def _resolve_scene_mood(workspace: Path, scene_id: str) -> str:
    return _resolve_scene_moods(workspace).get(scene_id, "curiosity")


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
        scene_dir = workspace / "04_scenes" / sid
        scene_py = scene_dir / "scene.py"
        scene_html = scene_dir / "scene.html"
        audio_manifest_path = workspace / "03_audio" / f"{sid}_audio_manifest.json"
        if not audio_manifest_path.is_file():
            continue
        sc = scenes_by_id.get(sid)
        if not sc or not sc.get("assets"):
            continue
        raw_engine = sc.get("scene_engine")
        is_web_scene = raw_engine == "web" or (
            raw_engine not in ("manim", "web") and scene_html.is_file() and not scene_py.is_file()
        )
        if is_web_scene:
            if not scene_html.is_file() and not sc.get("web_scene_template"):
                continue
        elif not scene_py.is_file():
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


def _resolve_scene_assets_bundle_hash(scene_dir: Path) -> str:
    """Resolve a scene's compiled ``assets_bundle_hash`` from ``assets/asset_index.json``."""
    asset_index_path = scene_dir / "assets" / "asset_index.json"
    if not asset_index_path.is_file():
        return compute_assets_bundle_hash({})
    try:
        idx_data = json.loads(asset_index_path.read_text(encoding="utf-8"))
        if isinstance(idx_data.get("assets_bundle_hash"), str):
            return idx_data["assets_bundle_hash"]
    except (OSError, json.JSONDecodeError):
        pass
    return file_sha256(asset_index_path)


def _extract_manifest_cues(audio_manifest: Mapping[str, Any]) -> dict[str, float]:
    """Flatten top-level and per-beat audio cue timestamps from a scene audio manifest."""
    cues: dict[str, float] = {}
    top_cues = audio_manifest.get("cues")
    if isinstance(top_cues, Mapping):
        for k, v in top_cues.items():
            with contextlib.suppress(TypeError, ValueError):
                cues[str(k)] = float(v)
    for beat in audio_manifest.get("beats") or []:
        if isinstance(beat, Mapping) and isinstance(beat.get("cues"), Mapping):
            for k, v in beat["cues"].items():
                with contextlib.suppress(TypeError, ValueError):
                    cues[str(k)] = float(v)
    return cues


def _resolve_manifest_duration_s(audio_manifest: Mapping[str, Any]) -> float:
    """Extract total scene duration in seconds from an audio manifest."""
    raw_total = audio_manifest.get("total_scene_duration_s")
    if raw_total is not None:
        with contextlib.suppress(TypeError, ValueError):
            val = float(raw_total)
            if val > 0.0:
                return val
    max_end = 0.0
    for beat in audio_manifest.get("beats") or []:
        if isinstance(beat, Mapping):
            with contextlib.suppress(TypeError, ValueError):
                max_end = max(max_end, float(beat.get("timeline_end_s", 0.0)))
    return max_end


def _find_beat_id_for_time(audio_manifest: Mapping[str, Any], time_s: float) -> str:
    """Locate the beat ID containing ``time_s`` (or nearest beat) for QA contact-sheet labeling."""
    beats = [b for b in (audio_manifest.get("beats") or []) if isinstance(b, Mapping)]
    if not beats:
        return "scene_full"
    best_id = str(beats[0].get("beat_id", "scene_full"))
    best_dist = float("inf")
    for b in beats:
        bid = str(b.get("beat_id", "beat"))
        start_s = float(b.get("timeline_start_s", 0.0))
        end_s = float(b.get("timeline_end_s", start_s))
        if start_s - 1e-6 <= time_s <= end_s + 1e-6:
            return bid
        dist = min(abs(time_s - start_s), abs(time_s - end_s))
        if dist < best_dist:
            best_dist = dist
            best_id = bid
    return best_id


def _build_web_geometry_report(
    scene_id: str,
    audio_manifest: Mapping[str, Any],
    gate_c_report: Mapping[str, Any] | None,
    *,
    duration_s: float,
) -> dict[str, Any]:
    """Convert DOM Gate C results into the exact Manim ``geometry_report.json`` schema."""
    beat_timestamps: list[dict[str, Any]] = []
    for beat in audio_manifest.get("beats") or []:
        if not isinstance(beat, Mapping) or not beat.get("beat_id"):
            continue
        start_s = float(beat.get("timeline_start_s", 0.0))
        end_s = float(beat.get("timeline_end_s", start_s))
        speech_end = float(beat.get("speech_end_s", end_s))
        climax = max(start_s, min(end_s, speech_end - 0.15))
        beat_timestamps.append(
            {
                "beat_id": str(beat["beat_id"]),
                "start_s": round(start_s, 4),
                "end_s": round(end_s, 4),
                "climax_s": round(climax, 4),
            }
        )
    if not beat_timestamps:
        total = round(max(0.0, float(duration_s)), 4)
        beat_timestamps.append(
            {
                "beat_id": "scene_full",
                "start_s": 0.0,
                "end_s": total,
                "climax_s": max(0.0, round(total - 0.15, 4)),
            }
        )

    violations: list[dict[str, Any]] = []
    if isinstance(gate_c_report, Mapping):
        for sev_key, severity in (("errors", "ERROR"), ("warnings", "WARNING")):
            for item in gate_c_report.get(sev_key) or []:
                if not isinstance(item, Mapping):
                    continue
                t_val = float(item.get("t", 0.0))
                code = str(item.get("kind") or f"WEB_GATE_C_{severity}")
                beat_id = _find_beat_id_for_time(audio_manifest, t_val)
                el_desc = item.get("element") or (
                    f"{item['element_a']} vs {item['element_b']}"
                    if ("element_a" in item and "element_b" in item)
                    else None
                )
                label = f"{beat_id}:{el_desc}" if el_desc else beat_id
                detail_parts = [f"{k}={v}" for k, v in item.items() if k not in ("kind", "t")]
                violations.append(
                    {
                        "severity": severity,
                        "code": code,
                        "label": label,
                        "time_s": round(t_val, 4),
                        "detail": "; ".join(detail_parts) if detail_parts else code,
                    }
                )

    error_count = sum(1 for v in violations if v["severity"] == "ERROR")
    warning_count = sum(1 for v in violations if v["severity"] == "WARNING")
    passed = error_count == 0 and (
        bool(gate_c_report.get("passed", True)) if isinstance(gate_c_report, Mapping) else True
    )
    if not passed and error_count == 0 and isinstance(gate_c_report, Mapping):
        error_count = max(1, int(gate_c_report.get("error_count", 1)))

    return {
        "schema_version": "1.0",
        "scene_id": scene_id,
        "passed": passed,
        "error_count": error_count,
        "warning_count": warning_count,
        "beat_timestamps_s": beat_timestamps,
        "violations": violations,
    }


def _build_web_actual_beat_offsets(
    scene_id: str,
    audio_manifest: Mapping[str, Any],
    *,
    fps: int,
    duration_s: float,
    raw_beat_offsets: Mapping[str, Any] | None = None,
) -> ActualBeatOffsets:
    """Build exact planned ``ActualBeatOffsets`` for deterministic ``WebScene`` timelines."""
    manifest_beats = [
        b
        for b in (audio_manifest.get("beats") or [])
        if isinstance(b, Mapping) and b.get("beat_id")
    ]
    if isinstance(raw_beat_offsets, Mapping):
        candidate_dict = dict(raw_beat_offsets)
        candidate_dict["scene_id"] = scene_id
        candidate_dict["fps"] = int(fps)
        with contextlib.suppress(ValueError, TypeError):
            validated = ActualBeatOffsets.model_validate(candidate_dict)
            if (
                not validated.has_overrun
                and len(validated.beats) == len(manifest_beats)
                and abs(validated.actual_total_s - float(duration_s)) <= 0.05
            ):
                return validated

    entries: list[ActualBeatOffsetEntry] = []
    max_end = 0.0
    for b in manifest_beats:
        start_s = round(float(b.get("timeline_start_s", 0.0)), 4)
        end_s = round(float(b.get("timeline_end_s", start_s)), 4)
        max_end = max(max_end, end_s)
        entries.append(
            ActualBeatOffsetEntry(
                beat_id=str(b["beat_id"]),
                planned_start_s=start_s,
                planned_end_s=end_s,
                actual_start_s=start_s,
                actual_end_s=end_s,
                overrun_s=0.0,
                cue_misses=[],
            )
        )
    total_s = round(float(duration_s) if duration_s > 0.0 else max_end, 4)
    return ActualBeatOffsets(
        schema_version="1.0",
        scene_id=scene_id,
        fps=int(fps),
        planned_total_s=total_s,
        actual_total_s=total_s,
        has_overrun=False,
        total_overrun_s=0.0,
        max_overrun_s=0.0,
        beats=entries,
    )


def _normalize_web_sfx_manifest(
    scene_id: str,
    raw_sfx: Mapping[str, Any] | None,
    *,
    fps: int,
) -> SfxEventManifest | None:
    """Validate non-empty ``WebScene`` SFX events into canonical ``SfxEventManifest``."""
    if not isinstance(raw_sfx, Mapping):
        return None
    raw_events = raw_sfx.get("events")
    if not isinstance(raw_events, list) or not raw_events:
        return None
    payload = {
        "schema_version": "1.0",
        "scene_id": scene_id,
        "fps": int(raw_sfx.get("fps") or fps),
        "events": raw_events,
    }
    return SfxEventManifest.model_validate(payload)


def _render_web_scene_single(
    *,
    workspace: Path,
    scene_id: str,
    quality: str,
    profile: dict[str, Any],
    scene_dir: Path,
    audio_manifest_path: Path,
    skip_qa_sheet: bool,
    force: bool,
    effective_bloom: bool,
    resolved_fade_in: float,
    resolved_fade_out: float,
    web_scene_workers: int,
    enable_web_gate_c: bool,
    t0: float,
) -> dict[str, Any]:
    """Render one ``scene_engine='web'`` scene (Tier-A compiled or Tier-B ``scene.html``)."""
    import render_assets

    tier_name = str(profile["tier_name"])
    width_px = int(profile["width"])
    height_px = int(profile["height"])
    fps = int(profile["fps"])

    audio_manifest = json.loads(audio_manifest_path.read_text(encoding="utf-8"))
    duration_s = _resolve_manifest_duration_s(audio_manifest)
    if duration_s <= 0.0:
        return {
            "ok": False,
            "scene_id": scene_id,
            "scene_engine": "web",
            "stage": "web_source",
            "error": f"Audio manifest {audio_manifest_path} has non-positive duration ({duration_s}).",
        }

    scene_dir.mkdir(parents=True, exist_ok=True)
    scene_html = scene_dir / "scene.html"
    storyboard_scene = _load_storyboard_scene(workspace, scene_id)
    raw_template = storyboard_scene.get("web_scene_template") if storyboard_scene else None
    template_name = (
        str(raw_template).strip()
        if isinstance(raw_template, str) and raw_template.strip()
        else None
    )
    raw_spec = storyboard_scene.get("web_scene_spec") if storyboard_scene else None
    web_spec: dict[str, Any] = dict(raw_spec) if isinstance(raw_spec, Mapping) else {}
    raw_exp_ref = storyboard_scene.get("experiment_ref") if storyboard_scene else None
    exp_ref = (
        str(raw_exp_ref).strip() if isinstance(raw_exp_ref, str) and raw_exp_ref.strip() else None
    )

    try:
        resolved_data = render_assets.resolve_web_scene_data(
            web_spec,
            workspace_dir=workspace,
            scene_dir=scene_dir,
            experiment_ref=exp_ref,
        )
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return {
            "ok": False,
            "scene_id": scene_id,
            "scene_engine": "web",
            "stage": "web_source",
            "error": f"Failed to resolve WebScene data payload: {exc}",
        }

    plugin_root = resolve_plugin_root()
    resolved_theme = ctl_tokens.resolve_theme_dict(workspace, plugin_root=plugin_root)
    tokens_dict = ctl_tokens.compile_tokens_dict(resolved_theme)
    tokens_hash = ctl_tokens.tokens_sha256(
        theme_id=str(resolved_theme["theme_id"]), plugin_root=plugin_root
    )
    resolved_theme_sha = ctl_tokens.theme_sha256(resolved_theme)

    # Source resolution: Tier-B `scene.html` OR Tier-A compiled into `.web_build/index.html`
    if scene_html.is_file():
        source_html_path = scene_html
        html_text = scene_html.read_text(encoding="utf-8")
        effective_template_name: str | None = (
            None if (template_name is None or template_name == "custom") else template_name
        )
        code_path_rel = f"04_scenes/{scene_id}/scene.html"
    else:
        if not template_name or template_name == "custom":
            return {
                "ok": False,
                "scene_id": scene_id,
                "scene_engine": "web",
                "stage": "web_source",
                "error": (
                    f"Missing WebScene source for {scene_id}: neither {scene_html} nor a "
                    f"storyboard web_scene_template was found."
                ),
            }
        compile_spec = {"duration_s": duration_s, **resolved_data}
        try:
            html_text = render_assets.compile_web_scene_template(
                template_name,
                compile_spec,
                width_px=width_px,
                height_px=height_px,
                workspace_dir=workspace,
                theme=resolved_theme,
                tokens=tokens_dict,
            )
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            return {
                "ok": False,
                "scene_id": scene_id,
                "scene_engine": "web",
                "stage": "web_compile",
                "error": f"Failed to compile WebScene template {template_name!r}: {exc}",
            }
        build_dir = scene_dir / ".web_build"
        build_dir.mkdir(parents=True, exist_ok=True)
        source_html_path = build_dir / "index.html"
        existing_html = (
            source_html_path.read_text(encoding="utf-8") if source_html_path.is_file() else None
        )
        if existing_html != html_text:
            tmp_html = source_html_path.with_name(f"index.tmp.{os.getpid()}.html")
            try:
                tmp_html.write_text(html_text, encoding="utf-8")
                os.replace(tmp_html, source_html_path)
            except BaseException:
                tmp_html.unlink(missing_ok=True)
                raise
        effective_template_name = template_name
        code_path_rel = f"04_scenes/{scene_id}/.web_build/index.html"

    # Step 1: Mandatory Static Web Gate C (`WCTL001`–`WCTL008`)
    web_lint_report = lint_web_scene.lint_web_source(
        html_text,
        path=source_html_path,
        audio_manifest=audio_manifest_path,
    )
    if not web_lint_report.passed:
        return {
            "ok": False,
            "scene_id": scene_id,
            "scene_engine": "web",
            "stage": "web_lint",
            "error": f"WebScene static lint failed with {web_lint_report.error_count} error(s).",
            "lint_report": web_lint_report.to_dict(),
        }

    # Step 2: Scene-level SHA-256 N4 Cache Check (zero API / zero browser boot on hit)
    vendor_dir = ctl_tokens.resolve_vendor_dir(plugin_root)
    web_kit_hash = ctl_tokens.web_kit_sha256(vendor_dir)
    vendor_hash = ctl_tokens.vendor_sha256(vendor_dir)
    code_hash = file_sha256(source_html_path)
    audio_manifest_hash = file_sha256(audio_manifest_path)
    assets_bundle_hash = _resolve_scene_assets_bundle_hash(scene_dir)
    data_payload_hash = canonical_sha256(resolved_data)

    web_saturation = 1.00
    render_input_hash = compute_render_input_hash(
        code_sha256=code_hash,
        lecture_kit_sha256=vendor_hash,
        audio_manifest_sha256=audio_manifest_hash,
        assets_bundle_sha256=assets_bundle_hash,
        fps=fps,
        resolution=(width_px, height_px),
        math_engine="web",
        saturation_boost=web_saturation,
        quality=tier_name,  # type: ignore[arg-type]
        enable_bloom=False,
        scene_edge_fade_s=(resolved_fade_in, resolved_fade_out),
        scene_engine="web",
        web_kit_sha256=web_kit_hash,
        tokens_sha256=tokens_hash,
        data_payload_sha256=data_payload_hash,
        theme_sha256=resolved_theme_sha,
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
                        "scene_engine": "web",
                        "code_path": code_path_rel,
                        "status": "cached",
                        "cached": True,
                        "render_meta": existing.model_dump(mode="json"),
                    }
            except (OSError, ValueError, KeyError, RuntimeError):
                continue

    # Step 3: Isolated Playwright CDP WebScene Render + Runtime DOM Gate C
    web_tier_dir = scene_dir / ".web_build" / tier_name
    web_tier_dir.mkdir(parents=True, exist_ok=True)
    raw_mp4 = web_tier_dir / f"{scene_id}_raw.mp4"
    raw_mp4.unlink(missing_ok=True)

    # Clear stale sidecars before rendering so prior-run violations/SFX never leak
    (scene_dir / "geometry_report.json").unlink(missing_ok=True)
    (scene_dir / "web_gate_c_report.json").unlink(missing_ok=True)
    (scene_dir / "actual_beat_offsets.json").unlink(missing_ok=True)
    (scene_dir / "video_overlays.json").unlink(missing_ok=True)
    (scene_dir / "sfx_events.json").unlink(missing_ok=True)
    (scene_dir / "experiment_refs.json").unlink(missing_ok=True)

    manifest_cues = _extract_manifest_cues(audio_manifest)
    gate_c_fn: Callable[[Any], Any] | None = None
    if enable_web_gate_c:

        def _run_gate_c(page: Any) -> dict[str, Any]:
            return lint_web_scene.run_dom_gate_c(
                page,
                cues=manifest_cues,
                duration_s=duration_s,
                width_px=width_px,
                height_px=height_px,
                scene_id=scene_id,
            )

        gate_c_fn = _run_gate_c

    # Sync anchors fps with the active render tier (15 draft / 30 final) for beat_offsets & SFX
    web_anchors = dict(audio_manifest)
    web_anchors["fps"] = fps
    web_anchors["scene_id"] = scene_id
    web_anchors["total_scene_duration_s"] = duration_s

    # Avoid spawning nested ProcessPoolExecutor inside a daemonic batch worker process
    effective_web_workers = (
        1 if multiprocessing.current_process().daemon else max(1, int(web_scene_workers))
    )

    try:
        web_res = render_assets.render_web_scene_to_raw_mp4(
            source_html_path,
            out_mp4=raw_mp4,
            duration_s=duration_s,
            width_px=width_px,
            height_px=height_px,
            fps=fps,
            tokens=tokens_dict,
            data=resolved_data,
            anchors=web_anchors,
            mode="render",
            scene_dir=scene_dir,
            workspace_dir=workspace,
            template_name=effective_template_name,
            spec=web_spec if web_spec else None,
            max_workers=effective_web_workers,
            gate_c_fn=gate_c_fn,
            vendor_dir=vendor_dir,
            ffmpeg_crf=int(profile["manim_crf"]),
            ffmpeg_preset="ultrafast",
            ffmpeg_gop=int(profile["gop"]),
        )
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
        raw_mp4.unlink(missing_ok=True)
        return {
            "ok": False,
            "scene_id": scene_id,
            "scene_engine": "web",
            "stage": "web_render",
            "error": str(exc),
        }

    # Persist WebScene sidecars: web_gate_c_report.json, geometry_report.json,
    # actual_beat_offsets.json, and (when non-empty) sfx_events.json.
    raw_gate_c = web_res.get("gate_c_report")
    if isinstance(raw_gate_c, Mapping):
        gate_c_payload: dict[str, Any] = dict(raw_gate_c)
    else:
        gate_c_payload = {
            "schema_version": "1.0",
            "scene_id": scene_id,
            "width_px": width_px,
            "height_px": height_px,
            "duration_s": round(duration_s, 4),
            "skipped": not enable_web_gate_c,
            "passed": True,
            "error_count": 0,
            "warning_count": 0,
            "errors": [],
            "warnings": [],
            "checks": {},
        }
    save_json_atomic(scene_dir / "web_gate_c_report.json", gate_c_payload)

    geo_report = _build_web_geometry_report(
        scene_id,
        audio_manifest,
        gate_c_payload if enable_web_gate_c else None,
        duration_s=duration_s,
    )
    save_json_atomic(scene_dir / "geometry_report.json", geo_report)

    offsets_model = _build_web_actual_beat_offsets(
        scene_id,
        audio_manifest,
        fps=fps,
        duration_s=duration_s,
        raw_beat_offsets=web_res.get("beat_offsets"),
    )
    save_json_atomic(scene_dir / "actual_beat_offsets.json", offsets_model)

    sfx_manifest = _normalize_web_sfx_manifest(scene_id, web_res.get("sfx_events"), fps=fps)
    if sfx_manifest is not None:
        save_json_atomic(scene_dir / "sfx_events.json", sfx_manifest)

    # Step 4: FFmpeg Normalization & Stream Parity (saturation=1.00 untouched hex fidelity!)
    try:
        stream_spec = _call_normalize_video_with_ffmpeg(
            raw_mp4,
            out_mp4,
            profile=profile,
            saturation=web_saturation,
            enable_bloom=False,
            edge_fade_in_s=resolved_fade_in,
            edge_fade_out_s=resolved_fade_out,
            video_overlays=None,
            workspace=workspace,
            mask_cache_dir=web_tier_dir / "_overlay_masks",
            theme=resolved_theme,
        )
        raw_mp4.unlink(missing_ok=True)
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
        return {
            "ok": False,
            "scene_id": scene_id,
            "scene_engine": "web",
            "stage": "ffmpeg_normalize",
            "error": str(exc),
        }

    # Step 5: 3x3 Visual Anchor-Grid Contact Sheet & RenderMeta
    contact_sheet_paths: list[str] = []
    if not skip_qa_sheet:
        contact_sheet_paths = generate_contact_sheets(
            source_html_path,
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
        saturation=web_saturation,
        stream_spec=stream_spec,
        geometry_passed=bool(geo_report.get("passed", True)),
        geometry_error_count=int(geo_report.get("error_count", 0)),
        has_timing_overrun=bool(offsets_model.has_overrun),
        max_overrun_s=float(offsets_model.max_overrun_s),
        contact_sheet_paths=contact_sheet_paths,
        render_wall_s=wall_s,
    )
    save_json_atomic(tier_meta_path, meta)
    save_json_atomic(render_meta_path, meta)

    return {
        "ok": True,
        "scene_id": scene_id,
        "scene_engine": "web",
        "code_path": code_path_rel,
        "status": "rendered",
        "cached": False,
        "render_meta": meta.model_dump(mode="json"),
        "web_gate_c_passed": bool(gate_c_payload.get("passed", True)),
        "uses_webgl": bool(web_res.get("uses_webgl", False)),
        "workers_used": int(web_res.get("workers_used", 1)),
    }


def render_single_scene(
    workspace_str: str,
    scene_id: str,
    *,
    quality: str = "draft",
    saturation: float | None = None,
    skip_qa_sheet: bool = False,
    strict_timing: bool = False,
    force: bool = False,
    math_engine: str | None = None,
    ensure_assets: bool = True,
    enable_ambient_canvas: bool | None = None,
    enable_bloom: bool | None = None,
    edge_fade_in_s: float | None = None,
    edge_fade_out_s: float | None = None,
    scene_mood: str | None = None,
    web_scene_workers: int | None = None,
    enable_web_gate_c: bool | None = None,
) -> dict[str, Any]:
    """Render one ManimCE or ``WebScene`` scene inside its isolated per-tier directory.

    Writes ONLY per-scene artifacts (MP4, ``render_meta_<tier>.json``, ``render_meta.json``,
    ``qa_contact_sheet.png``, plus ``geometry_report.json``, ``actual_beat_offsets.json``,
    ``video_overlays.json`` / ``web_gate_c_report.json``, and ``sfx_events.json``).
    Never mutates ``project.json``.
    """
    t0 = time.monotonic()
    workspace = Path(workspace_str).resolve()
    profile = QUALITY_PROFILES[quality]
    tier_name = str(profile["tier_name"])
    scene_dir = workspace / "04_scenes" / scene_id
    scene_py = scene_dir / "scene.py"
    audio_manifest_path = workspace / "03_audio" / f"{scene_id}_audio_manifest.json"
    engine: SceneEngine = _resolve_scene_engine(workspace, scene_id)

    if engine == "manim" and not scene_py.is_file():
        return {"ok": False, "scene_id": scene_id, "error": f"Missing scene script: {scene_py}"}
    if not audio_manifest_path.is_file():
        return {
            "ok": False,
            "scene_id": scene_id,
            "error": f"Missing audio manifest: {audio_manifest_path}",
        }

    defaults = _resolve_project_render_defaults(workspace)
    resolved_theme = defaults["theme"]
    resolved_theme_id = str(resolved_theme["theme_id"])
    resolved_theme_sha = ctl_tokens.theme_sha256(resolved_theme)
    resolved_math_engine = math_engine if math_engine is not None else defaults["math_engine"]
    resolved_sat = float(saturation) if saturation is not None else defaults["saturation_boost"]
    resolved_ambient = (
        bool(enable_ambient_canvas)
        if enable_ambient_canvas is not None
        else defaults["enable_ambient_canvas"]
    )
    if enable_bloom:
        logger.warning(
            "Optical bloom is permanently disabled across all V6 matte chalkboard and archival "
            "paper themes; forcing enable_bloom=False for scene %r.",
            scene_id,
        )
    effective_bloom = False
    resolved_fade_in = (
        float(edge_fade_in_s) if edge_fade_in_s is not None else defaults["scene_edge_fade_s"]
    )
    resolved_fade_out = (
        float(edge_fade_out_s) if edge_fade_out_s is not None else defaults["scene_edge_fade_s"]
    )
    if resolved_fade_in < 0.0 or resolved_fade_out < 0.0:
        return {
            "ok": False,
            "scene_id": scene_id,
            "stage": "config",
            "error": (
                f"Edge fade durations must be >= 0.0; got fade_in={resolved_fade_in}, "
                f"fade_out={resolved_fade_out}."
            ),
        }
    resolved_mood = (
        scene_mood.strip()
        if (isinstance(scene_mood, str) and scene_mood.strip())
        else _resolve_scene_mood(workspace, scene_id)
    )
    resolved_web_workers = (
        int(web_scene_workers) if web_scene_workers is not None else defaults["web_scene_workers"]
    )
    resolved_web_gate_c = (
        bool(enable_web_gate_c) if enable_web_gate_c is not None else defaults["enable_web_gate_c"]
    )

    # Step 0: Ensure storyboard assets exist if invoked standalone (never mutates project.json)
    if ensure_assets:
        _ensure_scene_assets(workspace, scene_id, update_project=False)

    if engine == "web":
        return _render_web_scene_single(
            workspace=workspace,
            scene_id=scene_id,
            quality=quality,
            profile=profile,
            scene_dir=scene_dir,
            audio_manifest_path=audio_manifest_path,
            skip_qa_sheet=skip_qa_sheet,
            force=force,
            effective_bloom=False,
            resolved_fade_in=resolved_fade_in,
            resolved_fade_out=resolved_fade_out,
            web_scene_workers=resolved_web_workers,
            enable_web_gate_c=resolved_web_gate_c,
            t0=t0,
        )

    # Step 1: Mandatory pre-flight AST gate
    lint_report = lint_scene.lint_file(
        scene_py,
        audio_manifest=audio_manifest_path,
        math_engine=resolved_math_engine,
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
    lecture_kit_hash = file_sha256(SCRIPTS_DIR / "lecture_kit.py")
    audio_manifest_hash = file_sha256(audio_manifest_path)
    assets_bundle_hash = _resolve_scene_assets_bundle_hash(scene_dir)

    overlays_path = scene_dir / "video_overlays.json"
    exp_refs_path = scene_dir / "experiment_refs.json"
    pre_overlays_sha = file_sha256_or_none(overlays_path) if quality == "final" else None
    pre_exp_refs_sha, pre_exp_refs_valid = _resolve_experiment_refs_state(workspace, exp_refs_path)
    pre_book_lut_sha: str | None = None
    if quality == "final" and overlays_path.is_file():
        with contextlib.suppress(OSError, ValueError):
            pre_parsed_overlays = VideoOverlayManifest.model_validate_json(
                overlays_path.read_text(encoding="utf-8")
            )
            if _overlays_require_book_lut(pre_parsed_overlays):
                pre_lut_file = resolve_book_unifier_cube(workspace)
                if pre_lut_file is not None:
                    pre_book_lut_sha = file_sha256(pre_lut_file)

    def _compute_n4_hash(
        overlays_sha: str | None,
        exp_refs_sha: str | None,
        book_lut_sha: str | None,
    ) -> str:
        return compute_render_input_hash(
            code_sha256=code_hash,
            lecture_kit_sha256=lecture_kit_hash,
            audio_manifest_sha256=audio_manifest_hash,
            assets_bundle_sha256=assets_bundle_hash,
            fps=int(profile["fps"]),
            resolution=(int(profile["width"]), int(profile["height"])),
            math_engine=resolved_math_engine,
            saturation_boost=resolved_sat,
            quality=tier_name,  # type: ignore[arg-type]
            enable_ambient_canvas=resolved_ambient,
            enable_bloom=effective_bloom,
            scene_edge_fade_s=(resolved_fade_in, resolved_fade_out),
            video_overlays_sha256=overlays_sha,
            experiment_refs_sha256=exp_refs_sha,
            book_lut_sha256=book_lut_sha,
            theme_sha256=resolved_theme_sha,
        )

    render_input_hash = _compute_n4_hash(pre_overlays_sha, pre_exp_refs_sha, pre_book_lut_sha)

    out_mp4 = scene_dir / str(profile["mp4_name"])
    tier_meta_path = _tier_render_meta_path(scene_dir, quality)
    render_meta_path = scene_dir / "render_meta.json"
    if not force and pre_exp_refs_valid and out_mp4.is_file():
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
                        "scene_engine": "manim",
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

    plugin_root = resolve_plugin_root()
    theme_json_path = ctl_tokens.resolve_themes_dir(plugin_root) / f"{resolved_theme_id}.json"
    backdrop_path = resolve_ambient_backdrop_path(resolved_theme, resolved_mood)

    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{SCRIPTS_DIR}{os.pathsep}{existing_pp}" if existing_pp else str(SCRIPTS_DIR)
    )
    env["CTL_AUDIO_MANIFEST"] = str(audio_manifest_path)
    env["CTL_SCENE_DIR"] = str(scene_dir)
    env["CTL_PLUGIN_ROOT"] = str(plugin_root)
    env["CTL_MATH_ENGINE"] = resolved_math_engine
    env["CTL_AMBIENT_CANVAS"] = "1" if resolved_ambient else "0"
    env["CTL_SCENE_MOOD"] = resolved_mood
    env["CTL_RENDER_QUALITY"] = quality
    env["CTL_THEME"] = resolved_theme_id
    if theme_json_path.is_file():
        env["CTL_THEME_JSON"] = str(theme_json_path)
    if resolved_ambient and backdrop_path is not None:
        env["CTL_AMBIENT_BACKDROP"] = str(backdrop_path)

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
    # geometry violations, beat offsets, video overlay slots, SFX cues, or experiment refs
    # can never leak across renders.
    (scene_dir / "geometry_report.json").unlink(missing_ok=True)
    (scene_dir / "actual_beat_offsets.json").unlink(missing_ok=True)
    overlays_path.unlink(missing_ok=True)
    (scene_dir / "sfx_events.json").unlink(missing_ok=True)
    exp_refs_path.unlink(missing_ok=True)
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

    # Step 4: Single-pass FFmpeg theme color grade, overlays & canonical H.264 encode
    post_book_lut_path: Path | None = None
    try:
        video_overlays_manifest: VideoOverlayManifest | None = None
        if quality == "final" and overlays_path.is_file():
            parsed_overlays = VideoOverlayManifest.model_validate_json(
                overlays_path.read_text(encoding="utf-8")
            )
            if parsed_overlays.overlays:
                video_overlays_manifest = parsed_overlays

        if quality == "final" and _overlays_require_book_lut(video_overlays_manifest):
            post_book_lut_path = resolve_book_unifier_cube(workspace)

        raw_mp4 = _find_manim_intermediate_mp4(media_dir, scene_class)
        stream_spec = _call_normalize_video_with_ffmpeg(
            raw_mp4,
            out_mp4,
            profile=profile,
            saturation=resolved_sat,
            enable_bloom=False,
            edge_fade_in_s=resolved_fade_in,
            edge_fade_out_s=resolved_fade_out,
            video_overlays=video_overlays_manifest,
            workspace=workspace,
            mask_cache_dir=media_dir / "_overlay_masks",
            book_lut_path=post_book_lut_path,
            theme=resolved_theme,
        )
        raw_mp4.unlink(missing_ok=True)
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
        return {
            "ok": False,
            "scene_id": scene_id,
            "stage": "ffmpeg_normalize",
            "error": str(exc),
        }

    # Re-sync render_input_hash with newly written video_overlays.json, experiment_refs.json,
    # and book_unifier.cube (when active) so the next identical run hits the scene-level cache.
    post_overlays_sha = file_sha256_or_none(overlays_path) if quality == "final" else None
    post_exp_refs_sha, _ = _resolve_experiment_refs_state(workspace, exp_refs_path)
    post_book_lut_sha = (
        file_sha256(post_book_lut_path)
        if (quality == "final" and post_book_lut_path is not None)
        else None
    )
    if (post_overlays_sha, post_exp_refs_sha, post_book_lut_sha) != (
        pre_overlays_sha,
        pre_exp_refs_sha,
        pre_book_lut_sha,
    ):
        render_input_hash = _compute_n4_hash(
            post_overlays_sha, post_exp_refs_sha, post_book_lut_sha
        )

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
        saturation=round(float(resolved_sat), 2),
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
        "scene_engine": "manim",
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
            d.name
            for d in scenes_root.iterdir()
            if d.is_dir() and ((d / "scene.py").is_file() or (d / "scene.html").is_file())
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
        engine = res.get("scene_engine")
        if engine in ("manim", "web"):
            entry.scene_engine = engine
            if engine == "web":
                code_path = res.get("code_path")
                if isinstance(code_path, str) and code_path:
                    entry.code_path = code_path
        entry.code_hash = meta_dict["code_hash"]
        entry.render_input_hash = meta_dict["render_input_hash"]
        entry.duration_s = float(meta_dict["stream_spec"]["duration_s"])
        entry.geometry_passed = bool(meta_dict["geometry_passed"])
        if meta_dict["quality"] == "draft_480p15":
            entry.draft_mp4_path = meta_dict["artifact_path"]
            entry.draft_render_hash = meta_dict["render_input_hash"]
            if entry.status in (
                "pending",
                "stale",
                "audio_ready",
                "assets_ready",
                "draft_rendered",
                "qa_failed",
            ):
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
    saturation: float | None = None,
    skip_qa_sheet: bool = False,
    strict_timing: bool = False,
    force: bool = False,
    enable_ambient_canvas: bool | None = None,
    enable_bloom: bool | None = None,
    edge_fade_in_s: float | None = None,
    edge_fade_out_s: float | None = None,
    web_scene_workers: int | None = None,
    enable_web_gate_c: bool | None = None,
) -> dict[str, Any]:
    """Render one or more scenes concurrently, atomically merging results into ``project.json``."""
    ws = workspace.resolve()
    if scenes_arg.strip().lower() == "all":
        scene_ids = list(dict.fromkeys(_discover_workspace_scene_ids(ws)))
    else:
        scene_ids = list(dict.fromkeys(s.strip() for s in scenes_arg.split(",") if s.strip()))
    if not scene_ids:
        raise ValueError(f"No scenes resolved for --scenes {scenes_arg!r} in {ws}")

    defaults = _resolve_project_render_defaults(ws)
    math_engine = defaults["math_engine"]
    resolved_sat = float(saturation) if saturation is not None else defaults["saturation_boost"]
    resolved_ambient = (
        bool(enable_ambient_canvas)
        if enable_ambient_canvas is not None
        else defaults["enable_ambient_canvas"]
    )
    if enable_bloom:
        logger.warning(
            "Optical bloom is permanently disabled across all V6 matte chalkboard and archival "
            "paper themes; forcing enable_bloom=False."
        )
    resolved_bloom = False
    resolved_fade_in = (
        float(edge_fade_in_s) if edge_fade_in_s is not None else defaults["scene_edge_fade_s"]
    )
    resolved_fade_out = (
        float(edge_fade_out_s) if edge_fade_out_s is not None else defaults["scene_edge_fade_s"]
    )
    resolved_web_workers = (
        int(web_scene_workers) if web_scene_workers is not None else defaults["web_scene_workers"]
    )
    resolved_web_gate_c = (
        bool(enable_web_gate_c) if enable_web_gate_c is not None else defaults["enable_web_gate_c"]
    )
    if resolved_fade_in < 0.0 or resolved_fade_out < 0.0:
        raise ValueError(
            f"Edge fade durations must be >= 0.0; got fade_in={resolved_fade_in}, "
            f"fade_out={resolved_fade_out}."
        )
    scene_moods = _resolve_scene_moods(ws)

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
                saturation=resolved_sat,
                skip_qa_sheet=skip_qa_sheet,
                strict_timing=strict_timing,
                force=force,
                math_engine=math_engine,
                ensure_assets=False,
                enable_ambient_canvas=resolved_ambient,
                enable_bloom=resolved_bloom,
                edge_fade_in_s=resolved_fade_in,
                edge_fade_out_s=resolved_fade_out,
                scene_mood=scene_moods.get(sid, "curiosity"),
                web_scene_workers=resolved_web_workers,
                enable_web_gate_c=resolved_web_gate_c,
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
                    saturation=resolved_sat,
                    skip_qa_sheet=skip_qa_sheet,
                    strict_timing=strict_timing,
                    force=force,
                    math_engine=math_engine,
                    ensure_assets=False,
                    enable_ambient_canvas=resolved_ambient,
                    enable_bloom=resolved_bloom,
                    edge_fade_in_s=resolved_fade_in,
                    edge_fade_out_s=resolved_fade_out,
                    scene_mood=scene_moods.get(sid, "curiosity"),
                    web_scene_workers=resolved_web_workers,
                    enable_web_gate_c=resolved_web_gate_c,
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
        description=(
            "Render ManimCE v0.22.1 & Playwright WebScene lecture scenes with isolated caches, "
            "single-pass V6 theme-calibrated Step 4 FFmpeg post-production, and luma-adaptive 3x3 QA sheets."
        ),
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
        default=None,
        help=(
            "FFmpeg eq=saturation multiplier (default: active theme postprod.saturation_boost — "
            "1.04 warm_chalkboard, 1.02 light paper)."
        ),
    )

    bloom_grp = parser.add_mutually_exclusive_group()
    bloom_grp.add_argument(
        "--enable-bloom",
        "--bloom",
        action="store_true",
        dest="enable_bloom",
        default=None,
        help="Deprecated no-op: optical bloom is permanently disabled across all V6 themes.",
    )
    bloom_grp.add_argument(
        "--no-bloom",
        action="store_false",
        dest="enable_bloom",
        help="Keep optical bloom disabled (always off in V6).",
    )

    ambient_grp = parser.add_mutually_exclusive_group()
    ambient_grp.add_argument(
        "--ambient-canvas",
        "--enable-ambient-canvas",
        action="store_true",
        dest="enable_ambient_canvas",
        default=None,
        help="Enable themed ambient canvas backdrop (default: project.config.enable_ambient_canvas).",
    )
    ambient_grp.add_argument(
        "--no-ambient-canvas",
        action="store_false",
        dest="enable_ambient_canvas",
        help="Disable themed ambient canvas backdrop (fallback to solid theme canvas_bg).",
    )

    parser.add_argument(
        "--edge-dip-s",
        type=float,
        default=None,
        help=(
            "Symmetric theme-matched edge dip fade-in/out duration in seconds "
            "(default: theme postprod.scene_edge_fade_s / 0.25; 0 disables)."
        ),
    )
    parser.add_argument(
        "--edge-fade-in",
        type=float,
        default=None,
        help="Override theme-matched edge fade-in duration in seconds.",
    )
    parser.add_argument(
        "--edge-fade-out",
        type=float,
        default=None,
        help="Override theme-matched edge fade-out duration in seconds.",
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
    edge_fade_in = args.edge_fade_in if args.edge_fade_in is not None else args.edge_dip_s
    edge_fade_out = args.edge_fade_out if args.edge_fade_out is not None else args.edge_dip_s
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
            enable_ambient_canvas=args.enable_ambient_canvas,
            enable_bloom=args.enable_bloom,
            edge_fade_in_s=edge_fade_in,
            edge_fade_out_s=edge_fade_out,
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
