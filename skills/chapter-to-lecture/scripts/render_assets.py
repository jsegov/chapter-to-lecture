"""Build-time asset compiler for ``chapter-to-lecture`` (Stage 4).

Compiles ``director_storyboard.json`` ``scenes[].assets[]`` into content-addressed
3x transparent theme-matched RGBA PNGs, deterministic 30fps MP4 clips, and unified v1.0
``AssetAnchorsManifest`` JSONs under ``04_scenes/<scene_id>/assets/`` via six producers:
  1. ``html_card`` — Playwright reusing local Chrome (``channel="chrome"`` -> ``msedge``
     -> ``chromium-headless-shell``) + Jinja2 + Lucide ``icon()`` + Pygments + offline ``.ttf`` fonts.
  2. ``d2_diagram`` — ``d2lang v0.12.1`` (TALA layout, dynamic ``build_d2_preamble(theme)``,
     native Go PNG, ``--stdout-format=json`` + SVG ``viewBox`` zero-drift coordinate projection).
  3. ``mpl_chart`` — Matplotlib + Seaborn (dynamic ``build_mpl_rcparams(theme)``,
     ``ctl_{theme_id}_seq`` / ``ctl_theme_seq``, ``masked_hatch``, 300 DPI, ``transparent=True``,
     exact ``ax.transData`` anchors).
  4. ``html_motion`` — Deterministic Playwright CDP virtual-clock (``window.__ctlSetTime``)
     30fps H.264/bt709 MP4 clip + RGBA keyframe PNG + ``[data-anchor]`` manifest (``$0`` API).
  5. ``editorial_plate`` / 6. ``icon_emblem`` — Native ``gemini-nano-banana-3`` GenMedia
     producer with dual-polarity unification baker, Gate B.5 QA, and clean ``deterministic_pro`` fallback.

CLI usage:
    python render_assets.py --workspace <dir> --scenes all|<ids>
        [--spec-file <specs.json>] [--card-engine playwright|takumi]
        [--visual-tier deterministic_pro|editorial_standard] [--no-genmedia]
        [--batch] [--skip-vlm-qa] [--visual-bible <path>] [--force] [--json]
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import contextlib
import difflib
import html as html_lib
import io
import json
import logging
import math
import mimetypes
import multiprocessing
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, Self
from urllib.parse import unquote, urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup
from PIL import Image
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.util import ClassNotFound

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ctl_tokens
from schemas import (
    AssetAnchorsManifest,
    AssetCacheRecord,
    AssetQaChecks,
    AssetSpec,
    BookVisualBible,
    CanvasPx,
    NormalizedBox,
    canonical_sha256,
    compute_asset_spec_hash,
    compute_assets_bundle_hash,
    file_sha256,
    load_project_manifest,
    load_visual_bible,
    save_json_atomic,
    save_project_manifest,
    short_hash,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Exceptions & Path Resolution
# ---------------------------------------------------------------------------


class AssetRenderError(RuntimeError):
    """Base error raised when an asset fails compilation or QA."""


class CardOverflowError(AssetRenderError):
    """Raised when an HTML card overflows ``#card-root`` or has a zero-size anchor."""


class MissingAnchorError(AssetRenderError):
    """Raised when ``expected_anchors`` or ``expected_routes`` are missing from output."""


def resolve_plugin_root() -> Path:
    for env_var in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        root = os.environ.get(env_var)
        if root and Path(root).is_dir():
            return Path(root).resolve()
    return Path(__file__).resolve().parents[3]


def resolve_fonts_dir() -> Path:
    return resolve_plugin_root() / "assets" / "fonts"


def resolve_icons_dir() -> Path:
    return resolve_plugin_root() / "assets" / "icons"


def resolve_backgrounds_dir() -> Path:
    return resolve_plugin_root() / "assets" / "backgrounds"


def resolve_skill_assets_dir() -> Path:
    """Resolve ``<PLUGIN_ROOT>/skills/chapter-to-lecture/assets``."""
    return ctl_tokens.resolve_skill_assets_dir(resolve_plugin_root())


def resolve_tokens_path() -> Path:
    """Resolve ``<PLUGIN_ROOT>/skills/chapter-to-lecture/assets/ctl_tokens.json``."""
    return resolve_skill_assets_dir() / "ctl_tokens.json"


def resolve_vendor_dir() -> Path:
    """Resolve ``<PLUGIN_ROOT>/skills/chapter-to-lecture/assets/vendor``."""
    return resolve_skill_assets_dir() / "vendor"


def resolve_templates_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "templates"


def resolve_web_scenes_dir() -> Path:
    """Resolve ``skills/chapter-to-lecture/templates/web_scenes``."""
    return resolve_templates_dir() / "web_scenes"


def resolve_icons_path() -> Path:
    """Resolve bundled ``assets/icons/lucide_paths.json`` Lucide vector manifest."""
    return resolve_icons_dir() / "lucide_paths.json"


_LUCIDE_ALIASES: dict[str, str] = {
    "check-circle": "check-circle-2",
    "alert": "alert-triangle",
    "warning": "alert-triangle",
    "funnel": "filter",
    "code": "code-2",
    "bar-chart": "bar-chart-3",
    "building": "building-2",
    "git-commit": "git-commit-horizontal",
}

_LUCIDE_CACHE: dict[str, Any] | None = None
_LUCIDE_CACHE_PATH: Path | None = None


def _load_lucide_manifest(icons_path: Path | None = None) -> dict[str, Any]:
    """Load and cache ``assets/icons/lucide_paths.json`` once per resolved path."""
    global _LUCIDE_CACHE, _LUCIDE_CACHE_PATH
    path = (icons_path or resolve_icons_path()).resolve()
    if _LUCIDE_CACHE is not None and _LUCIDE_CACHE_PATH == path:
        return _LUCIDE_CACHE
    if not path.is_file():
        raise FileNotFoundError(f"Bundled Lucide icon manifest not found at {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    _LUCIDE_CACHE = data
    _LUCIDE_CACHE_PATH = path
    return data


def _fmt_svg_num(val: float) -> str:
    fval = float(val)
    if fval.is_integer():
        return str(int(fval))
    return f"{fval:g}"


def _format_svg_points(raw_points: Any) -> str:
    if isinstance(raw_points, str):
        return html_lib.escape(raw_points, quote=True)
    pairs: list[str] = []
    for pt in raw_points:
        pairs.append(f"{_fmt_svg_num(pt[0])},{_fmt_svg_num(pt[1])}")
    return " ".join(pairs)


def _render_lucide_primitive_svg(prim: Mapping[str, Any]) -> str:
    ptype = str(prim["type"]).lower()
    if ptype == "path":
        d_attr = html_lib.escape(str(prim["d"]), quote=True)
        return f'<path d="{d_attr}" />'
    if ptype == "circle":
        return (
            f'<circle cx="{_fmt_svg_num(prim["cx"])}" '
            f'cy="{_fmt_svg_num(prim["cy"])}" '
            f'r="{_fmt_svg_num(prim["r"])}" />'
        )
    if ptype == "ellipse":
        return (
            f'<ellipse cx="{_fmt_svg_num(prim["cx"])}" '
            f'cy="{_fmt_svg_num(prim["cy"])}" '
            f'rx="{_fmt_svg_num(prim["rx"])}" '
            f'ry="{_fmt_svg_num(prim["ry"])}" />'
        )
    if ptype == "rect":
        attrs = [
            f'x="{_fmt_svg_num(prim["x"])}"',
            f'y="{_fmt_svg_num(prim["y"])}"',
            f'width="{_fmt_svg_num(prim["width"])}"',
            f'height="{_fmt_svg_num(prim["height"])}"',
        ]
        if prim.get("rx") is not None:
            attrs.append(f'rx="{_fmt_svg_num(prim["rx"])}"')
        if prim.get("ry") is not None:
            attrs.append(f'ry="{_fmt_svg_num(prim["ry"])}"')
        return f"<rect {' '.join(attrs)} />"
    if ptype == "line":
        return (
            f'<line x1="{_fmt_svg_num(prim["x1"])}" '
            f'y1="{_fmt_svg_num(prim["y1"])}" '
            f'x2="{_fmt_svg_num(prim["x2"])}" '
            f'y2="{_fmt_svg_num(prim["y2"])}" />'
        )
    if ptype == "polyline":
        return f'<polyline points="{_format_svg_points(prim["points"])}" />'
    if ptype == "polygon":
        return f'<polygon points="{_format_svg_points(prim["points"])}" />'
    raise ValueError(f"Unsupported Lucide SVG primitive type: {ptype!r}")


def render_lucide_svg_icon(
    name: str,
    color: str = "currentColor",
    size: float = 24,
    stroke_width: float = 2.0,
    *,
    icons_path: Path | None = None,
) -> Markup:
    """Render a bundled Lucide icon as clean inline ``<svg>`` wrapped in ``markupsafe.Markup``.

    Registered as the ``icon(name, color="currentColor", size=24, stroke_width=2.0)`` Jinja2
    global in HTML card, WebScene, and motion templates.
    """
    manifest = _load_lucide_manifest(icons_path)
    icons: dict[str, Any] = manifest.get("icons") or {}
    key = name.strip().lower().replace("_", "-")
    key = _LUCIDE_ALIASES.get(key, key)
    if key not in icons:
        all_keys = sorted(icons.keys())
        matches = difflib.get_close_matches(key, all_keys, n=5)
        sample = ", ".join(matches if matches else all_keys[:8])
        label = "Close matches" if matches else "Sample available icons"
        raise KeyError(f"Unknown Lucide icon {name!r}. {label}: {sample}")

    vb = manifest.get("viewBox") or [0, 0, 24, 24]
    vb_str = " ".join(_fmt_svg_num(v) for v in vb)
    escaped_color = html_lib.escape(str(color), quote=True)
    size_str = _fmt_svg_num(size)
    sw_str = _fmt_svg_num(stroke_width)
    inner = "".join(_render_lucide_primitive_svg(p) for p in icons[key].get("primitives", []))
    svg = (
        f'<svg class="ctl-icon" data-icon="{html_lib.escape(key, quote=True)}" '
        f'width="{size_str}" height="{size_str}" viewBox="{vb_str}" fill="none" '
        f'stroke="{escaped_color}" stroke-width="{sw_str}" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        f"{inner}</svg>"
    )
    return Markup(svg)


_render_lucide_svg_icon = render_lucide_svg_icon


def _coerce_theme_dict(
    theme: Any | None = None,
    *,
    workspace_dir: Path | str | None = None,
    explicit_theme: str | None = None,
) -> dict[str, Any]:
    """Resolve any theme object, theme ID, or workspace path into a V6 ``ThemeManifest`` dict."""
    if theme is not None:
        if isinstance(theme, str):
            return ctl_tokens.load_theme_dict(theme, plugin_root=resolve_plugin_root())
        if hasattr(theme, "model_dump"):
            return dict(theme.model_dump(mode="json"))
        if isinstance(theme, Mapping):
            if "baker" in theme and "postprod" in theme and "sub_engines" in theme:
                return dict(theme)
            tid = theme.get("theme_id")
            if isinstance(tid, str) and tid.strip():
                return ctl_tokens.load_theme_dict(tid, plugin_root=resolve_plugin_root())
    return ctl_tokens.resolve_theme_dict(
        workspace_dir,
        explicit_theme=explicit_theme,
        plugin_root=resolve_plugin_root(),
    )


def _resolve_theme_and_tokens(
    *,
    theme: Any | None = None,
    tokens: Mapping[str, Any] | None = None,
    workspace_dir: Path | str | None = None,
    explicit_theme: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve ``(theme_dict, compiled_tokens_dict)`` for rendering and Playwright routes."""
    if tokens is not None:
        tok_dict = dict(tokens)
        if theme is not None:
            resolved_theme = _coerce_theme_dict(
                theme, workspace_dir=workspace_dir, explicit_theme=explicit_theme
            )
        else:
            tid = tok_dict.get("theme_id")
            resolved_theme = (
                ctl_tokens.load_theme_dict(str(tid), plugin_root=resolve_plugin_root())
                if isinstance(tid, str) and tid.strip()
                else _coerce_theme_dict(workspace_dir=workspace_dir, explicit_theme=explicit_theme)
            )
        return resolved_theme, tok_dict
    resolved_theme = _coerce_theme_dict(
        theme, workspace_dir=workspace_dir, explicit_theme=explicit_theme
    )
    return resolved_theme, ctl_tokens.compile_tokens_dict(resolved_theme)


def _compute_font_dir_hash(fonts_dir: Path) -> str:
    entries = {p.name: file_sha256(p) for p in sorted(fonts_dir.glob("*.ttf"))}
    return canonical_sha256(entries)


def _clamp01(val: float) -> float:
    return max(0.0, min(1.0, float(val)))


def _atomic_link_or_copy(src: Path, dst: Path) -> None:
    """Publish stable ``<asset_id>.png`` / ``.anchors.json`` pointing to versioned cache."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f"{dst.name}.tmp.{os.getpid()}")
    tmp.unlink(missing_ok=True)
    if os.name != "nt":
        try:
            os.symlink(src.name, tmp)
            os.replace(tmp, dst)
            return
        except OSError:
            tmp.unlink(missing_ok=True)
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


# ---------------------------------------------------------------------------
# Pluggable CardRenderer Protocol & Playwright Backend
# ---------------------------------------------------------------------------


class CardRenderer(Protocol):
    """Pluggable HTML-to-PNG + DOM anchor extractor protocol."""

    def render_card(
        self,
        html: str,
        *,
        width_px: int,
        dpr: int,
        out_png: Path,
        expected_anchors: list[str],
    ) -> dict[str, Any]: ...

    def close(self) -> None: ...


CTL_VIRTUAL_ORIGIN = "https://ctl.local"
WEB_SCENE_MAX_DURATION_S = 600.0
DEFAULT_WEB_SCENE_WORKERS = 4
WEB_SCENE_SHARD_MIN_DURATION_S = 10.0
WEB_SCENE_MIN_FRAMES_PER_SHARD = 90
WEB_SCENE_ARCHETYPES: frozenset[str] = frozenset(
    {
        "world_3d_orbit",
        "data_morph_katex",
        "terminal_notebook_replay",
        "trace_stream_panel",
        "act_stinger_v2",
    }
)
WEBGL_ARCHETYPES: frozenset[str] = frozenset({"world_3d_orbit"})

_WEBGL_HTML_RE = re.compile(
    r"(?:WebGLRenderer|getContext\s*\(\s*['\"]webgl2?['\"]|"
    r"""data-webgl\s*=\s*['"]?(?:true|1)['"]?(?=[\s>/])|"""
    r"""data-webgl(?=[\s>/]))""",
    re.IGNORECASE,
)

_SFX_PRIORITY_CUES: frozenset[str] = frozenset({"chime_ponder", "bloom_formula", "thud_alert"})
_SFX_REFRACTORY_S: float = 0.45

_CTL_MIME_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
}


def _guess_ctl_mime_type(path_or_name: str | Path) -> str:
    suffix = Path(str(path_or_name)).suffix.lower()
    if suffix in _CTL_MIME_TYPES:
        return _CTL_MIME_TYPES[suffix]
    guessed, _ = mimetypes.guess_type(str(path_or_name))
    return guessed or "application/octet-stream"


def detect_html_uses_webgl(
    html: str,
    *,
    template_name: str | None = None,
    spec: Mapping[str, Any] | None = None,
) -> bool:
    """Return True if a WebScene archetype, spec, or HTML source uses WebGL/WebGL2."""
    if spec is not None and spec.get("uses_webgl") is True:
        return True
    if template_name:
        clean_tpl = template_name.removesuffix(".html").strip().lower()
        if clean_tpl in WEBGL_ARCHETYPES:
            return True
    return bool(_WEBGL_HTML_RE.search(html or ""))


def choose_web_scene_worker_count(
    *,
    duration_s: float,
    fps: int,
    uses_webgl: bool,
    max_workers: int = DEFAULT_WEB_SCENE_WORKERS,
    cpu_count: int | None = None,
) -> int:
    """Select smart worker count: force 1 for WebGL2; shard 2D scenes > 10s up to max_workers."""
    if uses_webgl:
        return 1
    cap = max(1, int(max_workers))
    if float(duration_s) <= WEB_SCENE_SHARD_MIN_DURATION_S or cap <= 1:
        return 1
    total_frames = max(1, round(float(duration_s) * int(fps)))
    available_cpus = max(1, int(cpu_count if cpu_count is not None else (os.cpu_count() or 1)))
    frame_buckets = max(1, total_frames // WEB_SCENE_MIN_FRAMES_PER_SHARD)
    return max(1, min(cap, available_cpus, frame_buckets))


_EXPERIMENT_ARTIFACT_MARKER_KEYS: frozenset[str] = frozenset(
    {"artifact_sha256", "exp_id", "experiment_id", "source_type", "script_sha256"}
)
_RESERVED_ANCHOR_KEYS: frozenset[str] = frozenset(
    {"fps", "total_scene_duration_s", "cues", "beats", "words", "scene_id", "clip_start_s"}
)


def _validate_spec_depth_parallax(spec: Mapping[str, Any] | None) -> float:
    """Enforce ``abs(depth_parallax_px) <= 6`` on any asset spec supplying ``depth_parallax_px``."""
    if not isinstance(spec, Mapping):
        return 0.0
    raw = spec.get("depth_parallax_px")
    if raw is None:
        return 0.0
    import genmedia_assets

    return genmedia_assets.validate_depth_parallax_px(raw)


def _infer_chapter_dir(
    workspace_dir: Path | None = None,
    scene_dir: Path | None = None,
) -> Path | None:
    if workspace_dir is not None:
        return Path(workspace_dir)
    if scene_dir is not None:
        sd = Path(scene_dir)
        if sd.parent.name == "04_scenes":
            return sd.parents[1]
        if sd.name == "assets" and sd.parents[1].name == "04_scenes":
            return sd.parents[2]
    return None


def _resolve_and_load_data_ref(
    ref_path: str | Path,
    *,
    workspace_dir: Path | None = None,
    scene_dir: Path | None = None,
    require_assertions_passed: bool = False,
) -> tuple[dict[str, Any], str, Path]:
    """Resolve & load ``data_ref`` / ``experiment_ref``; verify Stage 2b artifacts via SHA-256.

    Supports both full workspace-relative paths (``"02_pedagogy/experiments/<exp_id>.json"``)
    and shorthand experiment slugs (``"<exp_id>"``). Any Stage 2b ``ExperimentArtifact`` file
    is strictly verified via ``run_experiments.load_and_verify_experiment()`` so tampered
    metrics, traces, or hashes fail loudly with ``ExperimentIntegrityError`` (``ValueError``).
    """
    import run_experiments

    raw_str = str(ref_path).strip()
    if not raw_str:
        raise ValueError("Empty data_ref / experiment_ref path.")
    raw = Path(raw_str)
    norm_raw = raw_str.replace("\\", "/")
    is_shorthand = "/" not in norm_raw and not norm_raw.endswith(".json")
    chapter_dir = _infer_chapter_dir(workspace_dir=workspace_dir, scene_dir=scene_dir)

    candidates: list[Path] = []
    if raw.is_absolute():
        candidates.append(raw)
    else:
        if chapter_dir is not None:
            if is_shorthand:
                candidates.append(
                    run_experiments.resolve_experiment_artifact_path(chapter_dir, raw_str)
                )
            else:
                candidates.append(chapter_dir / raw)
                if norm_raw.startswith("experiments/"):
                    candidates.append(chapter_dir / "02_pedagogy" / raw)
        if scene_dir is not None and not is_shorthand:
            candidates.append(Path(scene_dir) / raw)
        candidates.append(raw)

    resolved: Path | None = None
    for cand in candidates:
        if cand.is_file():
            resolved = cand
            break
    if resolved is None:
        raise FileNotFoundError(
            f"Referenced WebScene JSON/experiment payload not found: {ref_path!r}"
        )

    norm_resolved = resolved.as_posix()
    in_stage2b_dir = "/02_pedagogy/experiments/" in norm_resolved or norm_resolved.startswith(
        "02_pedagogy/experiments/"
    )

    must_verify_experiment = is_shorthand or in_stage2b_dir
    if not must_verify_experiment:
        try:
            loaded = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON payload at {resolved}: {exc}") from exc
        if isinstance(loaded, dict) and any(k in loaded for k in _EXPERIMENT_ARTIFACT_MARKER_KEYS):
            must_verify_experiment = True
        else:
            payload = loaded if isinstance(loaded, dict) else {"value": loaded}
            return payload, file_sha256(resolved), resolved

    artifact = run_experiments.load_and_verify_experiment(
        resolved,
        require_assertions_passed=require_assertions_passed,
    )
    return artifact.model_dump(mode="json"), artifact.artifact_sha256, resolved


def _load_json_ref(
    ref_path: str | Path,
    *,
    workspace_dir: Path | None = None,
    scene_dir: Path | None = None,
) -> dict[str, Any]:
    payload, _, _ = _resolve_and_load_data_ref(
        ref_path, workspace_dir=workspace_dir, scene_dir=scene_dir
    )
    return payload


def resolve_web_scene_data(
    spec: Mapping[str, Any] | None = None,
    *,
    workspace_dir: Path | None = None,
    scene_dir: Path | None = None,
    experiment_ref: str | None = None,
    data_ref: str | None = None,
) -> dict[str, Any]:
    """Resolve frozen Seam B ``window.__ctlData`` from spec, data_ref, and/or experiment_ref.

    Precedence (lowest -> highest):
      1. ``experiment_ref`` JSON payload (also mirrored under ``merged["experiment"]``)
      2. ``data_ref`` JSON payload
      3. Explicit top-level ``spec`` fields (e.g. ``title``, ``kicker``, ``cell_title``)
      4. Explicit ``spec["data"]`` mapping
    """
    merged: dict[str, Any] = {}

    eff_exp_ref = experiment_ref or (
        str(spec.get("experiment_ref"))
        if (isinstance(spec, Mapping) and spec.get("experiment_ref"))
        else None
    )
    if eff_exp_ref:
        exp_payload = _load_json_ref(eff_exp_ref, workspace_dir=workspace_dir, scene_dir=scene_dir)
        merged.update(exp_payload)
        merged.setdefault("experiment", exp_payload)

    eff_data_ref = data_ref or (
        str(spec.get("data_ref")) if (isinstance(spec, Mapping) and spec.get("data_ref")) else None
    )
    if eff_data_ref:
        ref_payload = _load_json_ref(eff_data_ref, workspace_dir=workspace_dir, scene_dir=scene_dir)
        merged.update(ref_payload)
        if "exp_id" in ref_payload and "artifact_sha256" in ref_payload:
            merged.setdefault("experiment", ref_payload)

    if isinstance(spec, Mapping):
        for k, v in spec.items():
            if k not in ("data", "data_ref", "experiment_ref"):
                merged[k] = v
        if isinstance(spec.get("data"), Mapping):
            merged.update(dict(spec["data"]))
            merged["data"] = dict(spec["data"])

    return merged


def _resolve_audio_manifest_path(
    *,
    workspace_dir: Path | None = None,
    scene_dir: Path | None = None,
    spec: Mapping[str, Any] | None = None,
) -> Path | None:
    """Locate ``<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json`` when available."""
    if isinstance(spec, Mapping):
        explicit = spec.get("audio_manifest_path") or spec.get("audio_manifest")
        if isinstance(explicit, (str, Path)) and str(explicit).strip():
            cand = Path(str(explicit))
            if cand.is_file():
                return cand
            chapter_dir = _infer_chapter_dir(workspace_dir=workspace_dir, scene_dir=scene_dir)
            if chapter_dir is not None and (chapter_dir / cand).is_file():
                return chapter_dir / cand

    chapter_dir = _infer_chapter_dir(workspace_dir=workspace_dir, scene_dir=scene_dir)
    if chapter_dir is None:
        return None

    scene_id: str | None = None
    if isinstance(spec, Mapping) and isinstance(spec.get("scene_id"), str):
        raw_sid = spec["scene_id"].strip()
        if raw_sid:
            scene_id = raw_sid
    if scene_id is None and scene_dir is not None:
        sd = Path(scene_dir)
        scene_id = sd.parent.name if sd.name == "assets" else sd.name
    if not scene_id:
        return None

    manifest_path = chapter_dir / "03_audio" / f"{scene_id}_audio_manifest.json"
    return manifest_path if manifest_path.is_file() else None


def _lookup_stage3_anchor_timestamp(
    ref_expr: Any,
    manifest: Mapping[str, Any],
) -> tuple[float, float | None]:
    """Resolve ``"beat_id:anchor_id"``, bare cue, or numeric offset -> ``(scene_s, beat_start_s)``."""
    if isinstance(ref_expr, (int, float)) and not isinstance(ref_expr, bool):
        return float(ref_expr), None

    raw = str(ref_expr or "").strip()
    if not raw:
        raise ValueError("Empty anchor_map reference expression.")

    beats = [b for b in (manifest.get("beats") or []) if isinstance(b, Mapping)]
    beats_by_id = {str(b.get("beat_id", "")): b for b in beats if b.get("beat_id")}

    if ":" in raw:
        beat_id, rest = raw.split(":", 1)
        beat_id = beat_id.strip()
        anchor_id = rest.strip()
        if anchor_id.startswith("anchor:"):
            anchor_id = anchor_id.removeprefix("anchor:").strip()
        if beat_id not in beats_by_id:
            raise KeyError(
                f"anchor_map references unknown beat_id {beat_id!r} "
                f"(available: {sorted(beats_by_id)})"
            )
        beat = beats_by_id[beat_id]
        b_start = float(beat.get("timeline_start_s", 0.0))
        cues = beat.get("cues") or {}
        if isinstance(cues, Mapping) and anchor_id in cues:
            return float(cues[anchor_id]), b_start
        if anchor_id in ("beat_start", "timeline_start"):
            return b_start, b_start
        if anchor_id == "speech_start":
            return float(beat.get("speech_start_s", b_start)), b_start
        if anchor_id == "speech_end":
            return float(beat.get("speech_end_s", beat.get("timeline_end_s", b_start))), b_start
        if anchor_id in ("beat_end", "timeline_end"):
            return float(beat.get("timeline_end_s", b_start)), b_start
        raise KeyError(
            f"anchor_map references unknown anchor {anchor_id!r} in beat {beat_id!r} "
            f"(available cues: {sorted(cues.keys()) if isinstance(cues, Mapping) else []})"
        )

    cue_key = raw.removeprefix("anchor:").strip() if raw.startswith("anchor:") else raw
    top_cues = manifest.get("cues") or {}
    if isinstance(top_cues, Mapping) and cue_key in top_cues:
        return float(top_cues[cue_key]), None
    for beat in beats:
        cues = beat.get("cues") or {}
        if isinstance(cues, Mapping) and cue_key in cues:
            return float(cues[cue_key]), float(beat.get("timeline_start_s", 0.0))
    if cue_key in beats_by_id:
        b_start = float(beats_by_id[cue_key].get("timeline_start_s", 0.0))
        return b_start, b_start
    raise KeyError(f"anchor_map reference {raw!r} not found in audio manifest.")


def resolve_stage3_anchor_map(
    spec: Mapping[str, Any] | None,
    *,
    workspace_dir: Path | None = None,
    scene_dir: Path | None = None,
    audio_manifest: Mapping[str, Any] | None = None,
) -> tuple[dict[str, float], float, Mapping[str, Any] | None]:
    """Resolve ``spec['anchor_map']`` into clip-relative seconds against Stage 3 audio manifest.

    Returns ``(resolved_anchor_map, clip_start_s, loaded_manifest)``.
    """
    if not isinstance(spec, Mapping):
        return {}, 0.0, audio_manifest
    raw_map = spec.get("anchor_map")
    if not isinstance(raw_map, Mapping) or not raw_map:
        return {}, 0.0, audio_manifest

    manifest = audio_manifest
    if manifest is None:
        manifest_path = _resolve_audio_manifest_path(
            workspace_dir=workspace_dir, scene_dir=scene_dir, spec=spec
        )
        if manifest_path is None:
            raise FileNotFoundError(
                "spec.anchor_map declared but Stage 3 audio manifest "
                "(<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json) was not found."
            )
        loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, Mapping):
            raise ValueError(f"Invalid audio manifest JSON at {manifest_path}")
        manifest = loaded

    raw_resolved: dict[str, tuple[float, float | None, bool]] = {}
    referenced_beat_starts: list[float] = []
    for event_key, expr in raw_map.items():
        if isinstance(expr, (int, float)) and not isinstance(expr, bool):
            raw_resolved[str(event_key)] = (float(expr), None, True)
            continue
        ts_scene, b_start = _lookup_stage3_anchor_timestamp(expr, manifest)
        raw_resolved[str(event_key)] = (ts_scene, b_start, False)
        if b_start is not None:
            referenced_beat_starts.append(b_start)

    # Determine clip origin in scene timeline seconds
    clip_start_s: float
    if spec.get("clip_start_s") is not None:
        clip_start_s = float(spec["clip_start_s"])
    elif spec.get("start_s") is not None:
        clip_start_s = float(spec["start_s"])
    elif isinstance(spec.get("start_beat"), str) and spec["start_beat"].strip():
        clip_start_s, _ = _lookup_stage3_anchor_timestamp(
            f"{spec['start_beat'].strip()}:beat_start", manifest
        )
    elif isinstance(spec.get("clip_start_beat"), str) and spec["clip_start_beat"].strip():
        clip_start_s, _ = _lookup_stage3_anchor_timestamp(
            f"{spec['clip_start_beat'].strip()}:beat_start", manifest
        )
    elif isinstance(spec.get("start_cue"), str) and spec["start_cue"].strip():
        clip_start_s, _ = _lookup_stage3_anchor_timestamp(spec["start_cue"].strip(), manifest)
    elif isinstance(spec.get("start_anchor"), str) and spec["start_anchor"].strip():
        clip_start_s, _ = _lookup_stage3_anchor_timestamp(spec["start_anchor"].strip(), manifest)
    elif audio_manifest is not None:
        # Full-scene WebScene already receives full scene audio_manifest starting at t=0.0
        clip_start_s = 0.0
    elif referenced_beat_starts:
        clip_start_s = min(referenced_beat_starts)
    else:
        clip_start_s = 0.0

    rel_map: dict[str, float] = {}
    for event_key, (ts_val, _b_start, is_literal) in raw_resolved.items():
        rel_t = ts_val if is_literal else max(0.0, ts_val - clip_start_s)
        rel_map[event_key] = round(rel_t, 6)
    return rel_map, round(clip_start_s, 6), manifest


def _shift_beats_clip_relative(
    beats: Sequence[Any],
    *,
    clip_start_s: float,
) -> list[dict[str, Any]]:
    """Return clip-relative copy of audio manifest beats (shifting timestamps by ``clip_start_s``)."""
    shifted: list[dict[str, Any]] = []
    for raw_b in beats:
        if not isinstance(raw_b, Mapping):
            continue
        b = dict(raw_b)
        for fld in ("timeline_start_s", "speech_start_s", "speech_end_s", "timeline_end_s"):
            if isinstance(b.get(fld), (int, float)):
                b[fld] = round(max(0.0, float(b[fld]) - clip_start_s), 6)
        if isinstance(b.get("cues"), Mapping):
            b["cues"] = {
                str(ck): round(max(0.0, float(cv) - clip_start_s), 6)
                for ck, cv in b["cues"].items()
                if isinstance(cv, (int, float))
            }
        if isinstance(b.get("words"), list):
            new_words: list[dict[str, Any]] = []
            for w in b["words"]:
                if isinstance(w, Mapping):
                    wc = dict(w)
                    if isinstance(wc.get("start_s"), (int, float)):
                        wc["start_s"] = round(max(0.0, float(wc["start_s"]) - clip_start_s), 6)
                    if isinstance(wc.get("end_s"), (int, float)):
                        wc["end_s"] = round(max(0.0, float(wc["end_s"]) - clip_start_s), 6)
                    new_words.append(wc)
            b["words"] = new_words
        shifted.append(b)
    return shifted


def _resolve_web_scene_anchors(
    anchors: Mapping[str, Any] | Path | None,
    *,
    duration_s: float,
    fps: int,
    spec: Mapping[str, Any] | None = None,
    workspace_dir: Path | None = None,
    scene_dir: Path | None = None,
) -> dict[str, Any]:
    out: dict[str, Any]
    provided_manifest: Mapping[str, Any] | None = None

    if isinstance(anchors, Path):
        if anchors.is_file():
            loaded = json.loads(anchors.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                out = dict(loaded)
                provided_manifest = loaded
            else:
                out = {}
        else:
            raise FileNotFoundError(f"Audio manifest anchors file not found: {anchors}")
    elif isinstance(anchors, Mapping):
        out = dict(anchors)
        provided_manifest = anchors
    else:
        cues = dict(spec.get("cues") or {}) if isinstance(spec, Mapping) else {}
        beats = list(spec.get("beats") or []) if isinstance(spec, Mapping) else []
        words = list(spec.get("words") or []) if isinstance(spec, Mapping) else []
        out = {
            "fps": int(fps),
            "total_scene_duration_s": round(float(duration_s), 6),
            "cues": cues,
            "beats": beats,
            "words": words,
        }

    out.setdefault("fps", int(fps))
    out.setdefault("total_scene_duration_s", round(float(duration_s), 6))

    if (
        isinstance(spec, Mapping)
        and isinstance(spec.get("anchor_map"), Mapping)
        and spec["anchor_map"]
    ):
        rel_map, clip_start_s, loaded_manifest = resolve_stage3_anchor_map(
            spec,
            workspace_dir=workspace_dir,
            scene_dir=scene_dir,
            audio_manifest=provided_manifest,
        )
        merged_cues = dict(out.get("cues") or {}) if isinstance(out.get("cues"), Mapping) else {}
        merged_cues.update(rel_map)
        out["cues"] = merged_cues
        out["clip_start_s"] = clip_start_s
        if loaded_manifest is not None:
            if not out.get("scene_id") and loaded_manifest.get("scene_id"):
                out["scene_id"] = str(loaded_manifest["scene_id"])
            if not out.get("beats") and isinstance(loaded_manifest.get("beats"), list):
                out["beats"] = _shift_beats_clip_relative(
                    loaded_manifest["beats"], clip_start_s=clip_start_s
                )
        for ev_key, rel_sec in rel_map.items():
            if ev_key not in _RESERVED_ANCHOR_KEYS:
                out[ev_key] = rel_sec

    return out


def _safe_inline_json(obj: Any) -> str:
    return (
        json.dumps(obj if obj is not None else {}, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _build_seam_b_init_script(
    *,
    mode: str = "render",
    tokens: Mapping[str, Any] | None = None,
    data: Mapping[str, Any] | None = None,
    anchors: Mapping[str, Any] | None = None,
) -> str:
    """Build init script injecting frozen Seam B globals before any page script executes."""
    return (
        f"window.__ctlMode = {_safe_inline_json(mode)};\n"
        f"window.__ctlTokens = {_safe_inline_json(dict(tokens) if tokens else {})};\n"
        f"window.__ctlData = {_safe_inline_json(dict(data) if data else {})};\n"
        f"window.__ctlAnchors = {_safe_inline_json(dict(anchors) if anchors else {})};\n"
    )


def _build_ffmpeg_mjpeg_pipe_cmd(
    *,
    ffmpeg_bin: str,
    fps: int,
    frame_count: int,
    out_mp4: Path,
    crf: int = 18,
    preset: str = "medium",
    gop: int = 60,
    level: str = "4.1",
    timescale: int = 30000,
) -> list[str]:
    return [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-framerate",
        str(int(fps)),
        "-i",
        "pipe:0",
        "-frames:v",
        str(int(frame_count)),
        "-vf",
        (
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
            "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
        ),
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-level:v",
        str(level),
        "-preset",
        str(preset),
        "-crf",
        str(int(crf)),
        "-pix_fmt",
        "yuv420p",
        "-g",
        str(int(gop)),
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-video_track_timescale",
        str(int(timescale)),
        "-an",
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]


def _merge_sfx_manifests(
    manifests: list[dict[str, Any] | None],
    *,
    fps: int,
    scene_id: str | None = None,
) -> dict[str, Any] | None:
    """Merge per-shard ``window.__ctlCollectSfx()`` payloads with 450ms refractory parity."""
    valid = [m for m in manifests if isinstance(m, Mapping)]
    if not valid:
        return None
    resolved_scene_id = scene_id or str(valid[0].get("scene_id") or "scene_00_web")
    resolved_fps = int(valid[0].get("fps") or fps)
    seen: set[tuple[int, str]] = set()
    raw_events: list[dict[str, Any]] = []
    for man in valid:
        for ev in man.get("events") or []:
            if not isinstance(ev, Mapping):
                continue
            frame = max(0, int(ev.get("frame", 0)))
            cue_name = str(ev.get("cue_name", ""))
            if not cue_name:
                continue
            key = (frame, cue_name)
            if key in seen:
                continue
            seen.add(key)
            raw_events.append(
                {
                    "frame": frame,
                    "cue_name": cue_name,
                    "volume_db": float(ev.get("volume_db", 0.0)),
                    "beat_id": ev.get("beat_id"),
                }
            )
    raw_events.sort(key=lambda e: (e["frame"], e["cue_name"]))
    filtered: list[dict[str, Any]] = []
    last_time_s = float("-inf")
    for ev in raw_events:
        time_s = ev["frame"] / float(max(1, resolved_fps))
        is_priority = ev["cue_name"] in _SFX_PRIORITY_CUES
        if not is_priority and (time_s - last_time_s) < (_SFX_REFRACTORY_S - 1e-9):
            continue
        last_time_s = max(last_time_s, time_s)
        filtered.append(ev)
    return {
        "schema_version": "1.0",
        "scene_id": resolved_scene_id,
        "fps": resolved_fps,
        "events": filtered,
    }


def _concat_mp4_shards_lossless(
    shard_paths: list[Path],
    out_mp4: Path,
    *,
    ffmpeg_bin: str,
) -> None:
    """Losslessly concatenate ordered shard MP4 files via FFmpeg concat demuxer."""
    if not shard_paths:
        raise AssetRenderError("Cannot concatenate zero MP4 shards.")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_mp4.with_name(f"{out_mp4.stem}.tmp.{os.getpid()}.mp4")
    concat_file = shard_paths[0].parent / "shards_concat.txt"
    lines = []
    for sp in shard_paths:
        escaped = sp.resolve().as_posix().replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
        "-c",
        "copy",
        "-video_track_timescale",
        "30000",
        "-movflags",
        "+faststart",
        str(tmp_mp4),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise AssetRenderError(
                f"FFmpeg lossless shard concat failed (exit {res.returncode}): {res.stderr.strip()}"
            )
        os.replace(tmp_mp4, out_mp4)
    except BaseException:
        tmp_mp4.unlink(missing_ok=True)
        raise


class PlaywrightCardRenderer:
    """Playwright Chromium renderer reusing system Chrome (zero extra download)."""

    def __init__(self) -> None:
        self._pw: Any = None
        self._browser: Any = None
        self.browser_channel: str | None = None

    def _ensure_browser(self) -> Any:
        if self._browser is not None:
            return self._browser
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        sw_args = ["--enable-unsafe-swiftshader"]
        launch_attempts: list[tuple[str, dict[str, Any]]] = [
            ("chrome", {"channel": "chrome", "headless": True, "args": sw_args}),
            ("msedge", {"channel": "msedge", "headless": True, "args": sw_args}),
            ("chromium-headless-shell", {"headless": True, "args": sw_args}),
        ]
        last_exc: Exception | None = None
        for label, kwargs in launch_attempts:
            try:
                self._browser = self._pw.chromium.launch(**kwargs)
                self.browser_channel = label
                return self._browser
            except Exception as exc:  # noqa: BLE001  # Fallback across browser channels
                last_exc = exc
        raise AssetRenderError(
            f"Unable to launch Playwright Chromium (tried chrome, msedge, headless shell): {last_exc}"
        ) from last_exc

    @classmethod
    def _install_ctl_virtual_route(
        cls,
        page: Any,
        *,
        html: str,
        tokens_dict: Mapping[str, Any] | None = None,
        fonts_dir: Path | None = None,
        vendor_dir: Path | None = None,
        icons_dir: Path | None = None,
        backgrounds_dir: Path | None = None,
        scene_dir: Path | None = None,
        workspace_dir: Path | None = None,
        extra_roots: Mapping[str, Path] | None = None,
        allow_file_urls: bool = False,
        blocked_urls: list[str] | None = None,
    ) -> None:
        """Install offline ``https://ctl.local/**`` virtual router (zero open TCP ports).

        Serves strictly from in-memory payloads or validated local roots with path-traversal
        guards (``resolved.is_relative_to(root)``) and aborts every non-``ctl.local`` origin.
        """
        _, resolved_tokens = _resolve_theme_and_tokens(
            tokens=tokens_dict,
            workspace_dir=workspace_dir,
        )
        html_bytes = html.encode("utf-8")
        tokens_json_bytes = json.dumps(resolved_tokens, ensure_ascii=False, indent=2).encode(
            "utf-8"
        )
        tokens_css_bytes = ctl_tokens.render_css_variables(resolved_tokens).encode("utf-8")

        mount_roots: dict[str, Path | None] = {
            "fonts": (fonts_dir or resolve_fonts_dir()).resolve(),
            "vendor": (vendor_dir or resolve_vendor_dir()).resolve(),
            "icons": (icons_dir or resolve_icons_dir()).resolve(),
            "backgrounds": (backgrounds_dir or resolve_backgrounds_dir()).resolve(),
            "scene": scene_dir.resolve() if scene_dir is not None else None,
            "workspace": workspace_dir.resolve() if workspace_dir is not None else None,
        }
        if extra_roots:
            for raw_prefix, raw_root in extra_roots.items():
                clean_prefix = str(raw_prefix).strip().strip("/")
                if not clean_prefix or "/" in clean_prefix:
                    raise ValueError(
                        f"extra_roots mount prefix must be a single path segment; got {raw_prefix!r}"
                    )
                mount_roots[clean_prefix] = Path(raw_root).resolve()

        def _handle_route(route: Any) -> None:
            url = route.request.url
            if url.startswith(("data:", "blob:")):
                route.continue_()
                return
            if allow_file_urls and url.startswith("file://"):
                route.continue_()
                return

            parsed = urlsplit(url)
            if parsed.scheme != "https" or parsed.netloc != "ctl.local":
                if blocked_urls is not None:
                    blocked_urls.append(url)
                route.abort()
                return

            raw_path = unquote(parsed.path or "/")
            if "\x00" in raw_path:
                route.fulfill(
                    status=403,
                    body=b"Forbidden",
                    content_type="text/plain; charset=utf-8",
                )
                return

            if raw_path in ("/", "/index.html"):
                route.fulfill(
                    status=200,
                    body=html_bytes,
                    content_type="text/html; charset=utf-8",
                )
                return
            if raw_path == "/tokens.json":
                route.fulfill(
                    status=200,
                    body=tokens_json_bytes,
                    content_type="application/json; charset=utf-8",
                )
                return
            if raw_path == "/tokens.css":
                route.fulfill(
                    status=200,
                    body=tokens_css_bytes,
                    content_type="text/css; charset=utf-8",
                )
                return

            trimmed = raw_path.lstrip("/")
            if "/" not in trimmed:
                route.fulfill(
                    status=404,
                    body=b"Not Found",
                    content_type="text/plain; charset=utf-8",
                )
                return

            prefix, subpath = trimmed.split("/", 1)
            root = mount_roots.get(prefix)
            if root is None or not subpath:
                route.fulfill(
                    status=404,
                    body=b"Not Found",
                    content_type="text/plain; charset=utf-8",
                )
                return

            target = (root / subpath).resolve()
            if not target.is_relative_to(root):
                route.fulfill(
                    status=403,
                    body=b"Forbidden",
                    content_type="text/plain; charset=utf-8",
                )
                return
            if not target.is_file():
                route.fulfill(
                    status=404,
                    body=b"Not Found",
                    content_type="text/plain; charset=utf-8",
                )
                return

            route.fulfill(
                status=200,
                body=target.read_bytes(),
                content_type=_guess_ctl_mime_type(target),
            )

        page.route("**/*", _handle_route)

    def render_card(
        self,
        html: str,
        *,
        width_px: int,
        dpr: int,
        out_png: Path,
        expected_anchors: list[str],
        tokens_dict: Mapping[str, Any] | None = None,
        fonts_dir: Path | None = None,
        workspace_dir: Path | None = None,
    ) -> dict[str, Any]:
        browser = self._ensure_browser()
        context = browser.new_context(
            viewport={"width": max(width_px + 64, 800), "height": 2400},
            device_scale_factor=float(dpr),
        )
        page = context.new_page()
        self._install_ctl_virtual_route(
            page,
            html=html,
            tokens_dict=tokens_dict,
            fonts_dir=fonts_dir,
            workspace_dir=workspace_dir,
            allow_file_urls=True,
        )
        with tempfile.TemporaryDirectory(prefix="ctl_card_") as tmpdir:
            html_path = Path(tmpdir) / "card.html"
            html_path.write_text(html, encoding="utf-8")
            try:
                page.goto(html_path.as_uri(), wait_until="load")
                page.evaluate("() => document.fonts.ready")

                metrics = page.evaluate(
                    """() => {
                        const root = document.querySelector('#card-root');
                        if (!root) { return { error: 'Missing #card-root element' }; }
                        const rb = root.getBoundingClientRect();
                        const overflowX = Math.max(0, Math.ceil(root.scrollWidth - root.clientWidth));
                        const overflowY = Math.max(0, Math.ceil(root.scrollHeight - root.clientHeight));
                        let maxChildRightOverflow = 0;
                        const anchors = {};
                        const zeroSize = [];
                        for (const el of root.querySelectorAll('[data-anchor]')) {
                            const key = el.getAttribute('data-anchor');
                            const r = el.getBoundingClientRect();
                            if (r.width <= 0 || r.height <= 0) {
                                zeroSize.push(key);
                                continue;
                            }
                            if (r.right > rb.right + 2) {
                                maxChildRightOverflow = Math.max(
                                    maxChildRightOverflow,
                                    Math.ceil(r.right - rb.right)
                                );
                            }
                            anchors[key] = {
                                x: (r.left - rb.left) / rb.width,
                                y: (r.top - rb.top) / rb.height,
                                w: r.width / rb.width,
                                h: r.height / rb.height,
                            };
                        }
                        return {
                            rootWidth: rb.width,
                            rootHeight: rb.height,
                            overflowX: Math.max(overflowX, maxChildRightOverflow),
                            overflowY: overflowY,
                            zeroSize: zeroSize,
                            anchors: anchors,
                        };
                    }"""
                )

                if metrics.get("error"):
                    raise AssetRenderError(str(metrics["error"]))
                if metrics["overflowX"] > 1:
                    raise CardOverflowError(
                        f"HTML card overflows #card-root horizontally by {metrics['overflowX']}px "
                        f"(width_px={width_px})."
                    )
                if metrics["zeroSize"]:
                    raise CardOverflowError(
                        f"HTML card contains zero-size [data-anchor] elements: {metrics['zeroSize']}"
                    )

                tmp_png = out_png.with_name(f"{out_png.stem}.tmp.{os.getpid()}.png")
                try:
                    page.locator("#card-root").screenshot(
                        path=str(tmp_png),
                        type="png",
                        omit_background=True,
                        animations="disabled",
                    )
                    os.replace(tmp_png, out_png)
                except BaseException:
                    tmp_png.unlink(missing_ok=True)
                    raise
            finally:
                page.close()
                context.close()

        with Image.open(out_png) as im:
            phys_w, phys_h = im.size

        norm_anchors: dict[str, dict[str, float]] = {}
        for key, raw_box in metrics["anchors"].items():
            x = _clamp01(raw_box["x"])
            y = _clamp01(raw_box["y"])
            w = _clamp01(min(raw_box["w"], 1.0 - x))
            h = _clamp01(min(raw_box["h"], 1.0 - y))
            if w > 0.0 and h > 0.0:
                norm_anchors[key] = {
                    "x": round(x, 6),
                    "y": round(y, 6),
                    "w": round(w, 6),
                    "h": round(h, 6),
                }

        return {
            "canvas_px": {
                "width": round(float(metrics["rootWidth"])),
                "height": round(float(metrics["rootHeight"])),
                "dpr": dpr,
                "physical_width": phys_w,
                "physical_height": phys_h,
            },
            "anchors": norm_anchors,
            "routes": {},
            "qa_checks": {
                "overflow_x_px": int(metrics["overflowX"]),
                "overflow_y_px": int(metrics["overflowY"]),
            },
        }

    def render_static_viewport(
        self,
        html: str,
        *,
        width_px: int,
        height_px: int,
        out_png: Path,
        extra_roots: Mapping[str, Path] | None = None,
        tokens: Mapping[str, Any] | None = None,
        tokens_dict: Mapping[str, Any] | None = None,
        theme: Any | None = None,
        data: Mapping[str, Any] | None = None,
        fonts_dir: Path | None = None,
        vendor_dir: Path | None = None,
        icons_dir: Path | None = None,
        backgrounds_dir: Path | None = None,
        scene_dir: Path | None = None,
        workspace_dir: Path | None = None,
        dpr: float = 1.0,
        omit_background: bool = False,
        inspect_fn: Callable[[Any], Any] | None = None,
        blocked_urls_out: list[str] | None = None,
    ) -> Path:
        """Render a fixed-viewport static HTML template to PNG via offline ``https://ctl.local/``.

        Supports fractional device scale factors (e.g., ``dpr=1.5`` for 1920x1080 or ``dpr=3.0``
        for 3840x2160 over a 1280x720 viewport). Aborts every external network request while
        cleanly serving bundled fonts, ``/tokens.json``, ``/tokens.css``, and validated mounts.
        """
        vp_w = int(width_px)
        vp_h = int(height_px)
        scale = float(dpr)
        if vp_w <= 0 or vp_h <= 0:
            raise ValueError(f"Viewport dimensions must be positive; got {vp_w}x{vp_h}.")
        if not math.isfinite(scale) or scale < 1.0:
            raise ValueError(f"dpr must be >= 1.0; got {scale}.")

        _, resolved_tokens = _resolve_theme_and_tokens(
            theme=theme,
            tokens=tokens if tokens is not None else tokens_dict,
            workspace_dir=workspace_dir,
        )
        out_path = Path(out_png)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_png = out_path.with_name(
            f"{out_path.stem}.tmp.{os.getpid()}.{threading.get_ident()}.png"
        )

        browser = self._ensure_browser()
        context = browser.new_context(
            viewport={"width": vp_w, "height": vp_h},
            device_scale_factor=scale,
        )
        page = context.new_page()
        page.add_init_script(
            _build_seam_b_init_script(
                mode="static",
                tokens=resolved_tokens,
                data=data or {},
                anchors={},
            )
        )
        self._install_ctl_virtual_route(
            page,
            html=html,
            tokens_dict=resolved_tokens,
            fonts_dir=fonts_dir,
            vendor_dir=vendor_dir,
            icons_dir=icons_dir,
            backgrounds_dir=backgrounds_dir,
            scene_dir=scene_dir,
            workspace_dir=workspace_dir,
            extra_roots=extra_roots,
            allow_file_urls=True,
            blocked_urls=blocked_urls_out,
        )
        try:
            page.goto(f"{CTL_VIRTUAL_ORIGIN}/index.html", wait_until="load", timeout=120_000)
            page.evaluate("() => document.fonts.ready")
            page.evaluate(
                """async () => {
                    const imgs = Array.from(document.images || []);
                    await Promise.all(
                        imgs.map((img) => {
                            if (img.complete) {
                                return typeof img.decode === 'function'
                                    ? img.decode().catch(() => {})
                                    : Promise.resolve();
                            }
                            return new Promise((resolve) => {
                                img.addEventListener('load', resolve, { once: true });
                                img.addEventListener('error', resolve, { once: true });
                            });
                        })
                    );
                    if (window.__ctlReady) {
                        await Promise.resolve(window.__ctlReady);
                    }
                }"""
            )
            if inspect_fn is not None:
                inspect_fn(page)
            page.screenshot(
                path=str(tmp_png),
                type="png",
                full_page=False,
                omit_background=omit_background,
                animations="disabled",
            )
            os.replace(tmp_png, out_path)
        except BaseException:
            tmp_png.unlink(missing_ok=True)
            raise
        finally:
            page.close()
            context.close()

        return out_path

    def render_motion(
        self,
        html: str,
        *,
        width_px: int,
        height_px: int,
        fps: int,
        duration_s: float,
        keyframe_t_s: float,
        out_mp4: Path,
        out_keyframe_png: Path | None,
        expected_anchors: list[str],
        tokens: Mapping[str, Any] | None = None,
        tokens_dict: Mapping[str, Any] | None = None,
        theme: Any | None = None,
        data: Mapping[str, Any] | None = None,
        anchors: Mapping[str, Any] | None = None,
        mode: str = "render",
        scene_dir: Path | None = None,
        workspace_dir: Path | None = None,
        fonts_dir: Path | None = None,
        vendor_dir: Path | None = None,
        icons_dir: Path | None = None,
        backgrounds_dir: Path | None = None,
        collect_sidecars: bool = False,
        gate_c_fn: Callable[[Any], Any] | None = None,
        ffmpeg_crf: int = 18,
        ffmpeg_preset: str = "medium",
        ffmpeg_gop: int = 60,
        level: str | None = None,
        gop: int | None = None,
        timescale: int | None = None,
        frame_start: int = 0,
        frame_end: int | None = None,
    ) -> dict[str, Any]:
        """Render a deterministic ``html_motion`` or ``WebScene`` clip via ``https://ctl.local/``."""
        t_start = time.monotonic()
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise AssetRenderError(
                "`ffmpeg` binary not found on PATH (required for html_motion/WebScene rendering)."
            )

        width_even = max(2, int(width_px) - (int(width_px) % 2))
        height_even = max(2, int(height_px) - (int(height_px) % 2))
        fps_int = int(fps)
        total_frames = max(1, round(float(duration_s) * fps_int))
        f_start = max(0, int(frame_start))
        f_end = total_frames if frame_end is None else min(total_frames, int(frame_end))
        slice_frames = max(1, f_end - f_start)
        clamped_keyframe_t = max(0.0, min(float(duration_s), float(keyframe_t_s)))
        effective_level = str(level) if level is not None else "4.1"
        effective_gop = int(gop) if gop is not None else int(ffmpeg_gop)
        effective_timescale = int(timescale) if timescale is not None else 30000

        _, resolved_tokens = _resolve_theme_and_tokens(
            theme=theme,
            tokens=tokens if tokens is not None else tokens_dict,
            workspace_dir=workspace_dir,
        )
        resolved_anchors = _resolve_web_scene_anchors(
            anchors,
            duration_s=duration_s,
            fps=fps_int,
            spec=data,
            workspace_dir=workspace_dir,
            scene_dir=scene_dir,
        )

        browser = self._ensure_browser()
        context = browser.new_context(
            viewport={"width": width_even, "height": height_even},
            device_scale_factor=1,
        )
        page = context.new_page()
        page_errors: list[str] = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        page.add_init_script(
            _build_seam_b_init_script(
                mode=mode,
                tokens=resolved_tokens,
                data=data or {},
                anchors=resolved_anchors,
            )
        )
        self._install_ctl_virtual_route(
            page,
            html=html,
            tokens_dict=resolved_tokens,
            fonts_dir=fonts_dir,
            vendor_dir=vendor_dir,
            icons_dir=icons_dir,
            backgrounds_dir=backgrounds_dir,
            scene_dir=scene_dir,
            workspace_dir=workspace_dir,
        )

        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        if out_keyframe_png is not None:
            out_keyframe_png.parent.mkdir(parents=True, exist_ok=True)
        tmp_mp4 = out_mp4.with_name(f"{out_mp4.stem}.tmp.{os.getpid()}.mp4")
        tmp_png = (
            out_keyframe_png.with_name(f"{out_keyframe_png.stem}.tmp.{os.getpid()}.png")
            if out_keyframe_png is not None
            else None
        )
        cdp: Any = None
        metrics: dict[str, Any] = {"anchors": {}, "zeroSize": []}
        sfx_events: dict[str, Any] | None = None
        beat_offsets: dict[str, Any] | None = None
        gate_c_report: Any = None

        try:
            page.goto(f"{CTL_VIRTUAL_ORIGIN}/index.html", wait_until="load", timeout=120_000)
            page.evaluate("() => document.fonts.ready")
            page.evaluate(
                "async () => { if (window.__ctlReady) { await Promise.resolve(window.__ctlReady); } }"
            )

            has_clock = page.evaluate("() => typeof window.__ctlSetTime === 'function'")
            if not has_clock:
                err_suffix = f" (page errors: {'; '.join(page_errors)})" if page_errors else ""
                raise AssetRenderError(
                    f"html_motion/WebScene template must define window.__ctlSetTime(tSeconds).{err_suffix}"
                )

            cdp = context.new_cdp_session(page)
            ffmpeg_cmd = _build_ffmpeg_mjpeg_pipe_cmd(
                ffmpeg_bin=ffmpeg_bin,
                fps=fps_int,
                frame_count=slice_frames,
                out_mp4=tmp_mp4,
                crf=ffmpeg_crf,
                preset=ffmpeg_preset,
                gop=effective_gop,
                level=effective_level,
                timescale=effective_timescale,
            )
            proc = subprocess.Popen(
                ffmpeg_cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            assert proc.stdin is not None
            try:
                for idx in range(f_start, f_end):
                    t_s = idx / float(fps_int)
                    page.evaluate(
                        "async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }",
                        t_s,
                    )
                    shot = cdp.send(
                        "Page.captureScreenshot",
                        {"format": "jpeg", "quality": 95},
                    )
                    proc.stdin.write(base64.b64decode(shot["data"]))
                proc.stdin.close()
                stderr_bytes = proc.stderr.read() if proc.stderr is not None else b""
                ret = proc.wait()
            except BaseException:
                with contextlib.suppress(OSError):
                    proc.stdin.close()
                with contextlib.suppress(OSError):
                    proc.kill()
                proc.wait()
                tmp_mp4.unlink(missing_ok=True)
                raise

            if ret != 0:
                tmp_mp4.unlink(missing_ok=True)
                err_text = stderr_bytes.decode("utf-8", errors="replace").strip()
                raise AssetRenderError(
                    f"FFmpeg html_motion/WebScene encoding failed (exit {ret}): {err_text}"
                )

            os.replace(tmp_mp4, out_mp4)

            if collect_sidecars:
                sfx_events = page.evaluate(
                    "() => typeof window.__ctlCollectSfx === 'function' ? window.__ctlCollectSfx() : null"
                )
                beat_offsets = page.evaluate(
                    "() => typeof window.__ctlBeatOffsets === 'function' ? window.__ctlBeatOffsets() : null"
                )

            # Seek to keyframe timestamp, extract [data-anchor] boxes, and capture optional RGBA PNG
            if out_keyframe_png is not None or expected_anchors:
                page.evaluate(
                    "async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }",
                    clamped_keyframe_t,
                )
                metrics = page.evaluate(
                    """() => {
                        const root = document.querySelector('#motion-root, #scene-root');
                        if (!root) { return { error: 'Missing #motion-root or #scene-root element' }; }
                        const rb = root.getBoundingClientRect();
                        if (rb.width <= 0 || rb.height <= 0) {
                            return { error: 'Motion/WebScene root element has zero dimensions' };
                        }
                        const anchors = {};
                        const zeroSize = [];
                        for (const el of root.querySelectorAll('[data-anchor]')) {
                            const key = el.getAttribute('data-anchor');
                            const r = el.getBoundingClientRect();
                            if (r.width <= 0 || r.height <= 0) {
                                zeroSize.push(key);
                                continue;
                            }
                            anchors[key] = {
                                x: (r.left - rb.left) / rb.width,
                                y: (r.top - rb.top) / rb.height,
                                w: r.width / rb.width,
                                h: r.height / rb.height,
                            };
                        }
                        return {
                            rootSelector: '#' + root.id,
                            rootWidth: rb.width,
                            rootHeight: rb.height,
                            zeroSize: zeroSize,
                            anchors: anchors,
                        };
                    }"""
                )
                if metrics.get("error"):
                    raise AssetRenderError(str(metrics["error"]))
                if metrics["zeroSize"]:
                    raise CardOverflowError(
                        f"html_motion/WebScene contains zero-size [data-anchor] elements: "
                        f"{metrics['zeroSize']}"
                    )

                if out_keyframe_png is not None and tmp_png is not None:
                    root_sel = str(metrics.get("rootSelector") or "#motion-root")
                    try:
                        page.locator(root_sel).screenshot(
                            path=str(tmp_png),
                            type="png",
                            animations="disabled",
                        )
                        # Guarantee crisp RGBA PNG for downstream Manim/PIL draft inspection
                        with Image.open(tmp_png) as raw_im:
                            if raw_im.mode != "RGBA":
                                raw_im.convert("RGBA").save(tmp_png, format="PNG")
                        os.replace(tmp_png, out_keyframe_png)
                    except BaseException:
                        tmp_png.unlink(missing_ok=True)
                        raise

            if gate_c_fn is not None:
                gate_c_report = gate_c_fn(page)
        finally:
            if cdp is not None:
                with contextlib.suppress(Exception):
                    cdp.detach()
            page.close()
            context.close()

        phys_w, phys_h = width_even, height_even
        if out_keyframe_png is not None and out_keyframe_png.is_file():
            with Image.open(out_keyframe_png) as im:
                phys_w, phys_h = im.size

        norm_anchors: dict[str, dict[str, float]] = {}
        for key, raw_box in (metrics.get("anchors") or {}).items():
            x = _clamp01(raw_box["x"])
            y = _clamp01(raw_box["y"])
            w = _clamp01(min(raw_box["w"], 1.0 - x))
            h = _clamp01(min(raw_box["h"], 1.0 - y))
            if w > 0.0 and h > 0.0:
                norm_anchors[key] = {
                    "x": round(x, 6),
                    "y": round(y, 6),
                    "w": round(w, 6),
                    "h": round(h, 6),
                }

        actual_duration_s = round(slice_frames / float(fps_int), 6)
        result: dict[str, Any] = {
            "canvas_px": {
                "width": width_even,
                "height": height_even,
                "dpr": 1,
                "physical_width": phys_w,
                "physical_height": phys_h,
            },
            "anchors": norm_anchors,
            "routes": {},
            "duration_s": actual_duration_s,
            "frame_count": slice_frames,
            "wall_s": round(time.monotonic() - t_start, 3),
            "qa_checks": {
                "overflow_x_px": 0,
                "overflow_y_px": 0,
            },
        }
        if collect_sidecars:
            result["sfx_events"] = sfx_events
            result["beat_offsets"] = beat_offsets
        if gate_c_fn is not None:
            result["gate_c_report"] = gate_c_report
        return result

    def render_web_scene(
        self,
        html: str,
        *,
        out_mp4: Path,
        duration_s: float,
        width_px: int = 1920,
        height_px: int = 1080,
        fps: int = 30,
        tokens: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
        anchors: Mapping[str, Any] | Path | None = None,
        mode: str = "render",
        scene_dir: Path | None = None,
        workspace_dir: Path | None = None,
        fonts_dir: Path | None = None,
        vendor_dir: Path | None = None,
        icons_dir: Path | None = None,
        backgrounds_dir: Path | None = None,
        gate_c_fn: Callable[[Any], Any] | None = None,
        out_keyframe_png: Path | None = None,
        keyframe_t_s: float | None = None,
        ffmpeg_crf: int = 14,
        ffmpeg_preset: str = "ultrafast",
        ffmpeg_gop: int = 30,
    ) -> dict[str, Any]:
        """Render a full ``WebScene`` in a single Playwright process (up to 600s ceiling)."""
        dur = float(duration_s)
        if dur < MOTION_MIN_DURATION_S or dur > WEB_SCENE_MAX_DURATION_S:
            raise AssetRenderError(
                f"WebScene duration_s={dur} outside allowed range "
                f"[{MOTION_MIN_DURATION_S}, {WEB_SCENE_MAX_DURATION_S}]."
            )
        kf_t = float(keyframe_t_s) if keyframe_t_s is not None else dur * 0.5
        res = self.render_motion(
            html,
            width_px=width_px,
            height_px=height_px,
            fps=fps,
            duration_s=dur,
            keyframe_t_s=kf_t,
            out_mp4=out_mp4,
            out_keyframe_png=out_keyframe_png,
            expected_anchors=[],
            tokens=tokens,
            data=data,
            anchors=_resolve_web_scene_anchors(
                anchors,
                duration_s=dur,
                fps=fps,
                spec=data,
                workspace_dir=workspace_dir,
                scene_dir=scene_dir,
            ),
            mode=mode,
            scene_dir=scene_dir,
            workspace_dir=workspace_dir,
            fonts_dir=fonts_dir,
            vendor_dir=vendor_dir,
            icons_dir=icons_dir,
            backgrounds_dir=backgrounds_dir,
            collect_sidecars=True,
            gate_c_fn=gate_c_fn,
            ffmpeg_crf=ffmpeg_crf,
            ffmpeg_preset=ffmpeg_preset,
            ffmpeg_gop=ffmpeg_gop,
        )
        return {
            "raw_mp4_path": str(out_mp4),
            "sfx_events": res.get("sfx_events"),
            "beat_offsets": res.get("beat_offsets"),
            "gate_c_report": res.get("gate_c_report"),
            "anchors": res.get("anchors") or {},
            "frame_count": res["frame_count"],
            "duration_s": res["duration_s"],
            "fps": int(fps),
            "wall_s": res["wall_s"],
            "width_px": res["canvas_px"]["width"],
            "height_px": res["canvas_px"]["height"],
            "canvas_px": res["canvas_px"],
        }

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object,
    ) -> None:
        self.close()

    def close(self) -> None:
        if self._browser is not None:
            self._browser.close()
            self._browser = None
        if self._pw is not None:
            self._pw.stop()
            self._pw = None


def _render_web_shard_worker(task: dict[str, Any]) -> dict[str, Any]:
    """Top-level picklable worker rendering a contiguous ``[f_start, f_end)`` WebScene shard.

    Safe across both Linux ``fork``/``spawn`` and macOS ``spawn`` ``ProcessPoolExecutor`` modes.
    """
    renderer = PlaywrightCardRenderer()
    try:
        res = renderer.render_motion(
            str(task["html"]),
            width_px=int(task["width_px"]),
            height_px=int(task["height_px"]),
            fps=int(task["fps"]),
            duration_s=float(task["duration_s"]),
            keyframe_t_s=0.0,
            out_mp4=Path(str(task["out_shard_mp4"])),
            out_keyframe_png=None,
            expected_anchors=[],
            tokens=task.get("tokens"),
            data=task.get("data"),
            anchors=task.get("anchors"),
            mode=str(task.get("mode", "render")),
            scene_dir=Path(task["scene_dir"]) if task.get("scene_dir") else None,
            workspace_dir=Path(task["workspace_dir"]) if task.get("workspace_dir") else None,
            fonts_dir=Path(task["fonts_dir"]) if task.get("fonts_dir") else None,
            vendor_dir=Path(task["vendor_dir"]) if task.get("vendor_dir") else None,
            icons_dir=Path(task["icons_dir"]) if task.get("icons_dir") else None,
            backgrounds_dir=Path(task["backgrounds_dir"]) if task.get("backgrounds_dir") else None,
            collect_sidecars=True,
            gate_c_fn=None,
            ffmpeg_crf=int(task.get("ffmpeg_crf", 14)),
            ffmpeg_preset=str(task.get("ffmpeg_preset", "ultrafast")),
            ffmpeg_gop=int(task.get("ffmpeg_gop", 30)),
            frame_start=int(task["f_start"]),
            frame_end=int(task["f_end"]),
        )
        return {
            "shard_index": int(task["shard_index"]),
            "shard_mp4": str(task["out_shard_mp4"]),
            "f_start": int(task["f_start"]),
            "f_end": int(task["f_end"]),
            "frame_count": int(res["frame_count"]),
            "wall_s": float(res["wall_s"]),
            "sfx_events": res.get("sfx_events"),
            "beat_offsets": res.get("beat_offsets"),
        }
    finally:
        renderer.close()


def _partition_frame_ranges(total_frames: int, workers: int) -> list[tuple[int, int]]:
    n_workers = max(1, min(int(workers), int(total_frames)))
    base = total_frames // n_workers
    rem = total_frames % n_workers
    ranges: list[tuple[int, int]] = []
    cursor = 0
    for idx in range(n_workers):
        span = base + (1 if idx < rem else 0)
        ranges.append((cursor, cursor + span))
        cursor += span
    return ranges


def _inspect_web_scene_sidecars_and_gate_c(
    html: str,
    *,
    width_px: int,
    height_px: int,
    fps: int,
    duration_s: float,
    tokens: Mapping[str, Any],
    data: Mapping[str, Any],
    anchors: Mapping[str, Any],
    mode: str = "render",
    scene_dir: Path | None = None,
    workspace_dir: Path | None = None,
    fonts_dir: Path | None = None,
    vendor_dir: Path | None = None,
    icons_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    gate_c_fn: Callable[[Any], Any] | None = None,
    out_keyframe_png: Path | None = None,
    keyframe_t_s: float | None = None,
    renderer: PlaywrightCardRenderer | None = None,
) -> dict[str, Any]:
    """Open a lightweight Playwright page to collect sidecars, keyframe PNG, and run DOM Gate C."""
    width_even = max(2, int(width_px) - (int(width_px) % 2))
    height_even = max(2, int(height_px) - (int(height_px) % 2))
    clamped_kf = max(
        0.0,
        min(
            float(duration_s), float(keyframe_t_s if keyframe_t_s is not None else duration_s * 0.5)
        ),
    )
    temp_renderer: PlaywrightCardRenderer | None = None
    active_renderer = renderer
    if active_renderer is None:
        temp_renderer = PlaywrightCardRenderer()
        active_renderer = temp_renderer

    try:
        browser = active_renderer._ensure_browser()
        context = browser.new_context(
            viewport={"width": width_even, "height": height_even},
            device_scale_factor=1,
        )
        page = context.new_page()
        page.add_init_script(
            _build_seam_b_init_script(mode=mode, tokens=tokens, data=data, anchors=anchors)
        )
        PlaywrightCardRenderer._install_ctl_virtual_route(
            page,
            html=html,
            tokens_dict=tokens,
            fonts_dir=fonts_dir,
            vendor_dir=vendor_dir,
            icons_dir=icons_dir,
            backgrounds_dir=backgrounds_dir,
            scene_dir=scene_dir,
            workspace_dir=workspace_dir,
        )
        try:
            page.goto(f"{CTL_VIRTUAL_ORIGIN}/index.html", wait_until="load", timeout=120_000)
            page.evaluate("() => document.fonts.ready")
            page.evaluate(
                "async () => { if (window.__ctlReady) { await Promise.resolve(window.__ctlReady); } }"
            )
            page.evaluate(
                "async (t) => { await Promise.resolve(window.__ctlSetTime(t)); }",
                clamped_kf,
            )
            sfx_events = page.evaluate(
                "() => typeof window.__ctlCollectSfx === 'function' ? window.__ctlCollectSfx() : null"
            )
            beat_offsets = page.evaluate(
                "() => typeof window.__ctlBeatOffsets === 'function' ? window.__ctlBeatOffsets() : null"
            )

            norm_anchors: dict[str, dict[str, float]] = {}
            metrics = page.evaluate(
                """() => {
                    const root = document.querySelector('#motion-root, #scene-root');
                    if (!root) { return { rootSelector: '#scene-root', anchors: {} }; }
                    const rb = root.getBoundingClientRect();
                    const anchors = {};
                    for (const el of root.querySelectorAll('[data-anchor]')) {
                        const key = el.getAttribute('data-anchor');
                        const r = el.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0 && rb.width > 0 && rb.height > 0) {
                            anchors[key] = {
                                x: (r.left - rb.left) / rb.width,
                                y: (r.top - rb.top) / rb.height,
                                w: r.width / rb.width,
                                h: r.height / rb.height,
                            };
                        }
                    }
                    return { rootSelector: '#' + root.id, anchors: anchors };
                }"""
            )
            for key, raw_box in (metrics.get("anchors") or {}).items():
                x = _clamp01(raw_box["x"])
                y = _clamp01(raw_box["y"])
                w = _clamp01(min(raw_box["w"], 1.0 - x))
                h = _clamp01(min(raw_box["h"], 1.0 - y))
                if w > 0.0 and h > 0.0:
                    norm_anchors[key] = {
                        "x": round(x, 6),
                        "y": round(y, 6),
                        "w": round(w, 6),
                        "h": round(h, 6),
                    }

            if out_keyframe_png is not None:
                out_keyframe_png.parent.mkdir(parents=True, exist_ok=True)
                tmp_png = out_keyframe_png.with_name(
                    f"{out_keyframe_png.stem}.tmp.{os.getpid()}.png"
                )
                try:
                    page.locator(str(metrics.get("rootSelector") or "#scene-root")).screenshot(
                        path=str(tmp_png),
                        type="png",
                        animations="disabled",
                    )
                    with Image.open(tmp_png) as raw_im:
                        if raw_im.mode != "RGBA":
                            raw_im.convert("RGBA").save(tmp_png, format="PNG")
                    os.replace(tmp_png, out_keyframe_png)
                except BaseException:
                    tmp_png.unlink(missing_ok=True)
                    raise

            gate_c_report = gate_c_fn(page) if gate_c_fn is not None else None
            return {
                "sfx_events": sfx_events,
                "beat_offsets": beat_offsets,
                "gate_c_report": gate_c_report,
                "anchors": norm_anchors,
            }
        finally:
            page.close()
            context.close()
    finally:
        if temp_renderer is not None:
            temp_renderer.close()


def render_web_scene_sharded(
    html: str,
    *,
    out_mp4: Path,
    duration_s: float,
    width_px: int = 1920,
    height_px: int = 1080,
    fps: int = 30,
    tokens: Mapping[str, Any] | None = None,
    data: Mapping[str, Any] | None = None,
    anchors: Mapping[str, Any] | Path | None = None,
    mode: str = "render",
    scene_dir: Path | None = None,
    workspace_dir: Path | None = None,
    template_name: str | None = None,
    spec: Mapping[str, Any] | None = None,
    uses_webgl: bool | None = None,
    max_workers: int = DEFAULT_WEB_SCENE_WORKERS,
    gate_c_fn: Callable[[Any], Any] | None = None,
    out_keyframe_png: Path | None = None,
    keyframe_t_s: float | None = None,
    renderer: PlaywrightCardRenderer | None = None,
    fonts_dir: Path | None = None,
    vendor_dir: Path | None = None,
    icons_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    ffmpeg_crf: int = 14,
    ffmpeg_preset: str = "ultrafast",
    ffmpeg_gop: int = 30,
) -> dict[str, Any]:
    """Render a ``WebScene`` using smart 2D multi-worker sharding or single-worker WebGL2 guard."""
    t0 = time.monotonic()
    dur = float(duration_s)
    if dur < MOTION_MIN_DURATION_S or dur > WEB_SCENE_MAX_DURATION_S:
        raise AssetRenderError(
            f"WebScene duration_s={dur} outside allowed range "
            f"[{MOTION_MIN_DURATION_S}, {WEB_SCENE_MAX_DURATION_S}]."
        )
    fps_int = int(fps)
    if fps_int < 1 or fps_int > 120:
        raise AssetRenderError(f"WebScene fps={fps_int} outside allowed range [1, 120].")

    width_even = max(2, int(width_px) - (int(width_px) % 2))
    height_even = max(2, int(height_px) - (int(height_px) % 2))
    total_frames = max(1, round(dur * fps_int))

    effective_uses_webgl = (
        bool(uses_webgl)
        if uses_webgl is not None
        else detect_html_uses_webgl(html, template_name=template_name, spec=spec)
    )
    workers = choose_web_scene_worker_count(
        duration_s=dur,
        fps=fps_int,
        uses_webgl=effective_uses_webgl,
        max_workers=max_workers,
    )

    _, resolved_tokens = _resolve_theme_and_tokens(
        tokens=tokens,
        workspace_dir=workspace_dir,
    )
    resolved_data = (
        dict(data)
        if data is not None
        else resolve_web_scene_data(spec, workspace_dir=workspace_dir, scene_dir=scene_dir)
    )
    resolved_anchors = _resolve_web_scene_anchors(
        anchors,
        duration_s=dur,
        fps=fps_int,
        spec=resolved_data,
        workspace_dir=workspace_dir,
        scene_dir=scene_dir,
    )

    if workers <= 1:
        temp_renderer: PlaywrightCardRenderer | None = None
        active_renderer = renderer
        if active_renderer is None:
            temp_renderer = PlaywrightCardRenderer()
            active_renderer = temp_renderer
        try:
            res = active_renderer.render_web_scene(
                html,
                out_mp4=out_mp4,
                duration_s=dur,
                width_px=width_even,
                height_px=height_even,
                fps=fps_int,
                tokens=resolved_tokens,
                data=resolved_data,
                anchors=resolved_anchors,
                mode=mode,
                scene_dir=scene_dir,
                workspace_dir=workspace_dir,
                fonts_dir=fonts_dir,
                vendor_dir=vendor_dir,
                icons_dir=icons_dir,
                backgrounds_dir=backgrounds_dir,
                gate_c_fn=gate_c_fn,
                out_keyframe_png=out_keyframe_png,
                keyframe_t_s=keyframe_t_s,
                ffmpeg_crf=ffmpeg_crf,
                ffmpeg_preset=ffmpeg_preset,
                ffmpeg_gop=ffmpeg_gop,
            )
        finally:
            if temp_renderer is not None:
                temp_renderer.close()
        res["uses_webgl"] = effective_uses_webgl
        res["workers_used"] = 1
        res["wall_s"] = round(time.monotonic() - t0, 3)
        return res

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise AssetRenderError(
            "`ffmpeg` binary not found on PATH (required for WebScene sharding)."
        )

    ranges = _partition_frame_ranges(total_frames, workers)
    with tempfile.TemporaryDirectory(prefix="ctl_web_shards_") as shard_tmp:
        shard_dir = Path(shard_tmp)
        tasks: list[dict[str, Any]] = []
        for idx, (f_start, f_end) in enumerate(ranges):
            tasks.append(
                {
                    "shard_index": idx,
                    "html": html,
                    "width_px": width_even,
                    "height_px": height_even,
                    "fps": fps_int,
                    "duration_s": dur,
                    "f_start": f_start,
                    "f_end": f_end,
                    "out_shard_mp4": str(shard_dir / f"shard_{idx:02d}.mp4"),
                    "tokens": resolved_tokens,
                    "data": resolved_data,
                    "anchors": resolved_anchors,
                    "mode": mode,
                    "scene_dir": str(scene_dir.resolve()) if scene_dir is not None else None,
                    "workspace_dir": (
                        str(workspace_dir.resolve()) if workspace_dir is not None else None
                    ),
                    "fonts_dir": str((fonts_dir or resolve_fonts_dir()).resolve()),
                    "vendor_dir": str((vendor_dir or resolve_vendor_dir()).resolve()),
                    "icons_dir": str((icons_dir or resolve_icons_dir()).resolve()),
                    "backgrounds_dir": str(
                        (backgrounds_dir or resolve_backgrounds_dir()).resolve()
                    ),
                    "ffmpeg_crf": int(ffmpeg_crf),
                    "ffmpeg_preset": str(ffmpeg_preset),
                    "ffmpeg_gop": int(ffmpeg_gop),
                }
            )

        shard_results: list[dict[str, Any]] = []
        mp_ctx = multiprocessing.get_context("spawn")
        with concurrent.futures.ProcessPoolExecutor(
            max_workers=len(tasks), mp_context=mp_ctx
        ) as pool:
            futures = [pool.submit(_render_web_shard_worker, t) for t in tasks]
            for fut in concurrent.futures.as_completed(futures):
                shard_results.append(fut.result())

        shard_results.sort(key=lambda item: int(item["shard_index"]))
        ordered_shards = [Path(item["shard_mp4"]) for item in shard_results]
        _concat_mp4_shards_lossless(ordered_shards, out_mp4, ffmpeg_bin=ffmpeg_bin)

    scene_id_hint = (
        str(resolved_anchors.get("scene_id")) if resolved_anchors.get("scene_id") else None
    )
    shard_sfx_list = [item.get("sfx_events") for item in shard_results]
    beat_offsets = next(
        (item.get("beat_offsets") for item in shard_results if item.get("beat_offsets")),
        None,
    )

    gate_c_report: Any = None
    norm_anchors: dict[str, dict[str, float]] = {}
    if gate_c_fn is not None or out_keyframe_png is not None or beat_offsets is None:
        inspected = _inspect_web_scene_sidecars_and_gate_c(
            html,
            width_px=width_even,
            height_px=height_even,
            fps=fps_int,
            duration_s=dur,
            tokens=resolved_tokens,
            data=resolved_data,
            anchors=resolved_anchors,
            mode=mode,
            scene_dir=scene_dir,
            workspace_dir=workspace_dir,
            fonts_dir=fonts_dir,
            vendor_dir=vendor_dir,
            icons_dir=icons_dir,
            backgrounds_dir=backgrounds_dir,
            gate_c_fn=gate_c_fn,
            out_keyframe_png=out_keyframe_png,
            keyframe_t_s=keyframe_t_s,
            renderer=renderer,
        )
        gate_c_report = inspected.get("gate_c_report")
        norm_anchors = inspected.get("anchors") or {}
        if inspected.get("sfx_events"):
            shard_sfx_list.append(inspected["sfx_events"])
        if beat_offsets is None:
            beat_offsets = inspected.get("beat_offsets")

    merged_sfx = _merge_sfx_manifests(shard_sfx_list, fps=fps_int, scene_id=scene_id_hint)
    return {
        "raw_mp4_path": str(out_mp4),
        "sfx_events": merged_sfx,
        "beat_offsets": beat_offsets,
        "gate_c_report": gate_c_report,
        "uses_webgl": effective_uses_webgl,
        "workers_used": len(ranges),
        "wall_s": round(time.monotonic() - t0, 3),
        "fps": fps_int,
        "frame_count": total_frames,
        "duration_s": round(total_frames / float(fps_int), 6),
        "width_px": width_even,
        "height_px": height_even,
        "anchors": norm_anchors,
        "canvas_px": {
            "width": width_even,
            "height": height_even,
            "dpr": 1,
            "physical_width": width_even,
            "physical_height": height_even,
        },
    }


def render_web_scene_to_raw_mp4(
    html_or_path: str | Path,
    *,
    out_mp4: Path,
    duration_s: float,
    width_px: int = 1920,
    height_px: int = 1080,
    fps: int = 30,
    tokens: Mapping[str, Any] | None = None,
    data: Mapping[str, Any] | None = None,
    anchors: Mapping[str, Any] | Path | None = None,
    mode: str = "render",
    scene_dir: Path | None = None,
    workspace_dir: Path | None = None,
    template_name: str | None = None,
    spec: Mapping[str, Any] | None = None,
    uses_webgl: bool | None = None,
    max_workers: int = DEFAULT_WEB_SCENE_WORKERS,
    gate_c_fn: Callable[[Any], Any] | None = None,
    out_keyframe_png: Path | None = None,
    keyframe_t_s: float | None = None,
    renderer: PlaywrightCardRenderer | None = None,
    fonts_dir: Path | None = None,
    vendor_dir: Path | None = None,
    icons_dir: Path | None = None,
    backgrounds_dir: Path | None = None,
    ffmpeg_crf: int = 14,
    ffmpeg_preset: str = "ultrafast",
    ffmpeg_gop: int = 30,
) -> dict[str, Any]:
    """Public Wave 3-A entrypoint rendering a ``WebScene`` HTML file or string into raw MP4.

    Accepts either an HTML string or a ``Path`` to ``scene.html`` / ``.web_build/index.html``.
    Returns ``raw_mp4_path``, ``sfx_events``, ``beat_offsets``, ``gate_c_report``,
    ``uses_webgl``, ``workers_used``, ``wall_s``, ``fps``, ``frame_count``, and ``duration_s``.
    """
    if isinstance(html_or_path, Path):
        if not html_or_path.is_file():
            raise FileNotFoundError(f"WebScene HTML file not found: {html_or_path}")
        html_str = html_or_path.read_text(encoding="utf-8")
        resolved_scene_dir = scene_dir if scene_dir is not None else html_or_path.parent
    else:
        html_str = str(html_or_path)
        resolved_scene_dir = scene_dir

    return render_web_scene_sharded(
        html_str,
        out_mp4=Path(out_mp4),
        duration_s=duration_s,
        width_px=width_px,
        height_px=height_px,
        fps=fps,
        tokens=tokens,
        data=data,
        anchors=anchors,
        mode=mode,
        scene_dir=resolved_scene_dir,
        workspace_dir=workspace_dir,
        template_name=template_name,
        spec=spec,
        uses_webgl=uses_webgl,
        max_workers=max_workers,
        gate_c_fn=gate_c_fn,
        out_keyframe_png=out_keyframe_png,
        keyframe_t_s=keyframe_t_s,
        renderer=renderer,
        fonts_dir=fonts_dir,
        vendor_dir=vendor_dir,
        icons_dir=icons_dir,
        backgrounds_dir=backgrounds_dir,
        ffmpeg_crf=ffmpeg_crf,
        ffmpeg_preset=ffmpeg_preset,
        ffmpeg_gop=ffmpeg_gop,
    )


class TakumiCardRenderer:
    """Optional ``takumi-cli`` card backend seam (requires external ``takumi`` binary)."""

    def __init__(self) -> None:
        self._bin = shutil.which("takumi") or shutil.which("takumi-cli")
        if not self._bin:
            raise AssetRenderError(
                "Requested --card-engine takumi, but `takumi`/`takumi-cli` is not installed on PATH."
            )

    def render_card(
        self,
        html: str,
        *,
        width_px: int,
        dpr: int,
        out_png: Path,
        expected_anchors: list[str],
    ) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="ctl_takumi_") as tmpdir:
            html_path = Path(tmpdir) / "card.html"
            html_path.write_text(html, encoding="utf-8")
            subprocess.run(
                [
                    self._bin,
                    "image",
                    str(html_path),
                    "--width",
                    str(width_px),
                    "--dpr",
                    str(dpr),
                    "-o",
                    str(out_png),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            paint = subprocess.run(
                [self._bin, "paint", str(html_path), "--format", "json"],
                check=True,
                capture_output=True,
                text=True,
            )
            data = json.loads(paint.stdout)
        with Image.open(out_png) as im:
            phys_w, phys_h = im.size
        return {
            "canvas_px": {
                "width": round(phys_w / dpr),
                "height": round(phys_h / dpr),
                "dpr": dpr,
                "physical_width": phys_w,
                "physical_height": phys_h,
            },
            "anchors": data.get("anchors", {}),
            "routes": {},
            "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
        }

    def close(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Producer 1: HTML/CSS Template Pre-Processors (Jinja2 + Pygments + difflib)
# ---------------------------------------------------------------------------


def _apply_highlight_spans(text: str, spans: list[dict[str, Any]]) -> str:
    """Safely highlight substrings inside trace text with ``<mark data-anchor=...>``."""
    if not spans:
        return html_lib.escape(text)
    intervals: list[tuple[int, int, str, str]] = []
    for sp in spans:
        sub = str(sp.get("substring", ""))
        if not sub:
            continue
        start = text.find(sub)
        if start == -1:
            continue
        end = start + len(sub)
        intervals.append((start, end, str(sp.get("anchor_id", "")), str(sp.get("tone", "yellow"))))
    intervals.sort(key=lambda item: item[0])

    parts: list[str] = []
    cursor = 0
    for start, end, anchor_id, tone in intervals:
        if start < cursor:
            continue
        parts.append(html_lib.escape(text[cursor:start]))
        safe_tone = re.sub(r"[^a-z0-9_-]", "", tone.lower()) or "yellow"
        anchor_attr = (
            f' data-anchor="{html_lib.escape(anchor_id, quote=True)}"' if anchor_id else ""
        )
        parts.append(
            f'<mark class="hl hl-{safe_tone}"{anchor_attr}>{html_lib.escape(text[start:end])}</mark>'
        )
        cursor = end
    parts.append(html_lib.escape(text[cursor:]))
    return "".join(parts)


def _compute_word_diff_html(before: str, after: str) -> tuple[str, str, str]:
    """Build escaped ``(before_html, after_html, unified_html)`` via ``difflib.SequenceMatcher``."""
    tok_re = re.compile(r"\S+|\s+")
    a_toks = tok_re.findall(before)
    b_toks = tok_re.findall(after)
    sm = difflib.SequenceMatcher(None, a_toks, b_toks)
    b_parts: list[str] = []
    a_parts: list[str] = []
    u_parts: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        a_seg = html_lib.escape("".join(a_toks[i1:i2]))
        b_seg = html_lib.escape("".join(b_toks[j1:j2]))
        if tag == "equal":
            b_parts.append(a_seg)
            a_parts.append(b_seg)
            u_parts.append(a_seg)
        elif tag == "delete":
            b_parts.append(f'<del class="diff-del">{a_seg}</del>')
            u_parts.append(f'<del class="diff-del">{a_seg}</del>')
        elif tag == "insert":
            a_parts.append(f'<ins class="diff-ins">{b_seg}</ins>')
            u_parts.append(f'<ins class="diff-ins">{b_seg}</ins>')
        elif tag == "replace":
            b_parts.append(f'<del class="diff-del">{a_seg}</del>')
            a_parts.append(f'<ins class="diff-ins">{b_seg}</ins>')
            u_parts.append(
                f'<del class="diff-del">{a_seg}</del><ins class="diff-ins">{b_seg}</ins>'
            )
    return "".join(b_parts), "".join(a_parts), "".join(u_parts)


def _highlight_code_lines(code: str, language: str) -> list[str]:
    """Syntax-highlight code with Pygments returning per-line HTML fragments."""
    try:
        lexer = get_lexer_by_name(language or "python", stripnl=False)
    except ClassNotFound:
        lexer = TextLexer()
    formatter = HtmlFormatter(noclasses=False, linespans="line", wrapcode=False)
    rendered = highlight(code, lexer, formatter)
    # Extract inner HTML of each <span id="line-N">...</span> emitted by Pygments
    raw_lines = code.splitlines() or [""]
    matches = re.findall(r'<span id="line-\d+">(.*?)</span>(?:\r?\n|</pre>)', rendered, re.DOTALL)
    if len(matches) == len(raw_lines):
        return [m if m else "&nbsp;" for m in matches]
    # Fallback line-by-line highlight
    per_line_fmt = HtmlFormatter(noclasses=False, nowrap=True)
    return [highlight(ln, lexer, per_line_fmt).rstrip("\r\n") or "&nbsp;" for ln in raw_lines]


def _prepare_html_spec(template_name: str, spec: dict[str, Any]) -> dict[str, Any]:
    data = dict(spec)
    if template_name == "trace_review_card":
        rendered_turns = []
        for turn in data.get("turns", []):
            t = dict(turn)
            t["rendered_html"] = _apply_highlight_spans(
                str(t.get("text", "")),
                list(t.get("highlight_spans", []) or []),
            )
            rendered_turns.append(t)
        data["rendered_turns"] = rendered_turns

    elif template_name == "rubric_diff_card":
        rendered_hunks = []
        for hunk in data.get("hunks", []):
            h = dict(hunk)
            before_txt = str(h.get("before", ""))
            after_txt = str(h.get("after", ""))
            if h.get("auto_word_diff", True):
                bh, ah, uh = _compute_word_diff_html(before_txt, after_txt)
            else:
                bh = html_lib.escape(before_txt)
                ah = html_lib.escape(after_txt)
                uh = f'<del class="diff-del">{bh}</del> <ins class="diff-ins">{ah}</ins>'
            h["before_html"] = bh
            h["after_html"] = ah
            h["unified_html"] = uh
            rendered_hunks.append(h)
        data["rendered_hunks"] = rendered_hunks

    elif template_name == "code_card":
        code = str(data.get("code", ""))
        line_start = int(data.get("line_start", 1))
        highlighted = _highlight_code_lines(code, str(data.get("language", "python")))
        diff_lines = data.get("diff_lines") or {}
        added = set(diff_lines.get("added") or [])
        removed = set(diff_lines.get("removed") or [])

        line_items: list[dict[str, Any]] = []
        for offset, html_frag in enumerate(highlighted):
            lineno = line_start + offset
            diff_cls = (
                "diff-added" if lineno in added else "diff-removed" if lineno in removed else ""
            )
            line_items.append({"number": lineno, "html": html_frag, "diff_class": diff_cls})

        groups = sorted(
            data.get("groups") or [],
            key=lambda g: int(g.get("start_line", line_start)),
        )
        blocks: list[dict[str, Any]] = []
        idx = 0
        total = len(line_items)
        for grp in groups:
            g_start = int(grp["start_line"])
            g_end = int(grp["end_line"])
            pre: list[dict[str, Any]] = []
            while idx < total and line_items[idx]["number"] < g_start:
                pre.append(line_items[idx])
                idx += 1
            if pre:
                blocks.append({"group_anchor": None, "group_label": None, "lines": pre})
            in_grp: list[dict[str, Any]] = []
            while idx < total and line_items[idx]["number"] <= g_end:
                in_grp.append(line_items[idx])
                idx += 1
            if in_grp:
                blocks.append(
                    {
                        "group_anchor": grp.get("anchor_id"),
                        "group_label": grp.get("label"),
                        "lines": in_grp,
                    }
                )
        if idx < total:
            blocks.append({"group_anchor": None, "group_label": None, "lines": line_items[idx:]})
        data["rendered_blocks"] = blocks

    return data


def _render_html_card_asset(
    *,
    template_name: str,
    spec: dict[str, Any],
    width_px: int,
    dpr: int,
    out_png: Path,
    expected_anchors: list[str],
    renderer: CardRenderer,
    templates_dir: Path,
    fonts_dir: Path,
    workspace_dir: Path | None = None,
    theme: Any | None = None,
) -> dict[str, Any]:
    resolved_theme, resolved_tokens = _resolve_theme_and_tokens(
        theme=theme,
        workspace_dir=workspace_dir,
    )
    tokens_css = ctl_tokens.render_css_variables(resolved_tokens)
    env = Environment(
        loader=FileSystemLoader(str(templates_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.globals["icon"] = render_lucide_svg_icon
    tpl_filename = template_name if template_name.endswith(".html") else f"{template_name}.html"
    template = env.get_template(tpl_filename)
    font_uris = {p.name: p.resolve().as_uri() for p in sorted(fonts_dir.glob("*.ttf"))}
    prepared = _prepare_html_spec(template_name.removesuffix(".html"), spec)
    rendered_html = template.render(
        spec=prepared,
        width_px=width_px,
        font_uris=font_uris,
        theme=resolved_theme,
        tokens=resolved_tokens,
        tokens_css=tokens_css,
    )
    if isinstance(renderer, PlaywrightCardRenderer):
        return renderer.render_card(
            rendered_html,
            width_px=width_px,
            dpr=dpr,
            out_png=out_png,
            expected_anchors=expected_anchors,
            tokens_dict=resolved_tokens,
            fonts_dir=fonts_dir,
            workspace_dir=workspace_dir,
        )
    return renderer.render_card(
        rendered_html,
        width_px=width_px,
        dpr=dpr,
        out_png=out_png,
        expected_anchors=expected_anchors,
    )


# ---------------------------------------------------------------------------
# Producer 4: Playwright `html_motion` & `WebScene` Deterministic Compiler ($0 API)
# ---------------------------------------------------------------------------

MOTION_MIN_DURATION_S = 0.5
MOTION_MAX_DURATION_S = 45.0


def _resolve_motion_template_path(
    template_name: str,
    templates_dir: Path,
    *,
    workspace_dir: Path | None = None,
) -> Path | None:
    """Resolve an ``html_motion`` / ``WebScene`` template path (workspace -> web_scenes/ -> motion/ -> root)."""
    tpl_filename = template_name if template_name.endswith(".html") else f"{template_name}.html"
    candidates: list[Path] = []
    if workspace_dir is not None:
        candidates.append(workspace_dir / "templates" / "web_scenes" / tpl_filename)
        candidates.append(workspace_dir / "templates" / "motion" / tpl_filename)
        candidates.append(workspace_dir / "templates" / tpl_filename)
    candidates.append(templates_dir / "web_scenes" / tpl_filename)
    candidates.append(templates_dir / "motion" / tpl_filename)
    candidates.append(templates_dir / tpl_filename)
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _template_uses_v5_web_runtime(tpl_path: Path | None, templates_dir: Path) -> bool:
    """Return True iff ``tpl_path`` lives in ``web_scenes/`` or references ``ctl.local/vendor/``."""
    if tpl_path is None or not tpl_path.is_file():
        return False
    web_scenes_dir = (templates_dir / "web_scenes").resolve()
    resolved_tpl = tpl_path.resolve()
    if resolved_tpl.is_relative_to(web_scenes_dir) or resolved_tpl.parent.name == "web_scenes":
        return True
    with contextlib.suppress(OSError):
        text = resolved_tpl.read_text(encoding="utf-8")
        if "ctl.local/vendor/" in text:
            return True
    return False


def _prepare_motion_spec(template_name: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Pre-process ``html_motion`` & ``WebScene`` template data (Pygments code / difflib diffs)."""
    data = dict(spec)
    if template_name == "animated_code_diff":
        mode = str(data.get("mode", "rubric")).strip().lower()
        language = str(data.get("language", "python"))
        raw_hunks = data.get("hunks")
        if raw_hunks:
            rendered_hunks: list[dict[str, Any]] = []
            for hunk in raw_hunks:
                h = dict(hunk)
                before_txt = str(h.get("before", ""))
                after_txt = str(h.get("after", ""))
                if mode == "code":
                    h_lang = str(h.get("language", language))
                    h["before_html"] = "<br>".join(_highlight_code_lines(before_txt, h_lang))
                    h["after_html"] = "<br>".join(_highlight_code_lines(after_txt, h_lang))
                elif h.get("auto_word_diff", True):
                    bh, ah, _ = _compute_word_diff_html(before_txt, after_txt)
                    h["before_html"] = bh
                    h["after_html"] = ah
                else:
                    h["before_html"] = html_lib.escape(before_txt)
                    h["after_html"] = html_lib.escape(after_txt)
                rendered_hunks.append(h)
            data["rendered_hunks"] = rendered_hunks
        else:
            before_txt = str(data.get("before_text", ""))
            after_txt = str(data.get("after_text", ""))
            if mode == "code":
                data["rendered_before_lines"] = (
                    _highlight_code_lines(before_txt, language) if before_txt else []
                )
                data["rendered_after_lines"] = (
                    _highlight_code_lines(after_txt, language) if after_txt else []
                )
            else:
                b_raw = before_txt.splitlines()
                a_raw = after_txt.splitlines()
                if data.get("auto_word_diff", True) and b_raw and a_raw:
                    if len(b_raw) == len(a_raw):
                        b_htmls: list[str] = []
                        a_htmls: list[str] = []
                        for bl, al in zip(b_raw, a_raw, strict=True):
                            bh, ah, _ = _compute_word_diff_html(bl, al)
                            b_htmls.append(bh)
                            a_htmls.append(ah)
                        data["rendered_before_lines"] = b_htmls
                        data["rendered_after_lines"] = a_htmls
                    else:
                        bh, ah, _ = _compute_word_diff_html(before_txt, after_txt)
                        data["rendered_before_lines"] = [bh]
                        data["rendered_after_lines"] = [ah]
                else:
                    data["rendered_before_lines"] = [html_lib.escape(ln) for ln in b_raw]
                    data["rendered_after_lines"] = [html_lib.escape(ln) for ln in a_raw]
    elif template_name == "terminal_notebook_replay":
        language = str(data.get("language", "python"))
        raw_diff_lines = data.get("diff_lines")
        if isinstance(raw_diff_lines, list) and raw_diff_lines:
            rendered_diff: list[dict[str, Any]] = []
            for entry in raw_diff_lines:
                if isinstance(entry, Mapping):
                    txt = str(entry.get("text", ""))
                    kind = str(entry.get("kind", "context")).lower()
                    lineno = entry.get("line")
                else:
                    txt = str(entry)
                    kind = "context"
                    lineno = None
                hl = _highlight_code_lines(txt, language)[0] if txt else "&nbsp;"
                rendered_diff.append({"kind": kind, "line": lineno, "html": hl, "text": txt})
            data["rendered_diff_lines"] = rendered_diff
        else:
            before_txt = str(data.get("code_before", data.get("before_text", "")))
            after_txt = str(data.get("code_after", data.get("after_text", "")))
            if before_txt or after_txt:
                b_lines = before_txt.splitlines()
                a_lines = after_txt.splitlines()
                b_hl = _highlight_code_lines(before_txt, language) if b_lines else []
                a_hl = _highlight_code_lines(after_txt, language) if a_lines else []
                sm = difflib.SequenceMatcher(None, b_lines, a_lines)
                rendered_diff = []
                line_num = int(data.get("line_start", 1))
                for tag, i1, i2, j1, j2 in sm.get_opcodes():
                    if tag == "equal":
                        for k in range(i1, i2):
                            rendered_diff.append(
                                {
                                    "kind": "context",
                                    "line": line_num,
                                    "html": b_hl[k],
                                    "text": b_lines[k],
                                }
                            )
                            line_num += 1
                    elif tag in ("delete", "replace"):
                        for k in range(i1, i2):
                            rendered_diff.append(
                                {
                                    "kind": "removed",
                                    "line": line_num,
                                    "html": b_hl[k],
                                    "text": b_lines[k],
                                }
                            )
                        if tag == "replace":
                            for k in range(j1, j2):
                                rendered_diff.append(
                                    {
                                        "kind": "added",
                                        "line": line_num,
                                        "html": a_hl[k],
                                        "text": a_lines[k],
                                    }
                                )
                                line_num += 1
                    elif tag == "insert":
                        for k in range(j1, j2):
                            rendered_diff.append(
                                {
                                    "kind": "added",
                                    "line": line_num,
                                    "html": a_hl[k],
                                    "text": a_lines[k],
                                }
                            )
                            line_num += 1
                data["rendered_diff_lines"] = rendered_diff
    return data


def compile_web_scene_template(
    template_name: str,
    spec: Mapping[str, Any] | None = None,
    *,
    width_px: int = 1920,
    height_px: int = 1080,
    templates_dir: Path | None = None,
    fonts_dir: Path | None = None,
    workspace_dir: Path | None = None,
    theme: Any | None = None,
    tokens: Mapping[str, Any] | None = None,
) -> str:
    """Compile a Tier-A ``templates/web_scenes/*.html`` (or ``motion/*.html``) Jinja2 archetype."""
    t_dir = templates_dir or resolve_templates_dir()
    f_dir = fonts_dir or resolve_fonts_dir()
    clean_name = template_name.removesuffix(".html")
    tpl_path = _resolve_motion_template_path(template_name, t_dir, workspace_dir=workspace_dir)
    if tpl_path is None:
        raise AssetRenderError(
            f"WebScene / html_motion template {template_name!r} not found under "
            f"{t_dir / 'web_scenes'} or {t_dir / 'motion'}."
        )

    resolved_theme, resolved_tokens = _resolve_theme_and_tokens(
        theme=theme,
        tokens=tokens,
        workspace_dir=workspace_dir,
    )
    tokens_css = ctl_tokens.render_css_variables(resolved_tokens)

    search_dirs: list[str] = [str(tpl_path.parent)]
    for extra_dir in (t_dir / "web_scenes", t_dir / "motion", t_dir):
        s_dir = str(extra_dir)
        if extra_dir.is_dir() and s_dir not in search_dirs:
            search_dirs.append(s_dir)

    env = Environment(
        loader=FileSystemLoader(search_dirs),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.globals["icon"] = render_lucide_svg_icon
    template = env.get_template(tpl_path.name)
    font_uris = {
        p.name: f"{CTL_VIRTUAL_ORIGIN}/fonts/{p.name}" for p in sorted(f_dir.glob("*.ttf"))
    }
    prepared = _prepare_motion_spec(clean_name, dict(spec or {}))
    return template.render(
        spec=prepared,
        width_px=int(width_px),
        height_px=int(height_px),
        font_uris=font_uris,
        theme=resolved_theme,
        tokens=resolved_tokens,
        tokens_css=tokens_css,
    )


def _render_html_motion_asset(
    *,
    template_name: str,
    spec: dict[str, Any],
    asset_width_px: int | None,
    out_mp4: Path,
    out_keyframe_png: Path,
    expected_anchors: list[str],
    renderer: Any,
    templates_dir: Path,
    fonts_dir: Path,
    workspace_dir: Path | None = None,
    scene_dir: Path | None = None,
    data_ref: str | None = None,
    allow_unbounded_duration: bool = False,
    max_workers: int = DEFAULT_WEB_SCENE_WORKERS,
    theme: Any | None = None,
) -> dict[str, Any]:
    _validate_spec_depth_parallax(spec)

    resolved_theme, resolved_tokens = _resolve_theme_and_tokens(
        theme=theme,
        workspace_dir=workspace_dir,
    )

    clean_name = template_name.removesuffix(".html")
    default_duration = 4.0 if clean_name == "animated_code_diff" else 1.8
    duration_s = float(spec.get("duration_s", default_duration))
    max_allowed_dur = (
        WEB_SCENE_MAX_DURATION_S if allow_unbounded_duration else MOTION_MAX_DURATION_S
    )
    if duration_s < MOTION_MIN_DURATION_S or duration_s > max_allowed_dur:
        raise AssetRenderError(
            f"html_motion duration_s={duration_s} outside allowed range "
            f"[{MOTION_MIN_DURATION_S}, {max_allowed_dur}]."
        )

    fps = int(spec.get("fps", 30))
    if fps < 1 or fps > 120:
        raise AssetRenderError(f"html_motion fps={fps} outside allowed range [1, 120].")

    default_w = 1200 if clean_name == "animated_code_diff" else 1920
    default_h = 720 if clean_name == "animated_code_diff" else 1080
    if "width_px" in spec and spec["width_px"] is not None:
        width_px = int(spec["width_px"])
    elif asset_width_px is not None:
        width_px = int(asset_width_px)
    else:
        width_px = default_w
    height_px = int(spec.get("height_px", default_h))
    # Force even dimensions for yuv420p H.264 compatibility
    width_px = max(2, width_px - (width_px % 2))
    height_px = max(2, height_px - (height_px % 2))

    default_keyframe_ratio = 0.80 if clean_name == "animated_code_diff" else 0.55
    raw_kf = spec.get("keyframe_t_s", spec.get("keyframe_time_s"))
    keyframe_t_s = float(raw_kf) if raw_kf is not None else duration_s * default_keyframe_ratio

    rendered_html = compile_web_scene_template(
        template_name,
        spec,
        width_px=width_px,
        height_px=height_px,
        templates_dir=templates_dir,
        fonts_dir=fonts_dir,
        workspace_dir=workspace_dir,
        theme=resolved_theme,
        tokens=resolved_tokens,
    )

    if not hasattr(renderer, "render_motion"):
        raise AssetRenderError(
            f"Configured card_renderer ({type(renderer).__name__}) does not support html_motion; "
            "use PlaywrightCardRenderer."
        )

    if isinstance(renderer, PlaywrightCardRenderer):
        resolved_data = resolve_web_scene_data(
            spec,
            workspace_dir=workspace_dir,
            scene_dir=scene_dir,
            data_ref=data_ref,
        )
        resolved_anchors = _resolve_web_scene_anchors(
            None,
            duration_s=duration_s,
            fps=fps,
            spec=resolved_data,
            workspace_dir=workspace_dir,
            scene_dir=scene_dir,
        )
        uses_webgl = detect_html_uses_webgl(rendered_html, template_name=clean_name, spec=spec)
        workers = choose_web_scene_worker_count(
            duration_s=duration_s,
            fps=fps,
            uses_webgl=uses_webgl,
            max_workers=max_workers,
        )
        if workers > 1:
            sharded = render_web_scene_sharded(
                rendered_html,
                out_mp4=out_mp4,
                duration_s=duration_s,
                width_px=width_px,
                height_px=height_px,
                fps=fps,
                tokens=resolved_tokens,
                data=resolved_data,
                anchors=resolved_anchors,
                scene_dir=scene_dir,
                workspace_dir=workspace_dir,
                template_name=clean_name,
                spec=spec,
                uses_webgl=uses_webgl,
                max_workers=max_workers,
                out_keyframe_png=out_keyframe_png,
                keyframe_t_s=keyframe_t_s,
                renderer=renderer,
                fonts_dir=fonts_dir,
                ffmpeg_crf=18,
                ffmpeg_preset="medium",
                ffmpeg_gop=60,
            )
            return {
                "canvas_px": sharded["canvas_px"],
                "anchors": sharded.get("anchors") or {},
                "routes": {},
                "duration_s": sharded["duration_s"],
                "frame_count": sharded["frame_count"],
                "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
            }

        return renderer.render_motion(
            rendered_html,
            width_px=width_px,
            height_px=height_px,
            fps=fps,
            duration_s=duration_s,
            keyframe_t_s=keyframe_t_s,
            out_mp4=out_mp4,
            out_keyframe_png=out_keyframe_png,
            expected_anchors=expected_anchors,
            tokens=resolved_tokens,
            data=resolved_data,
            anchors=resolved_anchors,
            scene_dir=scene_dir,
            workspace_dir=workspace_dir,
            fonts_dir=fonts_dir,
        )

    return renderer.render_motion(
        rendered_html,
        width_px=width_px,
        height_px=height_px,
        fps=fps,
        duration_s=duration_s,
        keyframe_t_s=keyframe_t_s,
        out_mp4=out_mp4,
        out_keyframe_png=out_keyframe_png,
        expected_anchors=expected_anchors,
    )


# ---------------------------------------------------------------------------
# Producer 1c: Pure-NumPy 3D Surface-Normal Relighting (`normal_relight`, $0)
# ---------------------------------------------------------------------------


def _resolve_asset_file_ref(
    raw_ref: Any,
    *,
    assets_dir: Path | None = None,
    scene_dir: Path | None = None,
    workspace_dir: Path | None = None,
    book_dir: Path | None = None,
) -> Path | None:
    """Resolve a frame/plate asset ID or relative/absolute path across scene & book dirs."""
    if not raw_ref:
        return None
    p = Path(str(raw_ref))
    if p.is_file():
        return p

    bases: list[Path] = []
    if assets_dir is not None:
        bases.append(Path(assets_dir))
    if scene_dir is not None:
        sd = Path(scene_dir)
        bases.append(sd / "assets")
        bases.append(sd)
    if workspace_dir is not None:
        bases.append(Path(workspace_dir))
    if book_dir is not None:
        bases.append(Path(book_dir))

    for base in bases:
        cand = base / p
        if cand.is_file():
            return cand
        if p.suffix == "":
            cand_png = base / f"{p.as_posix()}.png"
            if cand_png.is_file():
                return cand_png
    return None


def _resolve_normal_relight_inputs(
    spec: Mapping[str, Any],
    *,
    assets_dir: Path | None = None,
    scene_dir: Path | None = None,
    workspace_dir: Path | None = None,
    book_dir: Path | None = None,
) -> tuple[Path | None, Path | None]:
    """Resolve ``(base_plate_path, normal_map_path)`` for a ``normal_relight`` spec."""
    base_ref = (
        spec.get("base_plate_path")
        or spec.get("base_plate_asset")
        or spec.get("base_asset")
        or spec.get("plate_path")
    )
    norm_ref = (
        spec.get("normal_map_path")
        or spec.get("normals_path")
        or spec.get("normal_map_asset")
        or spec.get("normals_asset")
    )
    base_path = _resolve_asset_file_ref(
        base_ref,
        assets_dir=assets_dir,
        scene_dir=scene_dir,
        workspace_dir=workspace_dir,
        book_dir=book_dir,
    )
    norm_path = _resolve_asset_file_ref(
        norm_ref,
        assets_dir=assets_dir,
        scene_dir=scene_dir,
        workspace_dir=workspace_dir,
        book_dir=book_dir,
    )

    # Auto-discover sibling `<stem>_normals.png` or `layers["normals"]` from base anchors.json
    if norm_path is None and base_path is not None:
        sib = base_path.with_name(f"{base_path.stem}_normals.png")
        if sib.is_file():
            norm_path = sib
        else:
            anc_json = base_path.with_suffix(".anchors.json")
            if anc_json.is_file():
                with contextlib.suppress(OSError, json.JSONDecodeError, ValueError, TypeError):
                    anc = json.loads(anc_json.read_text(encoding="utf-8"))
                    layers = anc.get("layers") if isinstance(anc, Mapping) else None
                    if isinstance(layers, Mapping) and layers.get("normals"):
                        norm_path = _resolve_asset_file_ref(
                            layers["normals"],
                            assets_dir=assets_dir,
                            scene_dir=scene_dir,
                            workspace_dir=workspace_dir,
                            book_dir=book_dir,
                        )
    return base_path, norm_path


def _parse_relight_keyframes(
    raw_keyframes: Sequence[Mapping[str, Any]] | None,
    *,
    duration_s: float,
    default_ambient: float,
    default_diffuse: float,
    default_specular: float,
    anchors_map: Mapping[str, float] | None = None,
    theme: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    import genmedia_assets

    resolved_theme = _coerce_theme_dict(theme)
    sub_engines = resolved_theme["sub_engines"]
    min_amb = float(sub_engines["relight_ambient_floor"])
    default_light_hex = str(sub_engines["relight_light_hex"])
    eff_amb = max(min_amb, float(default_ambient))
    source_kfs: list[Mapping[str, Any]]
    if raw_keyframes and len(raw_keyframes) > 0:
        source_kfs = list(raw_keyframes)
    else:
        source_kfs = [
            {
                "at_ratio": 0.0,
                "light_dir": (-0.65, 0.40, 0.72),
                "color": default_light_hex,
                "ambient": eff_amb,
            },
            {
                "at_ratio": 0.5,
                "light_dir": (0.05, 0.62, 0.82),
                "color": str(sub_engines.get("threejs_key_light_hex", default_light_hex)),
                "ambient": eff_amb,
            },
            {
                "at_ratio": 1.0,
                "light_dir": (0.68, 0.35, 0.68),
                "color": default_light_hex,
                "ambient": eff_amb,
            },
        ]

    parsed: list[dict[str, Any]] = []
    n_kfs = len(source_kfs)
    for idx, kf in enumerate(source_kfs):
        default_at = (idx / float(max(1, n_kfs - 1))) * duration_s if n_kfs > 1 else 0.0
        at_s = default_at
        if kf.get("at_s") is not None:
            at_s = float(kf["at_s"])
        elif kf.get("cue_id") and anchors_map and str(kf["cue_id"]) in anchors_map:
            at_s = float(anchors_map[str(kf["cue_id"])])
        elif kf.get("at_ratio") is not None:
            at_s = _clamp01(float(kf["at_ratio"])) * duration_s

        dir_seq = kf.get("light_dir") or kf.get("pos")
        if isinstance(dir_seq, (list, tuple)) and len(dir_seq) >= 3:
            lx, ly, lz = float(dir_seq[0]), float(dir_seq[1]), float(dir_seq[2])
        else:
            lx = float(kf.get("lx", 0.35))
            ly = float(kf.get("ly", 0.45))
            lz = float(kf.get("lz", 0.82))

        raw_col = (
            kf.get("color_rgb")
            or kf.get("light_color")
            or kf.get("color")
            or kf.get("tint_hex")
            or default_light_hex
        )
        rgb01 = genmedia_assets._parse_rgb_color(raw_col)
        intensity = max(0.0, float(kf.get("intensity", 1.0)))
        kf_amb = max(min_amb, float(kf.get("ambient", eff_amb)))
        kf_diff = max(0.0, float(kf.get("diffuse_strength", default_diffuse)) * intensity)
        kf_spec = max(0.0, float(kf.get("specular_strength", default_specular)) * intensity)
        parsed.append(
            {
                "at_s": max(0.0, min(duration_s, at_s)),
                "dir": (lx, ly, lz),
                "rgb": (float(rgb01[0]), float(rgb01[1]), float(rgb01[2])),
                "ambient": kf_amb,
                "diffuse_strength": kf_diff,
                "specular_strength": kf_spec,
            }
        )
    parsed.sort(key=lambda item: item["at_s"])
    return parsed


def _sample_relight_keyframe(keyframes: list[dict[str, Any]], t_s: float) -> dict[str, Any]:
    if len(keyframes) == 1 or t_s <= keyframes[0]["at_s"]:
        return keyframes[0]
    if t_s >= keyframes[-1]["at_s"]:
        return keyframes[-1]
    for i in range(len(keyframes) - 1):
        a = keyframes[i]
        b = keyframes[i + 1]
        if a["at_s"] <= t_s <= b["at_s"]:
            span = max(1e-6, b["at_s"] - a["at_s"])
            u = _clamp01((t_s - a["at_s"]) / span)
            ease = 3.0 * u * u - 2.0 * u * u * u
            return {
                "dir": tuple(a["dir"][j] + (b["dir"][j] - a["dir"][j]) * ease for j in range(3)),
                "rgb": tuple(a["rgb"][j] + (b["rgb"][j] - a["rgb"][j]) * ease for j in range(3)),
                "ambient": a["ambient"] + (b["ambient"] - a["ambient"]) * ease,
                "diffuse_strength": a["diffuse_strength"]
                + (b["diffuse_strength"] - a["diffuse_strength"]) * ease,
                "specular_strength": a["specular_strength"]
                + (b["specular_strength"] - a["specular_strength"]) * ease,
            }
    return keyframes[-1]


def render_normal_relight_clip(
    base_plate_path: str | Path,
    normal_map_path: str | Path,
    out_mp4: str | Path,
    *,
    duration_s: float = 4.0,
    fps: int = 30,
    width_px: int | None = None,
    height_px: int | None = None,
    light_keyframes: Sequence[Mapping[str, Any]] | None = None,
    ambient: float | None = None,
    diffuse_strength: float | None = None,
    specular_strength: float | None = None,
    shininess: float | None = None,
    peak_luma_cap: float | None = None,
    depth_parallax_px: float | None = None,
    out_keyframe_png: str | Path | None = None,
    keyframe_t_s: float | None = None,
    anchors_map: Mapping[str, float] | None = None,
    expected_anchors: Sequence[str] = (),
    theme: Any | None = None,
    workspace_dir: Path | None = None,
) -> dict[str, Any]:
    """Deterministically render a ``$0`` 30fps H.264/bt709 MP4 via 3D normal-map relighting.

    Enforces ``abs(depth_parallax_px) <= 6`` via ``genmedia_assets.validate_depth_parallax_px()``,
    validates camera-space normals via ``genmedia_assets.decode_normal_map()``, and shades every
    frame via ``genmedia_assets.render_normal_relight_frame()`` using the active V6 theme's
    matte studio ambient floor (``0.84`` chalkboard / ``0.90`` light paper) and peak luma cap
    (``0.90`` chalkboard / ``0.99`` light paper).
    """
    import genmedia_assets
    import numpy as np

    resolved_theme = _coerce_theme_dict(theme, workspace_dir=workspace_dir)
    is_light = str(resolved_theme["polarity"]) == "light_paper"
    theme_amb_floor = float(resolved_theme["sub_engines"]["relight_ambient_floor"])
    theme_spec_default = float(resolved_theme["sub_engines"]["relight_specular"])
    theme_peak_cap = float(resolved_theme["baker"]["post_peak_luma_cap"])
    theme_diff_default = 0.16 if is_light else 0.24
    theme_shininess_default = 10.0 if is_light else 14.0

    parallax_px = genmedia_assets.validate_depth_parallax_px(depth_parallax_px)

    dur = float(duration_s)
    if dur < 0.1 or dur > WEB_SCENE_MAX_DURATION_S:
        raise AssetRenderError(
            f"normal_relight duration_s={dur} outside allowed range [0.1, {WEB_SCENE_MAX_DURATION_S}]."
        )
    fps_int = int(fps)
    if fps_int < 1 or fps_int > 120:
        raise AssetRenderError(f"normal_relight fps={fps_int} outside allowed range [1, 120].")

    base_p = Path(base_plate_path)
    norm_p = Path(normal_map_path)
    if not base_p.is_file():
        raise FileNotFoundError(f"normal_relight base plate not found: {base_p}")
    if not norm_p.is_file():
        raise FileNotFoundError(f"normal_relight normal map not found: {norm_p}")

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise AssetRenderError("`ffmpeg` binary not found on PATH (required for normal_relight).")

    with Image.open(base_p) as raw_base:
        base_rgb = raw_base.convert("RGB")
        src_w, src_h = base_rgb.size
        if width_px is not None and height_px is not None:
            tw, th = int(width_px), int(height_px)
        elif width_px is not None:
            tw = int(width_px)
            th = max(2, round(src_h * (tw / float(max(1, src_w)))))
        elif height_px is not None:
            th = int(height_px)
            tw = max(2, round(src_w * (th / float(max(1, src_h)))))
        else:
            tw, th = src_w, src_h
        tw = max(2, tw - (tw % 2))
        th = max(2, th - (th % 2))
        if base_rgb.size != (tw, th):
            base_rgb = base_rgb.resize((tw, th), Image.Resampling.LANCZOS)

    with Image.open(norm_p) as raw_norm:
        norm_rgb = raw_norm.convert("RGB")
        if norm_rgb.size != (tw, th):
            norm_rgb = norm_rgb.resize((tw, th), Image.Resampling.BILINEAR)

    # Explicitly decode & validate camera-space normal map shape/finiteness
    decoded_normals = genmedia_assets.decode_normal_map(norm_rgb)
    if decoded_normals.shape != (th, tw, 3):
        raise AssetRenderError(
            f"Decoded normal map shape mismatch: expected {(th, tw, 3)}, got {decoded_normals.shape}"
        )

    eff_peak_cap = (
        min(float(peak_luma_cap), theme_peak_cap) if peak_luma_cap is not None else theme_peak_cap
    )
    eff_ambient = max(float(ambient), theme_amb_floor) if ambient is not None else theme_amb_floor
    eff_diffuse = float(diffuse_strength) if diffuse_strength is not None else theme_diff_default
    eff_specular = float(specular_strength) if specular_strength is not None else theme_spec_default
    eff_shininess = float(shininess) if shininess is not None else theme_shininess_default
    keyframes = _parse_relight_keyframes(
        light_keyframes,
        duration_s=dur,
        default_ambient=eff_ambient,
        default_diffuse=eff_diffuse,
        default_specular=eff_specular,
        anchors_map=anchors_map,
        theme=resolved_theme,
    )

    frame_count = max(1, round(dur * fps_int))
    kf_t = float(keyframe_t_s) if keyframe_t_s is not None else dur * 0.5
    kf_idx = max(0, min(frame_count - 1, round(kf_t * fps_int)))

    out_mp4_p = Path(out_mp4)
    out_mp4_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_mp4_p.with_name(f"{out_mp4_p.stem}.tmp.{os.getpid()}.{threading.get_ident()}.mp4")

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{tw}x{th}",
        "-r",
        str(fps_int),
        "-i",
        "pipe:0",
        "-vf",
        (
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
            "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
        ),
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps_int),
        "-fps_mode",
        "cfr",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-movflags",
        "+faststart",
        "-an",
        str(tmp_mp4),
    ]

    saved_kf_img: Image.Image | None = None
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdin is not None
        for idx in range(frame_count):
            t_cur = idx / float(fps_int)
            sample = _sample_relight_keyframe(keyframes, t_cur)
            frame_im = genmedia_assets.render_normal_relight_frame(
                base_rgb,
                norm_rgb,
                light_dir=sample["dir"],
                light_color=sample["rgb"],
                ambient=sample["ambient"],
                diffuse_strength=sample["diffuse_strength"],
                specular_strength=sample["specular_strength"],
                shininess=eff_shininess,
                peak_luma_cap=eff_peak_cap,
                depth_parallax_px=parallax_px,
            )
            frame_arr = np.asarray(frame_im.convert("RGB"), dtype=np.uint8)
            if abs(parallax_px) > 1e-6:
                shift_x = round(parallax_px * math.sin(2.0 * math.pi * (t_cur / max(dur, 1e-6))))
                if shift_x != 0:
                    padded = np.pad(
                        frame_arr,
                        ((0, 0), (abs(shift_x), abs(shift_x)), (0, 0)),
                        mode="edge",
                    )
                    x0 = abs(shift_x) - shift_x
                    frame_arr = padded[:, x0 : x0 + tw, :]
                    frame_im = Image.fromarray(frame_arr, mode="RGB")

            if idx == kf_idx:
                saved_kf_img = frame_im.convert("RGBA")
            proc.stdin.write(frame_arr.tobytes())

        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise AssetRenderError(f"FFmpeg normal_relight encode failed (rc={rc}): {stderr_out}")
        os.replace(tmp_mp4, out_mp4_p)
    except BaseException:
        tmp_mp4.unlink(missing_ok=True)
        raise

    if out_keyframe_png is not None and saved_kf_img is not None:
        kf_p = Path(out_keyframe_png)
        kf_p.parent.mkdir(parents=True, exist_ok=True)
        tmp_kf = kf_p.with_name(f"{kf_p.stem}.tmp.{os.getpid()}.{threading.get_ident()}.png")
        try:
            saved_kf_img.save(tmp_kf, format="PNG")
            os.replace(tmp_kf, kf_p)
        except BaseException:
            tmp_kf.unlink(missing_ok=True)
            raise

    unit_box = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    anchors_dict: dict[str, dict[str, float]] = {"subject_bounds": dict(unit_box)}
    for anc in expected_anchors:
        anchors_dict.setdefault(str(anc), dict(unit_box))

    return {
        "canvas_px": {
            "width": tw,
            "height": th,
            "dpr": 1,
            "physical_width": tw,
            "physical_height": th,
        },
        "anchors": anchors_dict,
        "routes": {},
        "duration_s": round(frame_count / float(fps_int), 6),
        "frame_count": frame_count,
        "fps": fps_int,
        "ambient_floor": eff_ambient,
        "peak_luma_cap": eff_peak_cap,
        "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
    }


def _render_normal_relight_asset(
    *,
    asset_id: str,
    spec: Mapping[str, Any],
    asset_width_px: int | None,
    out_mp4: Path,
    out_keyframe_png: Path,
    expected_anchors: list[str],
    assets_dir: Path,
    workspace_dir: Path | None = None,
    scene_dir: Path | None = None,
    book_dir: Path | None = None,
    theme: Any | None = None,
) -> dict[str, Any]:
    _validate_spec_depth_parallax(spec)
    base_path, norm_path = _resolve_normal_relight_inputs(
        spec,
        assets_dir=assets_dir,
        scene_dir=scene_dir,
        workspace_dir=workspace_dir,
        book_dir=book_dir,
    )
    if base_path is None:
        raise FileNotFoundError(f"normal_relight asset {asset_id!r} base plate not found in spec.")
    if norm_path is None:
        raise FileNotFoundError(
            f"normal_relight asset {asset_id!r} normal map not found in spec or beside {base_path}."
        )

    anchors_map: dict[str, float] = {}
    if isinstance(spec.get("anchor_map"), Mapping) and spec["anchor_map"]:
        anchors_map, _, _ = resolve_stage3_anchor_map(
            spec, workspace_dir=workspace_dir, scene_dir=scene_dir
        )

    width_px: int | None = None
    if spec.get("width_px") is not None:
        width_px = int(spec["width_px"])
    elif asset_width_px is not None:
        width_px = int(asset_width_px)
    height_px: int | None = int(spec["height_px"]) if spec.get("height_px") is not None else None

    raw_amb = spec.get("ambient", spec.get("ambient_floor"))
    return render_normal_relight_clip(
        base_path,
        norm_path,
        out_mp4,
        duration_s=float(spec.get("duration_s", 4.0)),
        fps=int(spec.get("fps", 30)),
        width_px=width_px,
        height_px=height_px,
        light_keyframes=spec.get("light_keyframes"),
        ambient=float(raw_amb) if raw_amb is not None else None,
        diffuse_strength=(
            float(spec["diffuse_strength"]) if spec.get("diffuse_strength") is not None else None
        ),
        specular_strength=(
            float(spec["specular_strength"]) if spec.get("specular_strength") is not None else None
        ),
        shininess=float(spec["shininess"]) if spec.get("shininess") is not None else None,
        peak_luma_cap=(
            float(spec["peak_luma_cap"]) if spec.get("peak_luma_cap") is not None else None
        ),
        depth_parallax_px=spec.get("depth_parallax_px"),
        out_keyframe_png=out_keyframe_png,
        keyframe_t_s=(
            float(spec["keyframe_t_s"])
            if spec.get("keyframe_t_s") is not None
            else (
                float(spec["keyframe_time_s"]) if spec.get("keyframe_time_s") is not None else None
            )
        ),
        anchors_map=anchors_map or None,
        expected_anchors=expected_anchors,
        theme=theme,
        workspace_dir=workspace_dir,
    )


# ---------------------------------------------------------------------------
# Producer 2: D2 Diagram Compiler (`d2lang v0.12.1`)
# ---------------------------------------------------------------------------

_D2_VIEWBOX_RE = re.compile(r'viewBox="(-?[\d.]+)\s+(-?[\d.]+)\s+([\d.]+)\s+([\d.]+)"')


def _parse_d2_svg_viewbox(svg_text: str) -> tuple[float, float, float, float] | None:
    """Extract the inner D2 diagram ``viewBox="(vx, vy, vw, vh)"``."""
    matches = _D2_VIEWBOX_RE.findall(svg_text)
    if len(matches) >= 2:
        vx, vy, vw, vh = (float(x) for x in matches[1])
        if vw > 0 and vh > 0:
            return vx, vy, vw, vh
    if len(matches) == 1:
        vx, vy, vw, vh = (float(x) for x in matches[0])
        if vw > 0 and vh > 0:
            return vx, vy, vw, vh
    return None


def _find_d2_binary() -> str | None:
    """Locate ``d2`` on PATH or inside the active Python environment's bin/Scripts dir."""
    d2_bin = shutil.which("d2")
    if d2_bin:
        return d2_bin
    d2_name = "d2.exe" if sys.platform == "win32" else "d2"
    for py_dir in (Path(sys.executable).parent, Path(sys.executable).resolve().parent):
        venv_d2 = py_dir / d2_name
        if venv_d2.is_file():
            return str(venv_d2)
    return None


def _mix_hex(base_hex: str, accent_hex: str, weight: float) -> str:
    """Linearly blend two ``#RRGGBB`` hex colors in sRGB (``weight`` in ``[0, 1]``)."""
    w = _clamp01(weight)
    br, bg, bb = ctl_tokens.hex_to_rgb(base_hex)
    ar, ag, ab = ctl_tokens.hex_to_rgb(accent_hex)
    r = round(br * (1.0 - w) + ar * w)
    g = round(bg * (1.0 - w) + ag * w)
    b = round(bb * (1.0 - w) + ab * w)
    return f"#{r:02X}{g:02X}{b:02X}"


def build_d2_preamble(theme: Any | None = None, *, pad: int = 40) -> str:
    """Compile a dynamic D2 v0.12.1 preamble matched to the active V6 3-theme palette."""
    resolved = _coerce_theme_dict(theme)
    tid = str(resolved["theme_id"])
    polarity = str(resolved["polarity"])
    is_dark = polarity == "dark_matte"
    surfaces = resolved["surfaces"]
    accents = resolved["accents"]
    sub = resolved["sub_engines"]

    d2_theme_id = int(sub["d2_theme_id"])
    d2_sketch = bool(sub["d2_sketch"])
    radius = int(sub.get("card_radius_px", 2))
    phase_radius = max(radius, 4) if is_dark else radius

    base_fill = str(surfaces["surface"] if is_dark else surfaces["surface_elevated"])
    text_primary = str(surfaces["text_primary"])
    primary = str(accents["primary"])
    positive = str(accents["positive"])
    tertiary = str(accents["tertiary"])
    warning_ink = str(accents["warning_ink"])
    warning_fill = str(accents["warning_fill"])
    negative = str(accents["negative"])

    tint_w = 0.16 if is_dark else 0.10
    phase_blue_fill = _mix_hex(base_fill, primary, tint_w)
    phase_green_fill = _mix_hex(base_fill, positive, tint_w)
    phase_purple_fill = _mix_hex(base_fill, tertiary, tint_w)
    decision_fill = _mix_hex(base_fill, warning_fill, 0.18 if is_dark else 0.16)

    phase_blue_font = primary if is_dark else text_primary
    phase_green_font = positive if is_dark else text_primary
    phase_purple_font = tertiary if is_dark else text_primary
    decision_font = warning_ink if is_dark else text_primary
    step_stroke = primary if is_dark else text_primary

    sketch_lit = "true" if d2_sketch else "false"
    return (
        f"# Dynamic V6 D2 Preamble for theme: {tid}\n"
        "vars: {\n"
        "  d2-config: {\n"
        "    layout-engine: tala\n"
        f"    theme-id: {d2_theme_id}\n"
        f"    sketch: {sketch_lit}\n"
        f"    pad: {int(pad)}\n"
        "  }\n"
        "}\n\n"
        "classes: {\n"
        "  phase_blue: {\n"
        "    style: {\n"
        f'      fill: "{phase_blue_fill}"\n'
        f'      stroke: "{primary}"\n'
        "      stroke-width: 2\n"
        f"      border-radius: {phase_radius}\n"
        f'      font-color: "{phase_blue_font}"\n'
        "    }\n"
        "  }\n"
        "  phase_green: {\n"
        "    style: {\n"
        f'      fill: "{phase_green_fill}"\n'
        f'      stroke: "{positive}"\n'
        "      stroke-width: 2\n"
        f"      border-radius: {phase_radius}\n"
        f'      font-color: "{phase_green_font}"\n'
        "    }\n"
        "  }\n"
        "  phase_purple: {\n"
        "    style: {\n"
        f'      fill: "{phase_purple_fill}"\n'
        f'      stroke: "{tertiary}"\n'
        "      stroke-width: 2\n"
        f"      border-radius: {phase_radius}\n"
        f'      font-color: "{phase_purple_font}"\n'
        "    }\n"
        "  }\n"
        "  step: {\n"
        "    style: {\n"
        f'      fill: "{base_fill}"\n'
        f'      stroke: "{step_stroke}"\n'
        "      stroke-width: 2\n"
        f"      border-radius: {radius}\n"
        f'      font-color: "{text_primary}"\n'
        "    }\n"
        "  }\n"
        "  decision: {\n"
        "    shape: diamond\n"
        "    style: {\n"
        f'      fill: "{decision_fill}"\n'
        f'      stroke: "{warning_ink}"\n'
        "      stroke-width: 2\n"
        f'      font-color: "{decision_font}"\n'
        "    }\n"
        "  }\n"
        "  loop_back: {\n"
        "    style: {\n"
        f'      stroke: "{negative}"\n'
        "      stroke-width: 2.5\n"
        "      stroke-dash: 4\n"
        f'      font-color: "{negative}"\n'
        "    }\n"
        "  }\n"
        "}\n"
    )


compile_d2_preamble = build_d2_preamble


def _resolve_d2_font_flags(fonts_dir: Path, theme: Mapping[str, Any]) -> list[str]:
    """Select bundled static OFL font flags for D2 matching the active V6 theme typography."""
    typo = theme["typography"]
    body_sans = str(typo.get("body_sans", "Inter"))
    mono_family = str(typo.get("mono_css_family") or typo.get("mono") or "JetBrainsMonoNL")

    if body_sans == "IBM Plex Sans":
        sans_map = {
            "--font-regular": fonts_dir / "IBMPlexSans-Regular.ttf",
            "--font-bold": fonts_dir / "IBMPlexSans-Bold.ttf",
            "--font-semibold": fonts_dir / "IBMPlexSans-SemiBold.ttf",
            "--font-italic": fonts_dir / "Inter-Italic.ttf",
        }
    else:
        sans_map = {
            "--font-regular": fonts_dir / "Inter-Regular.ttf",
            "--font-bold": fonts_dir / "Inter-Bold.ttf",
            "--font-semibold": fonts_dir / "Inter-SemiBold.ttf",
            "--font-italic": fonts_dir / "Inter-Italic.ttf",
        }

    if "ibm" in mono_family.lower():
        mono_path = fonts_dir / "IBMPlexMono-Regular.ttf"
    else:
        mono_path = fonts_dir / "JetBrainsMonoNL-Regular.ttf"

    flags: list[str] = []
    for flag, fpath in sans_map.items():
        if fpath.is_file():
            flags.append(f"{flag}={fpath}")
    if mono_path.is_file():
        flags.append(f"--font-mono={mono_path}")
    return flags


def _render_d2_diagram_asset(
    *,
    spec: dict[str, Any],
    dpr: int,
    out_png: Path,
    templates_dir: Path,
    fonts_dir: Path,
    workspace_dir: Path | None = None,
    theme: Any | None = None,
) -> dict[str, Any]:
    del templates_dir  # Dynamic preamble compiled directly from active V6 theme (F12)
    d2_bin = _find_d2_binary()
    if not d2_bin:
        raise AssetRenderError("`d2` binary not found (install `d2lang>=0.12.1`).")

    d2_source = str(spec.get("d2_source", "")).strip()
    if not d2_source:
        raise AssetRenderError("d2_diagram spec requires non-empty `d2_source`.")

    resolved_theme = _coerce_theme_dict(theme, workspace_dir=workspace_dir)
    sub_engines = resolved_theme["sub_engines"]
    pad = int(spec.get("pad", 40))
    d2_theme_id = int(spec.get("theme", sub_engines["d2_theme_id"]))
    use_sketch = bool(spec.get("sketch", sub_engines["d2_sketch"]))
    layout = str(spec.get("layout", "tala"))

    preamble = ""
    if not spec.get("raw_d2", False):
        preamble = build_d2_preamble(resolved_theme, pad=pad) + "\n"
    full_source = preamble + d2_source + "\n"

    font_flags = _resolve_d2_font_flags(fonts_dir, resolved_theme)
    cmd_base = [
        d2_bin,
        f"--layout={layout}",
        f"--theme={d2_theme_id}",
        f"--pad={pad}",
        *font_flags,
    ]
    if use_sketch:
        cmd_base.append("--sketch")

    with tempfile.TemporaryDirectory(prefix="ctl_d2_") as tmpdir:
        d2_path = Path(tmpdir) / "diagram.d2"
        d2_path.write_text(full_source, encoding="utf-8")
        tmp_png = out_png.with_name(f"{out_png.stem}.tmp.{os.getpid()}.png")

        try:
            r_png = subprocess.run(
                [
                    *cmd_base,
                    "--background=transparent",
                    f"--scale={dpr}",
                    str(d2_path),
                    str(tmp_png),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if r_png.returncode != 0:
                raise AssetRenderError(f"d2 PNG compilation failed:\n{r_png.stderr}")

            r_json = subprocess.run(
                [*cmd_base, "--stdout-format=json", str(d2_path), "-"],
                capture_output=True,
                text=True,
                check=False,
            )
            if r_json.returncode != 0:
                raise AssetRenderError(f"d2 JSON layout export failed:\n{r_json.stderr}")

            r_svg = subprocess.run(
                [*cmd_base, "--background=transparent", "--stdout-format=svg", str(d2_path), "-"],
                capture_output=True,
                text=True,
                check=False,
            )
            os.replace(tmp_png, out_png)
        except BaseException:
            tmp_png.unlink(missing_ok=True)
            raise

    with Image.open(out_png) as im:
        phys_w, phys_h = im.size

    layout_json = json.loads(r_json.stdout)
    shapes = layout_json.get("shapes") or layout_json.get("Shapes") or []
    conns = layout_json.get("connections") or layout_json.get("Connections") or []

    vb = _parse_d2_svg_viewbox(r_svg.stdout) if r_svg.returncode == 0 else None
    if vb is not None:
        origin_x, origin_y, total_w, total_h = vb
    else:
        xs: list[float] = []
        ys: list[float] = []
        for s in shapes:
            pos = s.get("pos") or s.get("Pos") or {}
            sx, sy = float(pos.get("x", pos.get("X", 0))), float(pos.get("y", pos.get("Y", 0)))
            sw, sh = (
                float(s.get("width", s.get("Width", 0))),
                float(s.get("height", s.get("Height", 0))),
            )
            xs.extend([sx, sx + sw])
            ys.extend([sy, sy + sh])
        for c in conns:
            for pt in c.get("route") or c.get("Route") or []:
                xs.append(float(pt.get("x", pt.get("X", 0))))
                ys.append(float(pt.get("y", pt.get("Y", 0))))
        if not xs or not ys:
            raise AssetRenderError("D2 diagram produced zero shapes/routes.")
        origin_x = min(xs) - pad - 1.0
        origin_y = min(ys) - pad - 1.0
        total_w = (max(xs) - min(xs)) + 2.0 * pad + 2.0
        total_h = (max(ys) - min(ys)) + 2.0 * pad + 2.0

    # Aspect-ratio parity verification (fail loud if > 1% drift)
    diag_aspect = total_w / max(total_h, 1e-6)
    png_aspect = phys_w / max(phys_h, 1e-6)
    rel_err = abs(diag_aspect - png_aspect) / max(png_aspect, 1e-6)
    if rel_err > 0.01:
        raise AssetRenderError(
            f"D2 layout/PNG aspect ratio mismatch > 1%: diagram={diag_aspect:.4f} "
            f"({total_w}x{total_h}) vs PNG={png_aspect:.4f} ({phys_w}x{phys_h})."
        )

    anchor_aliases: dict[str, str] = dict(spec.get("anchor_aliases") or {})
    route_aliases: dict[str, str] = dict(spec.get("route_aliases") or {})

    anchors: dict[str, dict[str, float]] = {}
    for s in shapes:
        sid = str(s.get("id", s.get("ID", "")))
        if not sid:
            continue
        pos = s.get("pos") or s.get("Pos") or {}
        sx = float(pos.get("x", pos.get("X", 0.0)))
        sy = float(pos.get("y", pos.get("Y", 0.0)))
        sw = float(s.get("width", s.get("Width", 0.0)))
        sh = float(s.get("height", s.get("Height", 0.0)))
        if sw <= 0 or sh <= 0:
            continue
        box = {
            "x": round(_clamp01((sx - origin_x) / total_w), 6),
            "y": round(_clamp01((sy - origin_y) / total_h), 6),
            "w": round(_clamp01(sw / total_w), 6),
            "h": round(_clamp01(sh / total_h), 6),
        }
        anchors[sid] = box
        if sid in anchor_aliases:
            anchors[anchor_aliases[sid]] = box

    routes: dict[str, list[tuple[float, float]]] = {}
    for c in conns:
        cid = str(c.get("id", c.get("ID", "")))
        src = str(c.get("src", c.get("Src", "")))
        dst = str(c.get("dst", c.get("Dst", "")))
        label = str(c.get("label", c.get("Label", "")))
        raw_pts = c.get("route") or c.get("Route") or []
        if not raw_pts:
            continue
        norm_pts = [
            (
                round(_clamp01((float(pt.get("x", pt.get("X", 0.0))) - origin_x) / total_w), 6),
                round(_clamp01((float(pt.get("y", pt.get("Y", 0.0))) - origin_y) / total_h), 6),
            )
            for pt in raw_pts
        ]
        if cid:
            routes[cid] = norm_pts
        match_keys = [
            cid,
            f"{src} -> {dst}",
            f"{src}->{dst}",
            label,
        ]
        for mk in match_keys:
            if mk and mk in route_aliases:
                routes[route_aliases[mk]] = norm_pts

    return {
        "canvas_px": {
            "width": round(phys_w / dpr),
            "height": round(phys_h / dpr),
            "dpr": dpr,
            "physical_width": phys_w,
            "physical_height": phys_h,
        },
        "anchors": anchors,
        "routes": routes,
        "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
    }


# ---------------------------------------------------------------------------
# Producer 3: Dynamic 3-Theme Matplotlib + Seaborn Compiler (F12)
# ---------------------------------------------------------------------------


def _theme_mpl_cycle_colors(theme: Mapping[str, Any]) -> list[str]:
    accents = theme["accents"]
    return [
        str(accents["primary"]),
        str(accents["negative"]),
        str(accents["positive"]),
        str(accents["warning_ink"]),
        str(accents["secondary"]),
        str(accents["orange"]),
        str(accents["tertiary"]),
    ]


def build_mpl_rcparams(
    theme: Any | None = None,
    *,
    transparent_axes: bool = False,
) -> dict[str, Any]:
    """Build dynamic Matplotlib ``rcParams`` matched to the active V6 3-theme manifest."""
    from cycler import cycler

    resolved = _coerce_theme_dict(theme)
    polarity = str(resolved["polarity"])
    surfaces = resolved["surfaces"]
    typography = resolved["typography"]

    sans_chain: list[str] = []
    for fam in (str(typography.get("body_sans", "Inter")), "Inter", "DejaVu Sans"):
        if fam and fam not in sans_chain:
            sans_chain.append(fam)

    mono_chain: list[str] = []
    for fam in (
        str(typography.get("mono", "JetBrains Mono NL")),
        str(typography.get("mono_css_family", "JetBrainsMonoNL")),
        "DejaVu Sans Mono",
    ):
        if fam and fam not in mono_chain:
            mono_chain.append(fam)

    cycle_colors = _theme_mpl_cycle_colors(resolved)
    return {
        "figure.facecolor": "none",
        "figure.edgecolor": "none",
        "axes.facecolor": "none" if transparent_axes else str(surfaces["surface"]),
        "axes.edgecolor": str(surfaces["border"]),
        "axes.linewidth": 1.0,
        "axes.grid": True,
        "axes.axisbelow": True,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.prop_cycle": cycler("color", cycle_colors),
        "text.color": str(surfaces["text_primary"]),
        "axes.labelcolor": str(surfaces["text_primary"]),
        "axes.titlecolor": str(surfaces["text_primary"]),
        "axes.titlesize": 14,
        "axes.titleweight": "bold",
        "axes.titlepad": 12,
        "axes.labelsize": 12,
        "axes.labelpad": 8,
        "xtick.color": str(surfaces["text_muted"]),
        "ytick.color": str(surfaces["text_muted"]),
        "xtick.labelsize": 10.5,
        "ytick.labelsize": 10.5,
        "xtick.major.pad": 6,
        "ytick.major.pad": 6,
        "grid.color": str(surfaces["border"]),
        "grid.linewidth": 0.75,
        "grid.alpha": 0.45 if polarity == "dark_matte" else 0.40,
        "legend.facecolor": str(surfaces["surface_elevated"]),
        "legend.edgecolor": str(surfaces["border"]),
        "legend.framealpha": 0.94,
        "legend.fontsize": 10,
        "font.family": "sans-serif",
        "font.sans-serif": sans_chain,
        "font.monospace": mono_chain,
        "mathtext.fontset": "cm",
        "savefig.dpi": 300,
        "savefig.transparent": True,
        "savefig.facecolor": "none",
        "savefig.edgecolor": "none",
    }


_ACTIVE_MPL_CMAP_THEME_ID: str | None = None


def _register_theme_colormap(theme: Any | None = None) -> str:
    """Register ``ctl_{theme_id}_seq`` for all V6 themes and active alias ``ctl_theme_seq``."""
    global _ACTIVE_MPL_CMAP_THEME_ID
    import matplotlib
    from matplotlib.colors import LinearSegmentedColormap

    resolved = _coerce_theme_dict(theme)
    active_tid = str(resolved["theme_id"])

    def _make_cmap(name: str, theme_dict: Mapping[str, Any]) -> Any:
        stops = [str(c) for c in theme_dict["sub_engines"]["mpl_colormap_stops"]]
        polarity = str(theme_dict["polarity"])
        bad_hex = (
            str(theme_dict["surfaces"]["surface_code"])
            if polarity == "dark_matte"
            else str(theme_dict["surfaces"]["border_soft"])
        )
        return LinearSegmentedColormap.from_list(name, stops, N=256).with_extremes(bad=bad_hex)

    # Idempotently register all 3 bundled theme sequential colormaps
    for tid in ctl_tokens.VALID_THEME_IDS:
        cmap_name = f"ctl_{tid}_seq"
        if cmap_name not in matplotlib.colormaps:
            t_dict = (
                resolved
                if tid == active_tid
                else ctl_tokens.load_theme_dict(tid, plugin_root=resolve_plugin_root())
            )
            matplotlib.colormaps.register(_make_cmap(cmap_name, t_dict), name=cmap_name)

    active_name = f"ctl_{active_tid}_seq"
    if active_name not in matplotlib.colormaps:
        matplotlib.colormaps.register(_make_cmap(active_name, resolved), name=active_name)

    if _ACTIVE_MPL_CMAP_THEME_ID != active_tid or "ctl_theme_seq" not in matplotlib.colormaps:
        if "ctl_theme_seq" in matplotlib.colormaps:
            matplotlib.colormaps.unregister("ctl_theme_seq")
        matplotlib.colormaps.register(_make_cmap("ctl_theme_seq", resolved), name="ctl_theme_seq")
        _ACTIVE_MPL_CMAP_THEME_ID = active_tid
    return active_name


_register_ctl_colormaps = _register_theme_colormap


def _register_mpl_fonts(fonts_dir: Path) -> None:
    from matplotlib import font_manager

    for ttf in sorted(fonts_dir.glob("*.ttf")):
        try:
            font_manager.fontManager.addfont(str(ttf))
        except (OSError, ValueError, RuntimeError):
            continue


def _data_box_to_norm(
    ax: Any,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    w_phys: float,
    h_phys: float,
) -> dict[str, float]:
    pts = ax.transData.transform([(x0, y0), (x1, y1)])
    px_lo = min(float(pts[0][0]), float(pts[1][0]))
    px_hi = max(float(pts[0][0]), float(pts[1][0]))
    py_lo = min(float(pts[0][1]), float(pts[1][1]))
    py_hi = max(float(pts[0][1]), float(pts[1][1]))
    x = _clamp01(px_lo / w_phys)
    y = _clamp01(1.0 - py_hi / h_phys)
    w = _clamp01((px_hi - px_lo) / w_phys)
    h = _clamp01((py_hi - py_lo) / h_phys)
    return {
        "x": round(x, 6),
        "y": round(y, 6),
        "w": round(min(w, 1.0 - x), 6),
        "h": round(min(h, 1.0 - y), 6),
    }


def _axes_bbox_to_norm(ax: Any, w_phys: float, h_phys: float) -> dict[str, float]:
    bb = ax.get_window_extent()
    x = _clamp01(float(bb.x0) / w_phys)
    y = _clamp01(1.0 - float(bb.y1) / h_phys)
    w = _clamp01(float(bb.width) / w_phys)
    h = _clamp01(float(bb.height) / h_phys)
    return {
        "x": round(x, 6),
        "y": round(y, 6),
        "w": round(min(w, 1.0 - x), 6),
        "h": round(min(h, 1.0 - y), 6),
    }


def _render_mpl_chart_asset(
    *,
    spec: dict[str, Any],
    width_px: int,
    dpr: int,
    out_png: Path,
    templates_dir: Path,
    fonts_dir: Path,
    workspace_dir: Path | None = None,
    theme: Any | None = None,
) -> dict[str, Any]:
    del templates_dir  # Dynamic rcParams compiled directly from active V6 theme (F12)
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import seaborn as sns

    resolved_theme = _coerce_theme_dict(theme, workspace_dir=workspace_dir)
    surfaces = resolved_theme["surfaces"]
    accents = resolved_theme["accents"]

    _register_mpl_fonts(fonts_dir)
    default_cmap = _register_theme_colormap(resolved_theme)
    rc_params = build_mpl_rcparams(
        resolved_theme,
        transparent_axes=bool(spec.get("transparent_axes", False)),
    )

    chart_type = str(spec.get("chart_type", "")).strip().lower()
    height_px = int(spec.get("height_px", round(width_px * 0.6)))
    dpi = int(spec.get("dpi", dpr * 100))

    anchors: dict[str, dict[str, float]] = {}
    routes: dict[str, list[tuple[float, float]]] = {}

    with plt.rc_context(rc_params):
        fig: Any = None
        try:
            if chart_type == "multi_panel_bar_line":
                panels = list(spec.get("panels") or [])
                if not panels:
                    raise AssetRenderError("multi_panel_bar_line requires non-empty `panels` list.")
                nrows = int(spec.get("nrows", 1 if len(panels) <= 2 else 2))
                ncols = int(spec.get("ncols", (len(panels) + nrows - 1) // nrows))
                fig, axes_arr = plt.subplots(
                    nrows,
                    ncols,
                    figsize=(width_px / 100.0, height_px / 100.0),
                    dpi=dpi,
                    layout="constrained",
                    squeeze=False,
                )
                flat_axes = list(axes_arr.flat)
                if spec.get("title"):
                    fig.suptitle(
                        str(spec["title"]),
                        color=str(surfaces["text_primary"]),
                        fontsize=15,
                        fontweight="bold",
                    )
                for idx, panel in enumerate(panels):
                    ax = flat_axes[idx]
                    kind = str(panel.get("kind", "line")).lower()
                    if panel.get("title"):
                        ax.set_title(str(panel["title"]))
                    if panel.get("xlabel"):
                        ax.set_xlabel(str(panel["xlabel"]))
                    if panel.get("ylabel"):
                        ax.set_ylabel(str(panel["ylabel"]))
                    if kind == "bar":
                        x_vals = panel.get("x", list(range(len(panel.get("y", [])))))
                        y_vals = panel.get("y", [])
                        ax.bar(
                            x_vals,
                            y_vals,
                            yerr=panel.get("yerr"),
                            color=panel.get("color", str(accents["primary"])),
                            alpha=0.88,
                            capsize=4,
                        )
                    else:
                        series = panel.get("series") or [
                            {
                                "x": panel.get("x", []),
                                "y": panel.get("y", []),
                                "label": panel.get("label"),
                                "color": panel.get("color", str(accents["primary"])),
                            }
                        ]
                        for s in series:
                            ax.plot(
                                s["x"],
                                s["y"],
                                label=s.get("label"),
                                color=s.get("color"),
                                linewidth=2.2,
                                marker=s.get("marker"),
                            )
                        if any(s.get("label") for s in series):
                            ax.legend(loc="best")
                for extra_ax in flat_axes[len(panels) :]:
                    extra_ax.set_visible(False)

                fig.canvas.draw()
                w_phys, h_phys = float(fig.bbox.width), float(fig.bbox.height)
                for idx, panel in enumerate(panels):
                    ax = flat_axes[idx]
                    pbox = _axes_bbox_to_norm(ax, w_phys, h_phys)
                    anchors[f"panel_{idx}"] = pbox
                    if panel.get("anchor_id"):
                        anchors[str(panel["anchor_id"])] = pbox
                    for region in panel.get("regions") or []:
                        anchors[str(region["anchor_id"])] = _data_box_to_norm(
                            ax,
                            float(region["x0"]),
                            float(region["y0"]),
                            float(region["x1"]),
                            float(region["y1"]),
                            w_phys,
                            h_phys,
                        )

            else:
                fig, ax = plt.subplots(
                    figsize=(width_px / 100.0, height_px / 100.0),
                    dpi=dpi,
                    layout="constrained",
                )
                if chart_type == "heatmap":
                    matrix = np.asarray(spec["values"], dtype=float)
                    n_rows, n_cols = matrix.shape
                    cmap = str(spec.get("cmap", default_cmap))
                    fmt = str(spec.get("fmt", ".2f"))
                    mask = (
                        np.asarray(spec["mask"], dtype=bool)
                        if spec.get("mask") is not None
                        else None
                    )
                    sns.heatmap(
                        matrix,
                        ax=ax,
                        annot=bool(spec.get("annot", True)),
                        fmt=fmt,
                        cmap=cmap,
                        mask=mask,
                        xticklabels=spec.get("x_labels", True),
                        yticklabels=spec.get("y_labels", True),
                        linewidths=0.6,
                        linecolor=str(surfaces["canvas_bg"]),
                        cbar=bool(spec.get("cbar", True)),
                        vmin=spec.get("vmin"),
                        vmax=spec.get("vmax"),
                    )
                    if bool(spec.get("masked_hatch", False)):
                        hatch_mask = (
                            mask | np.isnan(matrix) if mask is not None else np.isnan(matrix)
                        )
                        if bool(hatch_mask.any()):
                            from matplotlib.patches import Rectangle as MplRect

                            hatch_pattern = str(spec.get("masked_hatch_pattern", "///"))
                            for r in range(n_rows):
                                for c in range(n_cols):
                                    if bool(hatch_mask[r, c]):
                                        ax.add_patch(
                                            MplRect(
                                                (float(c), float(r)),
                                                1.0,
                                                1.0,
                                                facecolor=str(surfaces["surface"]),
                                                edgecolor=str(surfaces["border"]),
                                                hatch=hatch_pattern,
                                                linewidth=0.6,
                                                zorder=3,
                                            )
                                        )
                    if spec.get("title"):
                        ax.set_title(str(spec["title"]), pad=12)
                    if spec.get("xlabel"):
                        ax.set_xlabel(str(spec["xlabel"]))
                    if spec.get("ylabel"):
                        ax.set_ylabel(str(spec["ylabel"]))

                    fig.canvas.draw()
                    w_phys, h_phys = float(fig.bbox.width), float(fig.bbox.height)
                    anchors["plot_area"] = _axes_bbox_to_norm(ax, w_phys, h_phys)
                    for r in range(n_rows):
                        anchors[f"row_{r}"] = _data_box_to_norm(
                            ax, 0.0, float(r), float(n_cols), float(r + 1), w_phys, h_phys
                        )
                        for c in range(n_cols):
                            anchors[f"cell_{r}_{c}"] = _data_box_to_norm(
                                ax, float(c), float(r), float(c + 1), float(r + 1), w_phys, h_phys
                            )
                    for c in range(n_cols):
                        anchors[f"col_{c}"] = _data_box_to_norm(
                            ax, float(c), 0.0, float(c + 1), float(n_rows), w_phys, h_phys
                        )

                elif chart_type == "histogram_ci":
                    samples = np.asarray(spec["samples"], dtype=float)
                    bins = int(spec.get("bins", 25))
                    sns.histplot(
                        samples,
                        bins=bins,
                        kde=bool(spec.get("kde", True)),
                        ax=ax,
                        color=str(spec.get("color", accents["primary"])),
                        alpha=0.55,
                        edgecolor=str(surfaces["canvas_bg"]),
                    )
                    ci_low = float(spec.get("ci_low", np.percentile(samples, 2.5)))
                    ci_high = float(spec.get("ci_high", np.percentile(samples, 97.5)))
                    point_est = float(spec.get("point_estimate", float(np.mean(samples))))
                    ax.axvspan(
                        ci_low,
                        ci_high,
                        color=str(accents["positive"]),
                        alpha=0.20,
                        label=spec.get("ci_label", "95% CI"),
                    )
                    ax.axvline(
                        point_est,
                        color=str(accents["warning_ink"]),
                        linewidth=2.4,
                        linestyle="-",
                        label=f"Estimate ({point_est:.2f})",
                    )
                    null_val = spec.get("null_value")
                    if null_val is not None:
                        ax.axvline(
                            float(null_val),
                            color=str(accents["negative"]),
                            linewidth=2.0,
                            linestyle="--",
                            label=f"Null ({float(null_val):.2f})",
                        )
                    if spec.get("title"):
                        ax.set_title(str(spec["title"]), pad=10)
                    if spec.get("xlabel"):
                        ax.set_xlabel(str(spec["xlabel"]))
                    if spec.get("ylabel"):
                        ax.set_ylabel(str(spec["ylabel"]))
                    ax.legend(loc="best")

                    fig.canvas.draw()
                    w_phys, h_phys = float(fig.bbox.width), float(fig.bbox.height)
                    y_lo, y_hi = ax.get_ylim()
                    x_span = max(ax.get_xlim()[1] - ax.get_xlim()[0], 1e-6)
                    pad_x = x_span * 0.015
                    anchors["plot_area"] = _axes_bbox_to_norm(ax, w_phys, h_phys)
                    anchors["ci_band"] = _data_box_to_norm(
                        ax, ci_low, y_lo, ci_high, y_hi, w_phys, h_phys
                    )
                    anchors["point_estimate"] = _data_box_to_norm(
                        ax, point_est - pad_x, y_lo, point_est + pad_x, y_hi, w_phys, h_phys
                    )
                    if null_val is not None:
                        nv = float(null_val)
                        anchors["null_line"] = _data_box_to_norm(
                            ax, nv - pad_x, y_lo, nv + pad_x, y_hi, w_phys, h_phys
                        )

                elif chart_type == "scatter_clusters":
                    clusters = list(spec.get("clusters") or [])
                    palette = _theme_mpl_cycle_colors(resolved_theme)
                    for idx, cl in enumerate(clusters):
                        xs = np.asarray(cl["x"], dtype=float)
                        ys = np.asarray(cl["y"], dtype=float)
                        ax.scatter(
                            xs,
                            ys,
                            s=float(cl.get("size", 22)),
                            alpha=float(cl.get("alpha", 0.78)),
                            color=str(cl.get("color", palette[idx % len(palette)])),
                            label=cl.get("label", cl.get("anchor_id", f"cluster_{idx}")),
                            edgecolors="none",
                        )
                    pareto = spec.get("pareto_frontier")
                    if pareto:
                        px = [float(p[0]) for p in pareto]
                        py = [float(p[1]) for p in pareto]
                        ax.plot(
                            px,
                            py,
                            color=str(accents["warning_ink"]),
                            linewidth=2.4,
                            linestyle="--",
                            label="Pareto frontier",
                        )
                    if spec.get("title"):
                        ax.set_title(str(spec["title"]), pad=10)
                    if spec.get("xlabel"):
                        ax.set_xlabel(str(spec["xlabel"]))
                    if spec.get("ylabel"):
                        ax.set_ylabel(str(spec["ylabel"]))
                    if clusters:
                        ax.legend(loc="best")

                    fig.canvas.draw()
                    w_phys, h_phys = float(fig.bbox.width), float(fig.bbox.height)
                    anchors["plot_area"] = _axes_bbox_to_norm(ax, w_phys, h_phys)
                    for idx, cl in enumerate(clusters):
                        xs = np.asarray(cl["x"], dtype=float)
                        ys = np.asarray(cl["y"], dtype=float)
                        if len(xs) == 0:
                            continue
                        key = str(cl.get("anchor_id", f"cluster_{idx}"))
                        anchors[key] = _data_box_to_norm(
                            ax,
                            float(np.min(xs)),
                            float(np.min(ys)),
                            float(np.max(xs)),
                            float(np.max(ys)),
                            w_phys,
                            h_phys,
                        )
                    for callout in spec.get("callouts") or []:
                        anchors[str(callout["anchor_id"])] = _data_box_to_norm(
                            ax,
                            float(callout["x0"]),
                            float(callout["y0"]),
                            float(callout["x1"]),
                            float(callout["y1"]),
                            w_phys,
                            h_phys,
                        )
                    if pareto:
                        pts_disp = ax.transData.transform(
                            [(float(p[0]), float(p[1])) for p in pareto]
                        )
                        routes["pareto_frontier"] = [
                            (
                                round(_clamp01(float(p[0]) / w_phys), 6),
                                round(_clamp01(1.0 - float(p[1]) / h_phys), 6),
                            )
                            for p in pts_disp
                        ]
                else:
                    raise AssetRenderError(
                        f"Unsupported mpl_chart chart_type {chart_type!r} "
                        "(expected: heatmap, histogram_ci, scatter_clusters, multi_panel_bar_line)."
                    )

            tmp_png = out_png.with_name(f"{out_png.name}.tmp.{os.getpid()}.png")
            try:
                # NEVER pass bbox_inches="tight" (preserves exact 0.0px ax.transData parity)
                fig.savefig(tmp_png, dpi=dpi, transparent=True, format="png")
                os.replace(tmp_png, out_png)
            except BaseException:
                tmp_png.unlink(missing_ok=True)
                raise
        finally:
            if fig is not None:
                plt.close(fig)

    with Image.open(out_png) as im:
        saved_w, saved_h = im.size
    if abs(saved_w - round(w_phys)) > 2 or abs(saved_h - round(h_phys)) > 2:
        raise AssetRenderError(
            f"Matplotlib PNG dimensions {saved_w}x{saved_h} drifted from fig.bbox "
            f"{round(w_phys)}x{round(h_phys)}."
        )

    return {
        "canvas_px": {
            "width": width_px,
            "height": height_px,
            "dpr": dpr,
            "physical_width": saved_w,
            "physical_height": saved_h,
        },
        "anchors": anchors,
        "routes": routes,
        "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
    }


# ---------------------------------------------------------------------------
# Unified Asset Compilation & SHA-256 Cache Orchestrator
# ---------------------------------------------------------------------------


GENMEDIA_PRODUCERS: frozenset[str] = frozenset({"editorial_plate", "icon_emblem", "omni_video"})
MOTION_PRODUCERS: frozenset[str] = frozenset({"html_motion", "omni_video", "normal_relight"})


def _mpl_style_hash_payload(theme: Mapping[str, Any]) -> dict[str, Any]:
    """Build a pure-JSON hashable payload describing dynamic Matplotlib styling for ``theme``."""
    surfaces = theme["surfaces"]
    typography = theme["typography"]
    sub = theme["sub_engines"]
    return {
        "theme_id": str(theme["theme_id"]),
        "polarity": str(theme["polarity"]),
        "surfaces": {
            "surface": str(surfaces["surface"]),
            "surface_elevated": str(surfaces["surface_elevated"]),
            "surface_code": str(surfaces["surface_code"]),
            "canvas_bg": str(surfaces["canvas_bg"]),
            "border": str(surfaces["border"]),
            "border_soft": str(surfaces["border_soft"]),
            "text_primary": str(surfaces["text_primary"]),
            "text_muted": str(surfaces["text_muted"]),
        },
        "cycle_colors": _theme_mpl_cycle_colors(theme),
        "mpl_colormap_stops": [str(c) for c in sub["mpl_colormap_stops"]],
        "body_sans": str(typography.get("body_sans", "Inter")),
        "mono": str(typography.get("mono", "JetBrains Mono NL")),
    }


def _template_file_hash(
    producer: str,
    template: str | None,
    templates_dir: Path,
    *,
    icons_path: Path | None = None,
    workspace_dir: Path | None = None,
    theme: Any | None = None,
) -> str:
    if producer == "html_card":
        tpl_name = template or "comparison_card"
        tpl_file = templates_dir / (tpl_name if tpl_name.endswith(".html") else f"{tpl_name}.html")
        base_file = templates_dir / "_base_card.html"
        parts: dict[str, str] = {}
        if base_file.is_file():
            parts["_base_card.html"] = file_sha256(base_file)
        if tpl_file.is_file():
            parts[tpl_file.name] = file_sha256(tpl_file)
        resolved_icons = icons_path or resolve_icons_path()
        if resolved_icons.is_file():
            parts["lucide_paths.json"] = file_sha256(resolved_icons)
        return canonical_sha256(parts)
    if producer == "html_motion":
        tpl_name = template or "act_stinger"
        tpl_file = _resolve_motion_template_path(
            tpl_name, templates_dir, workspace_dir=workspace_dir
        )
        parts = {}
        if tpl_file is not None and tpl_file.is_file():
            if _template_uses_v5_web_runtime(tpl_file, templates_dir):
                base_web = tpl_file.parent / "_base_web_scene.html"
                if not base_web.is_file():
                    base_web = templates_dir / "web_scenes" / "_base_web_scene.html"
                if base_web.is_file() and base_web.resolve() != tpl_file.resolve():
                    parts["_base_web_scene.html"] = file_sha256(base_web)
            parts[tpl_file.name] = file_sha256(tpl_file)
        resolved_icons = icons_path or resolve_icons_path()
        if resolved_icons.is_file():
            parts["lucide_paths.json"] = file_sha256(resolved_icons)
        return canonical_sha256(parts)
    if producer == "d2_diagram":
        resolved_theme = _coerce_theme_dict(theme, workspace_dir=workspace_dir)
        sub = resolved_theme["sub_engines"]
        return canonical_sha256(
            {
                "d2_preamble": build_d2_preamble(resolved_theme),
                "d2_theme_id": int(sub["d2_theme_id"]),
                "d2_sketch": bool(sub["d2_sketch"]),
                "body_sans": str(resolved_theme["typography"].get("body_sans", "Inter")),
                "mono": str(resolved_theme["typography"].get("mono", "JetBrains Mono NL")),
            }
        )
    if producer == "mpl_chart":
        resolved_theme = _coerce_theme_dict(theme, workspace_dir=workspace_dir)
        return canonical_sha256(_mpl_style_hash_payload(resolved_theme))
    return canonical_sha256({})


def _resolve_genmedia_bible_and_dir(
    *,
    visual_bible: BookVisualBible | None = None,
    visual_bible_path: Path | None = None,
    book_dir: Path | None = None,
    workspace: Path | None = None,
) -> tuple[BookVisualBible | None, Path | None]:
    """Resolve ``(BookVisualBible, book_dir)`` from explicit args or workspace discovery."""
    if visual_bible is not None:
        resolved_dir = book_dir
        if resolved_dir is None and visual_bible_path is not None:
            resolved_dir = (
                visual_bible_path.resolve().parent
                if visual_bible_path.is_file()
                else visual_bible_path.resolve()
            )
        if resolved_dir is None and workspace is not None:
            resolved_dir = workspace.resolve().parent
        return visual_bible, resolved_dir

    if visual_bible_path is not None:
        vp = Path(visual_bible_path).resolve()
        bible_file = vp / "visual_bible.json" if vp.is_dir() else vp
        if bible_file.is_file():
            return load_visual_bible(bible_file), bible_file.parent
        return None, None

    if workspace is not None:
        import visual_bible as visual_bible_mod

        return visual_bible_mod.resolve_book_visual_bible(workspace)

    return None, None


def _resolve_project_saturation_boost(
    workspace: Path | None,
    *,
    theme: Any | None = None,
) -> float:
    resolved_theme = _coerce_theme_dict(theme, workspace_dir=workspace)
    theme_sat = float(resolved_theme["postprod"]["saturation_boost"])
    if workspace is not None:
        proj_json = workspace / "project.json"
        if proj_json.is_file():
            with contextlib.suppress(OSError, ValueError, RuntimeError):
                cfg_sat = float(load_project_manifest(proj_json).config.saturation_boost)
                if abs(cfg_sat - 1.0) > 1e-6:
                    return cfg_sat
    return theme_sat


def _resolve_project_visual_tier(workspace: Path | None) -> str:
    if workspace is not None:
        proj_json = workspace / "project.json"
        if proj_json.is_file():
            with contextlib.suppress(OSError, ValueError, RuntimeError):
                return str(load_project_manifest(proj_json).config.visual_tier)
    return "editorial_standard"


def expected_asset_spec_hash(
    asset_spec: AssetSpec | Mapping[str, Any],
    *,
    workspace: Path | None = None,
    symbol_palette: Mapping[str, Any] | None = None,
    templates_dir: Path | None = None,
    fonts_dir: Path | None = None,
    fonts_hash: str | None = None,
    icons_path: Path | None = None,
    visual_bible: BookVisualBible | None = None,
    visual_bible_path: Path | None = None,
    visual_bible_sha256: str | None = None,
    saturation_boost: float | None = None,
    tokens_sha256: str | None = None,
    vendor_sha256: str | None = None,
    data_ref_sha256: str | None = None,
    assets_dir: Path | None = None,
    scene_dir: Path | None = None,
    book_dir: Path | None = None,
    theme: Any | None = None,
    theme_sha256: str | None = None,
) -> str:
    """Compute the canonical Node N3c ``spec_hash`` shared by ``render_assets.py`` & ``render_scene.py``.

    For ``editorial_plate``, ``icon_emblem``, and ``omni_video``, automatically incorporates
    ``visual_bible.visual_bible_sha256`` and ``project.config.saturation_boost`` so
    ``render_assets.compile_asset()`` and ``render_scene._scene_assets_need_rebuild()``
    remain strictly in sync without drift.

    Incorporates ``theme_sha256`` so switching themes cleanly invalidates all cached assets.
    For ``html_motion`` templates living in ``web_scenes/`` or referencing ``ctl.local/vendor/``,
    incorporates ``tokens_sha256`` and ``vendor_sha256``. For Phase 2 ``data_ref``, Stage 3
    ``anchor_map``, ``omni_video`` endpoint plates, and ``normal_relight`` base+normals inputs,
    incorporates verified digests via ``data_ref_sha256``.
    """
    data = (
        asset_spec.model_dump(mode="json")
        if isinstance(asset_spec, AssetSpec)
        else dict(asset_spec)
    )
    producer = str(data["producer"])
    template = data.get("template")
    width_px = int(data.get("width_px", 1200))
    dpr = int(data.get("dpr", 3))
    spec_payload = dict(data.get("spec") or {})

    # Hard isometric depth warp guardrail on every asset spec supplying depth_parallax_px
    _validate_spec_depth_parallax(spec_payload)

    resolved_theme = _coerce_theme_dict(theme, workspace_dir=workspace)
    resolved_theme_sha = (
        theme_sha256 if theme_sha256 is not None else ctl_tokens.theme_sha256(resolved_theme)
    )

    t_dir = templates_dir or resolve_templates_dir()
    f_hash = (
        fonts_hash
        if fonts_hash is not None
        else _compute_font_dir_hash(fonts_dir or resolve_fonts_dir())
    )
    tpl_sha = _template_file_hash(
        producer,
        template,
        t_dir,
        icons_path=icons_path,
        workspace_dir=workspace,
        theme=resolved_theme,
    )

    resolved_vb_sha = ""
    resolved_sat_boost: float | None = None
    resolved_book_dir = book_dir
    if producer in GENMEDIA_PRODUCERS:
        if visual_bible_sha256 is not None:
            resolved_vb_sha = visual_bible_sha256
            if resolved_book_dir is None and workspace is not None:
                resolved_book_dir = workspace.resolve().parent
        else:
            bible, found_book_dir = _resolve_genmedia_bible_and_dir(
                visual_bible=visual_bible,
                visual_bible_path=visual_bible_path,
                book_dir=book_dir,
                workspace=workspace,
            )
            resolved_vb_sha = bible.visual_bible_sha256 if bible is not None else ""
            if resolved_book_dir is None:
                resolved_book_dir = found_book_dir

        resolved_sat_boost = (
            float(saturation_boost)
            if saturation_boost is not None
            else _resolve_project_saturation_boost(workspace, theme=resolved_theme)
        )

    resolved_tokens_sha: str | None = None
    resolved_vendor_sha: str | None = None
    if producer == "html_motion":
        tpl_file = _resolve_motion_template_path(
            str(template or "act_stinger"), t_dir, workspace_dir=workspace
        )
        if _template_uses_v5_web_runtime(tpl_file, t_dir):
            resolved_tokens_sha = (
                tokens_sha256
                if tokens_sha256 is not None
                else ctl_tokens.tokens_sha256(
                    theme_id=str(resolved_theme["theme_id"]),
                    plugin_root=resolve_plugin_root(),
                )
            )
            resolved_vendor_sha = (
                vendor_sha256
                if vendor_sha256 is not None
                else ctl_tokens.vendor_sha256(resolve_vendor_dir())
            )

    # Resolve Phase 2 data_ref / Stage 3 anchor_map / omni_video frames / normal_relight plates
    effective_scene_dir = (
        scene_dir
        if scene_dir is not None
        else (assets_dir.parent if assets_dir is not None else None)
    )
    resolved_data_ref_sha: str | None = data_ref_sha256
    if resolved_data_ref_sha is None:
        raw_data_ref = spec_payload.get("data_ref") or data.get("data_ref")
        if raw_data_ref:
            _, resolved_data_ref_sha, _ = _resolve_and_load_data_ref(
                str(raw_data_ref),
                workspace_dir=workspace,
                scene_dir=effective_scene_dir,
            )

    extra_dep_hashes: dict[str, Any] = {}
    if isinstance(spec_payload.get("anchor_map"), Mapping) and spec_payload["anchor_map"]:
        manifest_path = _resolve_audio_manifest_path(
            workspace_dir=workspace, scene_dir=effective_scene_dir, spec=spec_payload
        )
        if manifest_path is not None:
            rel_anchors, clip_start_s, _ = resolve_stage3_anchor_map(
                spec_payload, workspace_dir=workspace, scene_dir=effective_scene_dir
            )
            extra_dep_hashes["stage3_anchors"] = rel_anchors
            extra_dep_hashes["stage3_clip_start_s"] = clip_start_s

    if producer == "omni_video":
        mode_raw = (
            str(spec_payload.get("omni_mode", spec_payload.get("mode", "image_to_video")))
            .strip()
            .lower()
        )
        first_ref = spec_payload.get("first_frame_path") or spec_payload.get("first_frame_asset")
        last_ref = spec_payload.get("last_frame_path") or spec_payload.get("last_frame_asset")
        first_p = _resolve_asset_file_ref(
            first_ref,
            assets_dir=assets_dir,
            scene_dir=effective_scene_dir,
            workspace_dir=workspace,
            book_dir=resolved_book_dir,
        )
        last_p = (
            first_p
            if mode_raw == "ambient_loop"
            else _resolve_asset_file_ref(
                last_ref,
                assets_dir=assets_dir,
                scene_dir=effective_scene_dir,
                workspace_dir=workspace,
                book_dir=resolved_book_dir,
            )
        )
        if first_p is not None:
            extra_dep_hashes["omni_first_frame_sha256"] = file_sha256(first_p)
        if last_p is not None:
            extra_dep_hashes["omni_last_frame_sha256"] = file_sha256(last_p)
    elif producer == "normal_relight":
        base_p, norm_p = _resolve_normal_relight_inputs(
            spec_payload,
            assets_dir=assets_dir,
            scene_dir=effective_scene_dir,
            workspace_dir=workspace,
            book_dir=resolved_book_dir,
        )
        if base_p is not None:
            extra_dep_hashes["normal_relight_base_sha256"] = file_sha256(base_p)
        if norm_p is not None:
            extra_dep_hashes["normal_relight_normals_sha256"] = file_sha256(norm_p)

    if extra_dep_hashes:
        if resolved_data_ref_sha is not None:
            extra_dep_hashes["data_ref_sha256"] = resolved_data_ref_sha
        resolved_data_ref_sha = canonical_sha256(extra_dep_hashes)

    return compute_asset_spec_hash(
        {
            "producer": producer,
            "template": template,
            "spec": spec_payload,
            "width_px": width_px,
            "dpr": dpr,
        },
        template_sha256=tpl_sha,
        symbol_palette=symbol_palette or {},
        fonts_sha256=f_hash,
        visual_bible_sha256=resolved_vb_sha,
        saturation_boost=resolved_sat_boost,
        tokens_sha256=resolved_tokens_sha,
        vendor_sha256=resolved_vendor_sha,
        data_ref_sha256=resolved_data_ref_sha,
        theme_sha256=resolved_theme_sha,
    )


def _should_bypass_fallback_cache(
    *,
    qa_paths: tuple[Path, Path],
    has_live_genmedia: bool,
) -> bool:
    """Return True if a cached fallback came from an offline/disabled run and live GenMedia is ready."""
    if not has_live_genmedia:
        return False
    for qa_path in qa_paths:
        if qa_path.is_file():
            with contextlib.suppress(OSError, json.JSONDecodeError, ValueError, TypeError):
                qa_data = json.loads(qa_path.read_text(encoding="utf-8"))
                reason = str(qa_data.get("reason", "")).lower()
                return any(
                    tok in reason
                    for tok in (
                        "--no-genmedia",
                        "deterministic_pro",
                        "gemini_api_key is unset",
                        "bookvisualbible not found",
                    )
                )
    return False


def _is_stateless_batch_genmedia_eligible(asset_spec: Mapping[str, Any]) -> bool:
    """Return True iff an asset spec qualifies for stateless ``generateContent`` JSONL Batch."""
    producer = str(asset_spec.get("producer", ""))
    if producer not in ("editorial_plate", "icon_emblem"):
        return False
    spec = asset_spec.get("spec") or {}
    if not isinstance(spec, Mapping):
        return False
    raw_layers = spec.get("layers", 1)
    if isinstance(raw_layers, bool):
        return False
    try:
        layers = int(raw_layers)
    except (TypeError, ValueError):
        return False
    if layers != 1:
        return False
    prev_ix = spec.get("previous_interaction_id")
    return not (prev_ix is not None and str(prev_ix).strip())


def _accumulate_genmedia_billing(billing_out: dict[str, Any], b: Mapping[str, Any]) -> None:
    billing_out["genmedia_images_generated"] = int(
        billing_out.get("genmedia_images_generated", 0)
    ) + int(b.get("genmedia_images_generated", 0))
    billing_out["genmedia_layers_billed"] = int(billing_out.get("genmedia_layers_billed", 0)) + int(
        b.get("genmedia_layers_billed", 0)
    )
    billing_out["genmedia_vlm_qa_calls"] = int(billing_out.get("genmedia_vlm_qa_calls", 0)) + int(
        b.get("genmedia_vlm_qa_calls", 0)
    )
    billing_out["decision_qa_calls"] = int(billing_out.get("decision_qa_calls", 0)) + int(
        b.get("decision_qa_calls", 0)
    )
    billing_out["helium_qa_calls"] = int(billing_out.get("helium_qa_calls", 0)) + int(
        b.get("helium_qa_calls", 0)
    )
    billing_out["nb3_thought_tokens"] = int(billing_out.get("nb3_thought_tokens", 0)) + int(
        b.get("nb3_thought_tokens", 0)
    )
    if b.get("omni_videos_generated"):
        billing_out["omni_videos_generated"] = int(
            billing_out.get("omni_videos_generated", 0)
        ) + int(b.get("omni_videos_generated", 0))
    billing_out["estimated_api_cost_usd"] = round(
        float(billing_out.get("estimated_api_cost_usd", 0.0))
        + float(b.get("estimated_api_cost_usd", 0.0)),
        6,
    )
    if b.get("actual_api_cost_usd") is not None:
        billing_out["actual_api_cost_usd"] = round(
            float(billing_out.get("actual_api_cost_usd", 0.0))
            + float(b.get("actual_api_cost_usd", 0.0)),
            6,
        )


def _finalize_batched_genmedia_asset(
    *,
    asset_id: str,
    producer: str,
    spec: Mapping[str, Any],
    raw_payloads: list[bytes],
    batch_telemetry: Any,
    out_dir: Path,
    visual_bible: BookVisualBible | None,
    saturation_boost: float,
    skip_vlm_qa: bool,
    client: Any | None,
    book_dir: Path | None,
    workspace_dir: Path | None,
    spec_hash_short: str,
    out_png: Path,
    expected_anchors: list[str],
    dpr: int,
    visual_tier: str,
    qa_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Bake & Gate B.5 QA a stateless Batch PNG; fall back to Standard Interactions on QA retry."""
    import dataclasses

    import genmedia_assets

    is_emblem = producer == "icon_emblem"
    transparent_rgba = bool(spec.get("transparent_rgba", is_emblem))
    image_size = str(spec.get("image_size", "1K" if is_emblem else "2K"))
    custom_size = spec.get("custom_size")
    effective_dpr = max(1, int(dpr))
    size_tier = genmedia_assets.resolve_image_size_tier(str(custom_size or image_size))
    thinking_level = str(spec.get("thinking_level", genmedia_assets.DEFAULT_NB3_THINKING_LEVEL))

    batch_cost = round(float(getattr(batch_telemetry, "cost_usd", 0.0)), 6)
    batch_in_tok = int(getattr(batch_telemetry, "input_tokens", 0))
    batch_thought_tok = int(getattr(batch_telemetry, "thought_tokens", 0))
    batch_img_tok = int(getattr(batch_telemetry, "media_output_tokens", 0))
    batch_cost_src = str(getattr(batch_telemetry, "cost_source", "estimate"))

    billing: dict[str, Any] = {
        "genmedia_images_generated": 1,
        "genmedia_layers_billed": max(1, len(raw_payloads)),
        "genmedia_vlm_qa_calls": 0,
        "decision_qa_calls": 0,
        "helium_qa_calls": 0,
        "nb3_input_tokens": batch_in_tok,
        "nb3_thought_tokens": batch_thought_tok,
        "nb3_image_output_tokens": batch_img_tok,
        "estimated_api_cost_usd": batch_cost,
        "actual_api_cost_usd": batch_cost,
        "cost_source": batch_cost_src,
        "image_size_tier": size_tier,
        "thinking_level": thinking_level,
        "service_tier": "batch",
        "unit_layer_cost_usd": round(genmedia_assets.NB3_IMAGE_COST_USD[size_tier] * 0.5, 6),
    }

    contact_sheet_path: Path | None = None
    if visual_bible is not None and visual_bible.style_contact_sheet_path:
        cand = Path(visual_bible.style_contact_sheet_path)
        if not cand.is_absolute() and book_dir is not None:
            cand = book_dir / cand
        if cand.is_file():
            contact_sheet_path = cand

    subject_prompt = str(spec.get("prompt", "")).strip() or f"{producer} for {asset_id}"

    raw_img = Image.open(io.BytesIO(raw_payloads[0])).convert("RGBA")
    baked_img, comp_telemetry = genmedia_assets.postprocess_genmedia_plate(
        raw_img,
        transparent_rgba=transparent_rgba,
        saturation_boost=saturation_boost,
    )
    qa_res = genmedia_assets.run_gate_b5_qa(
        baked_img=baked_img,
        telemetry=comp_telemetry,
        transparent_rgba=transparent_rgba,
        subject_prompt=subject_prompt,
        contact_sheet_path=contact_sheet_path,
        layers_expected=1,
        layers_actual=1,
        enforce_layer_count=True,
        skip_vlm_qa=skip_vlm_qa,
        client=client,
        qa_fn=qa_fn,
    )
    if qa_res.vlm_qa_calls > 0:
        billing["genmedia_vlm_qa_calls"] += qa_res.vlm_qa_calls
        billing["decision_qa_calls"] += qa_res.decision_qa_calls
        billing["helium_qa_calls"] += qa_res.helium_qa_calls
        billing["estimated_api_cost_usd"] = round(
            billing["estimated_api_cost_usd"] + qa_res.qa_cost_usd, 6
        )
        billing["actual_api_cost_usd"] = round(
            billing["actual_api_cost_usd"] + qa_res.qa_cost_usd, 6
        )

    batch_attempt_log = {
        "attempt": 0,
        "service_tier": "batch",
        "status": "passed" if qa_res.passed else "gate_b5_failed",
        "layers_extracted": len(raw_payloads),
        "failed_checks": qa_res.failed_checks,
        "cohesion_score": qa_res.cohesion_score,
        "detected_tokens": qa_res.detected_tokens,
        "critique": qa_res.critique,
        "vlm_qa_calls": qa_res.vlm_qa_calls,
        "decision_qa_calls": qa_res.decision_qa_calls,
        "helium_qa_calls": qa_res.helium_qa_calls,
        "nb3_telemetry": (
            dataclasses.asdict(batch_telemetry) if dataclasses.is_dataclass(batch_telemetry) else {}
        ),
        "metrics": qa_res.metrics,
    }

    if qa_res.passed:
        stable_png = out_dir / f"{asset_id}.png"
        tmp_png = out_png.with_name(f"{out_png.stem}.tmp.{os.getpid()}.png")
        try:
            baked_img.save(tmp_png, format="PNG")
            os.replace(tmp_png, out_png)
        except BaseException:
            tmp_png.unlink(missing_ok=True)
            raise
        if out_png.resolve() != stable_png.resolve():
            _atomic_link_or_copy(out_png, stable_png)

        stable_qa = out_dir / f"{asset_id}.qa.json"
        target_qa = out_dir / f"{asset_id}_{spec_hash_short}.qa.json"
        qa_payload = {
            "asset_id": asset_id,
            "producer": producer,
            "passed": True,
            "fallback_used": False,
            "service_tier": "batch",
            "cohesion_score": qa_res.cohesion_score,
            "gate_b5_metrics": qa_res.metrics,
            "attempts": [batch_attempt_log],
            "billing": billing,
        }
        save_json_atomic(target_qa, qa_payload)
        if target_qa.resolve() != stable_qa.resolve():
            _atomic_link_or_copy(target_qa, stable_qa)

        def _rel_qa(p: Path) -> str:
            if workspace_dir is not None:
                try:
                    return (
                        (p.parent.resolve() / p.name)
                        .relative_to(workspace_dir.resolve())
                        .as_posix()
                    )
                except ValueError:
                    pass
            return p.as_posix()

        phys_w, phys_h = baked_img.size
        anchors: dict[str, dict[str, float]] = {
            "subject_bounds": dict(comp_telemetry.subject_bounds)
        }
        for anc in expected_anchors:
            if anc not in anchors:
                anchors[anc] = dict(comp_telemetry.subject_bounds)

        return {
            "canvas_px": {
                "width": max(1, round(phys_w / effective_dpr)),
                "height": max(1, round(phys_h / effective_dpr)),
                "dpr": effective_dpr,
                "physical_width": phys_w,
                "physical_height": phys_h,
            },
            "anchors": anchors,
            "routes": {},
            "layers": {},
            "layer_paths": [],
            "qa_json_path": _rel_qa(stable_qa),
            "fallback_used": False,
            "cohesion_score": qa_res.cohesion_score,
            "gate_b5_metrics": qa_res.metrics,
            "qa_checks": {"overflow_x_px": 0, "overflow_y_px": 0},
            "billing": billing,
        }

    # Gate B.5 failed (e.g. OCR text leak or cohesion failure) -> retry on Standard Interactions!
    logger.warning(
        "NB3 batch plate %r failed Gate B.5 (%s); falling back to Standard Interactions for retry.",
        asset_id,
        ", ".join(qa_res.failed_checks) or qa_res.critique,
    )
    retry_raw_out = genmedia_assets.render_genmedia_asset(
        asset_id=asset_id,
        producer=producer,
        spec=spec,
        out_dir=out_dir,
        visual_bible=visual_bible,
        saturation_boost=saturation_boost,
        batch=False,
        no_genmedia=False,
        skip_vlm_qa=skip_vlm_qa,
        client=client,
        book_dir=book_dir,
        workspace_dir=workspace_dir,
        spec_hash_short=spec_hash_short,
        out_png=out_png,
        expected_anchors=expected_anchors,
        dpr=effective_dpr,
        visual_tier=visual_tier,
        qa_fn=qa_fn,
    )
    retry_billing = dict(retry_raw_out.get("billing") or {})
    merged_billing = dict(retry_billing)
    for k in (
        "genmedia_images_generated",
        "genmedia_layers_billed",
        "genmedia_vlm_qa_calls",
        "decision_qa_calls",
        "helium_qa_calls",
        "nb3_input_tokens",
        "nb3_thought_tokens",
        "nb3_image_output_tokens",
    ):
        merged_billing[k] = int(retry_billing.get(k, 0)) + int(billing.get(k, 0))
    merged_billing["estimated_api_cost_usd"] = round(
        float(retry_billing.get("estimated_api_cost_usd", 0.0))
        + float(billing.get("estimated_api_cost_usd", 0.0)),
        6,
    )
    merged_billing["actual_api_cost_usd"] = round(
        float(retry_billing.get("actual_api_cost_usd", 0.0))
        + float(billing.get("actual_api_cost_usd", 0.0)),
        6,
    )
    merged_billing["batch_retry_fallback"] = "standard_interactions"
    retry_raw_out["billing"] = merged_billing
    return retry_raw_out


def compile_asset(
    asset_spec: AssetSpec | Mapping[str, Any],
    *,
    assets_dir: Path,
    workspace_dir: Path | None = None,
    symbol_palette: Mapping[str, Any] | None = None,
    card_renderer: CardRenderer | None = None,
    force: bool = False,
    templates_dir: Path | None = None,
    fonts_dir: Path | None = None,
    visual_bible: BookVisualBible | None = None,
    visual_bible_path: Path | None = None,
    book_dir: Path | None = None,
    saturation_boost: float | None = None,
    visual_tier: str | None = None,
    no_genmedia: bool = False,
    batch: bool = False,
    skip_vlm_qa: bool = False,
    genmedia_client: Any | None = None,
    billing_out: dict[str, Any] | None = None,
    allow_unbounded_duration: bool = False,
    precomputed_batch_result: tuple[list[bytes], Any] | None = None,
    qa_fn: Callable[..., Any] | None = None,
    theme: Any | None = None,
) -> tuple[AssetCacheRecord, AssetAnchorsManifest, bool]:
    """Compile a single asset spec with content-addressed SHA-256 caching.

    Returns ``(AssetCacheRecord, AssetAnchorsManifest, was_cached)``.
    """
    t_dir = templates_dir or resolve_templates_dir()
    f_dir = fonts_dir or resolve_fonts_dir()
    assets_dir.mkdir(parents=True, exist_ok=True)

    is_pydantic_spec = isinstance(asset_spec, AssetSpec)
    asset_dict = asset_spec.model_dump(mode="json") if is_pydantic_spec else dict(asset_spec)

    asset_id = str(asset_dict["asset_id"])
    producer = str(asset_dict["producer"])
    template = asset_dict.get("template")
    width_px = int(asset_dict.get("width_px", 1200))
    dpr = int(asset_dict.get("dpr", 3))
    expected_anchors = list(asset_dict.get("expected_anchors") or [])
    expected_routes = list(asset_dict.get("expected_routes") or [])
    spec_payload = dict(asset_dict.get("spec") or {})
    top_level_data_ref = (
        str(asset_dict["data_ref"]).strip()
        if isinstance(asset_dict.get("data_ref"), str) and str(asset_dict["data_ref"]).strip()
        else None
    )

    # Hard isometric depth warp guardrail on every asset spec supplying depth_parallax_px
    _validate_spec_depth_parallax(spec_payload)

    is_motion = producer in MOTION_PRODUCERS
    is_genmedia = producer in GENMEDIA_PRODUCERS

    resolved_theme = _coerce_theme_dict(theme, workspace_dir=workspace_dir)
    resolved_bible: BookVisualBible | None = None
    resolved_book_dir: Path | None = book_dir
    resolved_vb_sha = ""
    resolved_sat_boost = float(resolved_theme["postprod"]["saturation_boost"])
    resolved_visual_tier = (
        visual_tier if visual_tier is not None else _resolve_project_visual_tier(workspace_dir)
    )

    if is_genmedia:
        resolved_bible, resolved_book_dir = _resolve_genmedia_bible_and_dir(
            visual_bible=visual_bible,
            visual_bible_path=visual_bible_path,
            book_dir=book_dir,
            workspace=workspace_dir,
        )
        resolved_vb_sha = resolved_bible.visual_bible_sha256 if resolved_bible is not None else ""
        resolved_sat_boost = (
            float(saturation_boost)
            if saturation_boost is not None
            else _resolve_project_saturation_boost(workspace_dir, theme=resolved_theme)
        )

    spec_hash = expected_asset_spec_hash(
        asset_dict,
        workspace=workspace_dir,
        symbol_palette=symbol_palette,
        templates_dir=t_dir,
        fonts_dir=f_dir,
        visual_bible_sha256=resolved_vb_sha if is_genmedia else None,
        saturation_boost=resolved_sat_boost if is_genmedia else None,
        assets_dir=assets_dir,
        scene_dir=assets_dir.parent,
        book_dir=resolved_book_dir,
        theme=resolved_theme,
    )
    sh = short_hash(spec_hash)

    versioned_png = (
        assets_dir / f"{asset_id}_{sh}_keyframe.png"
        if is_motion
        else assets_dir / f"{asset_id}_{sh}.png"
    )
    versioned_mp4 = assets_dir / f"{asset_id}_{sh}.mp4"
    versioned_anchors = assets_dir / f"{asset_id}_{sh}.anchors.json"
    versioned_qa = assets_dir / f"{asset_id}_{sh}.qa.json"

    stable_png = assets_dir / f"{asset_id}.png"
    stable_keyframe_png = assets_dir / f"{asset_id}_keyframe.png"
    stable_mp4 = assets_dir / f"{asset_id}.mp4"
    stable_anchors = assets_dir / f"{asset_id}.anchors.json"
    stable_qa = assets_dir / f"{asset_id}.qa.json"

    def _rel(p: Path) -> str:
        if workspace_dir is not None:
            try:
                logical = p.parent.resolve() / p.name
                return logical.relative_to(workspace_dir.resolve()).as_posix()
            except ValueError:
                pass
        return p.as_posix()

    # Fast cache hit check
    cache_files_present = (
        versioned_png.is_file()
        and versioned_anchors.is_file()
        and (not is_motion or (versioned_mp4.is_file() and versioned_mp4.stat().st_size > 0))
    )
    if not force and cache_files_present:
        with contextlib.suppress(OSError, ValueError, KeyError, RuntimeError):
            with Image.open(versioned_png) as im:
                im.verify()
            manifest = AssetAnchorsManifest.model_validate_json(
                versioned_anchors.read_text(encoding="utf-8")
            )
            missing_a = [a for a in expected_anchors if a not in manifest.anchors]
            missing_r = [r for r in expected_routes if r not in manifest.routes]
            cache_eligible = manifest.spec_hash == spec_hash and not missing_a and not missing_r

            if cache_eligible and is_genmedia:
                want_fallback = no_genmedia or (resolved_visual_tier == "deterministic_pro")
                if want_fallback and not manifest.fallback_used:
                    cache_eligible = False
                elif not want_fallback and manifest.fallback_used:
                    has_live_genmedia = (
                        genmedia_client is not None
                        or bool(os.environ.get("GEMINI_API_KEY", "").strip())
                    ) and (producer == "omni_video" or resolved_bible is not None)
                    if _should_bypass_fallback_cache(
                        qa_paths=(versioned_qa, stable_qa),
                        has_live_genmedia=has_live_genmedia,
                    ):
                        cache_eligible = False

            # Verify multi-layer files exist on disk for cached multi-layer GenMedia plates
            if cache_eligible and is_genmedia and manifest.layers:
                for lkey, lraw in manifest.layers.items():
                    v_layer = assets_dir / f"{asset_id}_{sh}_{lkey}.png"
                    s_layer = assets_dir / f"{asset_id}_{lkey}.png"
                    if v_layer.is_file():
                        if not s_layer.exists() or s_layer.resolve() != v_layer.resolve():
                            _atomic_link_or_copy(v_layer, s_layer)
                    else:
                        cand = (
                            (workspace_dir / lraw)
                            if (workspace_dir is not None and not Path(lraw).is_absolute())
                            else Path(lraw)
                        )
                        if not cand.is_file() and not s_layer.is_file():
                            cache_eligible = False
                            break

            if cache_eligible:
                if not stable_png.exists() or stable_png.resolve() != versioned_png.resolve():
                    _atomic_link_or_copy(versioned_png, stable_png)
                if is_motion:
                    if (
                        not stable_keyframe_png.exists()
                        or stable_keyframe_png.resolve() != versioned_png.resolve()
                    ):
                        _atomic_link_or_copy(versioned_png, stable_keyframe_png)
                    if not stable_mp4.exists() or stable_mp4.resolve() != versioned_mp4.resolve():
                        _atomic_link_or_copy(versioned_mp4, stable_mp4)
                if (
                    not stable_anchors.exists()
                    or stable_anchors.resolve() != versioned_anchors.resolve()
                ):
                    _atomic_link_or_copy(versioned_anchors, stable_anchors)
                qa_rel_cached: str | None = None
                if is_genmedia:
                    if versioned_qa.is_file():
                        if not stable_qa.exists() or stable_qa.resolve() != versioned_qa.resolve():
                            _atomic_link_or_copy(versioned_qa, stable_qa)
                        qa_rel_cached = _rel(stable_qa)
                    elif stable_qa.is_file():
                        qa_rel_cached = _rel(stable_qa)

                record = AssetCacheRecord(
                    asset_id=asset_id,
                    producer=producer,  # type: ignore[arg-type]
                    spec_hash=spec_hash,
                    png_path=_rel(stable_keyframe_png) if is_motion else _rel(stable_png),
                    anchors_path=_rel(stable_anchors),
                    png_sha256=file_sha256(versioned_png),
                    anchors_sha256=file_sha256(versioned_anchors),
                    status="done",
                    visual_bible_sha256=(
                        resolved_vb_sha if (is_genmedia and resolved_vb_sha) else None
                    ),
                    mp4_path=_rel(stable_mp4) if is_motion else None,
                    mp4_sha256=file_sha256(versioned_mp4) if is_motion else None,
                    layers=dict(manifest.layers),
                    layer_paths=list(manifest.layers.values()),
                    qa_json_path=qa_rel_cached,
                    fallback_used=manifest.fallback_used,
                )
                return record, manifest, True

    if producer == "html_card":
        if card_renderer is None:
            raise AssetRenderError("Internal error: card_renderer required for html_card producer.")
        raw_out = _render_html_card_asset(
            template_name=str(template or "comparison_card"),
            spec=spec_payload,
            width_px=width_px,
            dpr=dpr,
            out_png=versioned_png,
            expected_anchors=expected_anchors,
            renderer=card_renderer,
            templates_dir=t_dir,
            fonts_dir=f_dir,
            workspace_dir=workspace_dir,
            theme=resolved_theme,
        )
    elif producer == "html_motion":
        explicit_asset_w: int | None
        if is_pydantic_spec:
            explicit_asset_w = width_px if "width_px" in asset_spec.model_fields_set else None
        else:
            explicit_asset_w = (
                int(asset_dict["width_px"])
                if ("width_px" in asset_dict and asset_dict["width_px"] is not None)
                else None
            )
        temp_renderer: PlaywrightCardRenderer | None = None
        active_renderer: Any = card_renderer
        if active_renderer is None:
            temp_renderer = PlaywrightCardRenderer()
            active_renderer = temp_renderer
        try:
            raw_out = _render_html_motion_asset(
                template_name=str(template or "act_stinger"),
                spec=spec_payload,
                asset_width_px=explicit_asset_w,
                out_mp4=versioned_mp4,
                out_keyframe_png=versioned_png,
                expected_anchors=expected_anchors,
                renderer=active_renderer,
                templates_dir=t_dir,
                fonts_dir=f_dir,
                workspace_dir=workspace_dir,
                scene_dir=assets_dir.parent,
                data_ref=top_level_data_ref,
                allow_unbounded_duration=allow_unbounded_duration,
                theme=resolved_theme,
            )
        finally:
            if temp_renderer is not None:
                temp_renderer.close()
        raw_out["mp4_path"] = _rel(stable_mp4)
    elif producer == "normal_relight":
        explicit_relight_w: int | None
        if is_pydantic_spec:
            explicit_relight_w = width_px if "width_px" in asset_spec.model_fields_set else None
        else:
            explicit_relight_w = (
                int(asset_dict["width_px"])
                if ("width_px" in asset_dict and asset_dict["width_px"] is not None)
                else None
            )
        raw_out = _render_normal_relight_asset(
            asset_id=asset_id,
            spec=spec_payload,
            asset_width_px=explicit_relight_w,
            out_mp4=versioned_mp4,
            out_keyframe_png=versioned_png,
            expected_anchors=expected_anchors,
            assets_dir=assets_dir,
            workspace_dir=workspace_dir,
            scene_dir=assets_dir.parent,
            book_dir=resolved_book_dir,
            theme=resolved_theme,
        )
        raw_out["mp4_path"] = _rel(stable_mp4)
    elif producer == "omni_video":
        import genmedia_assets

        extra_omni_kwargs: dict[str, Any] = {}
        if qa_fn is not None:
            extra_omni_kwargs["qa_fn"] = qa_fn
        raw_out = genmedia_assets.render_omni_video_asset(
            asset_id=asset_id,
            spec=spec_payload,
            out_dir=assets_dir,
            visual_bible=resolved_bible,
            no_genmedia=no_genmedia,
            skip_vlm_qa=skip_vlm_qa,
            force=force,
            client=genmedia_client,
            book_dir=resolved_book_dir,
            workspace_dir=workspace_dir,
            spec_hash_short=sh,
            expected_anchors=expected_anchors,
            visual_tier=resolved_visual_tier,
            **extra_omni_kwargs,
        )
        if raw_out.get("ambient_wav_path"):
            omni_metrics = dict(raw_out.get("gate_b5_metrics") or {})
            omni_metrics["ambient_wav_path"] = raw_out["ambient_wav_path"]
            raw_out["gate_b5_metrics"] = omni_metrics
        raw_out["mp4_path"] = _rel(stable_mp4)
        if billing_out is not None and isinstance(raw_out.get("billing"), Mapping):
            _accumulate_genmedia_billing(billing_out, raw_out["billing"])
    elif producer == "d2_diagram":
        raw_out = _render_d2_diagram_asset(
            spec=spec_payload,
            dpr=dpr,
            out_png=versioned_png,
            templates_dir=t_dir,
            fonts_dir=f_dir,
            workspace_dir=workspace_dir,
            theme=resolved_theme,
        )
    elif producer == "mpl_chart":
        raw_out = _render_mpl_chart_asset(
            spec=spec_payload,
            width_px=width_px,
            dpr=dpr,
            out_png=versioned_png,
            templates_dir=t_dir,
            fonts_dir=f_dir,
            workspace_dir=workspace_dir,
            theme=resolved_theme,
        )
    elif is_genmedia:
        import genmedia_assets

        if precomputed_batch_result is not None and precomputed_batch_result[0]:
            batch_payloads, batch_tel = precomputed_batch_result
            raw_out = _finalize_batched_genmedia_asset(
                asset_id=asset_id,
                producer=producer,
                spec=spec_payload,
                raw_payloads=batch_payloads,
                batch_telemetry=batch_tel,
                out_dir=assets_dir,
                visual_bible=resolved_bible,
                saturation_boost=resolved_sat_boost,
                skip_vlm_qa=skip_vlm_qa,
                client=genmedia_client,
                book_dir=resolved_book_dir,
                workspace_dir=workspace_dir,
                spec_hash_short=sh,
                out_png=versioned_png,
                expected_anchors=expected_anchors,
                dpr=dpr,
                visual_tier=resolved_visual_tier,
                qa_fn=qa_fn,
            )
        else:
            extra_gm_kwargs: dict[str, Any] = {}
            if qa_fn is not None:
                extra_gm_kwargs["qa_fn"] = qa_fn
            raw_out = genmedia_assets.render_genmedia_asset(
                asset_id=asset_id,
                producer=producer,
                spec=spec_payload,
                out_dir=assets_dir,
                visual_bible=resolved_bible,
                saturation_boost=resolved_sat_boost,
                batch=batch,
                no_genmedia=no_genmedia,
                skip_vlm_qa=skip_vlm_qa,
                client=genmedia_client,
                book_dir=resolved_book_dir,
                workspace_dir=workspace_dir,
                spec_hash_short=sh,
                out_png=versioned_png,
                expected_anchors=expected_anchors,
                dpr=dpr,
                visual_tier=resolved_visual_tier,
                **extra_gm_kwargs,
            )
        if billing_out is not None and isinstance(raw_out.get("billing"), Mapping):
            _accumulate_genmedia_billing(billing_out, raw_out["billing"])
    else:
        raise AssetRenderError(f"Unsupported asset producer: {producer!r}")

    missing_anchors = [a for a in expected_anchors if a not in raw_out["anchors"]]
    missing_routes = [r for r in expected_routes if r not in raw_out["routes"]]
    qa_raw = raw_out.get("qa_checks") or {}
    manifest = AssetAnchorsManifest(
        schema_version="1.0",
        asset_id=asset_id,
        producer=producer,  # type: ignore[arg-type]
        spec_hash=spec_hash,
        canvas_px=CanvasPx(**raw_out["canvas_px"]),
        anchors={k: NormalizedBox(**v) for k, v in raw_out["anchors"].items()},
        routes={
            k: [(float(p[0]), float(p[1])) for p in pts] for k, pts in raw_out["routes"].items()
        },
        qa_checks=AssetQaChecks(
            overflow_x_px=int(qa_raw.get("overflow_x_px", 0)),
            overflow_y_px=int(qa_raw.get("overflow_y_px", 0)),
            missing_expected_anchors=missing_anchors,
            missing_expected_routes=missing_routes,
        ),
        layers=dict(raw_out.get("layers") or {}),
        mp4_path=raw_out.get("mp4_path"),
        duration_s=raw_out.get("duration_s"),
        frame_count=raw_out.get("frame_count"),
        fallback_used=bool(raw_out.get("fallback_used", False)),
        cohesion_score=raw_out.get("cohesion_score"),
        gate_b5_metrics=dict(raw_out.get("gate_b5_metrics") or {}),
    )

    if missing_anchors or missing_routes:
        raise MissingAnchorError(
            f"Asset {asset_id!r} missing required anchors/routes: "
            f"missing_anchors={missing_anchors} (available={sorted(manifest.anchors)}), "
            f"missing_routes={missing_routes} (available={sorted(manifest.routes)})."
        )

    save_json_atomic(versioned_anchors, manifest)
    if is_motion:
        if not stable_mp4.exists() or stable_mp4.resolve() != versioned_mp4.resolve():
            _atomic_link_or_copy(versioned_mp4, stable_mp4)
        if (
            not stable_keyframe_png.exists()
            or stable_keyframe_png.resolve() != versioned_png.resolve()
        ):
            _atomic_link_or_copy(versioned_png, stable_keyframe_png)
        if not stable_png.exists() or stable_png.resolve() != versioned_png.resolve():
            _atomic_link_or_copy(versioned_png, stable_png)
    else:
        if not stable_png.exists() or stable_png.resolve() != versioned_png.resolve():
            _atomic_link_or_copy(versioned_png, stable_png)
    if not stable_anchors.exists() or stable_anchors.resolve() != versioned_anchors.resolve():
        _atomic_link_or_copy(versioned_anchors, stable_anchors)

    record = AssetCacheRecord(
        asset_id=asset_id,
        producer=producer,  # type: ignore[arg-type]
        spec_hash=spec_hash,
        png_path=_rel(stable_keyframe_png) if is_motion else _rel(stable_png),
        anchors_path=_rel(stable_anchors),
        png_sha256=file_sha256(versioned_png),
        anchors_sha256=file_sha256(versioned_anchors),
        status="done",
        visual_bible_sha256=(resolved_vb_sha if (is_genmedia and resolved_vb_sha) else None),
        mp4_path=_rel(stable_mp4) if is_motion else None,
        mp4_sha256=file_sha256(versioned_mp4) if is_motion else None,
        layers=dict(raw_out.get("layers") or {}),
        layer_paths=list(raw_out.get("layer_paths") or []),
        qa_json_path=raw_out.get("qa_json_path"),
        fallback_used=bool(raw_out.get("fallback_used", False)),
    )
    return record, manifest, False


def _is_genmedia_asset_cached(
    asset_spec: Mapping[str, Any],
    *,
    assets_dir: Path,
    workspace_dir: Path,
    symbol_palette: Mapping[str, Any],
    visual_bible_sha256: str,
    saturation_boost: float,
    has_live_genmedia: bool,
) -> bool:
    """Fast cache-eligibility pre-check so cached plates are never resubmitted to Batch API."""
    asset_id = str(asset_spec["asset_id"])
    expected_anchors = list(asset_spec.get("expected_anchors") or [])
    expected_routes = list(asset_spec.get("expected_routes") or [])
    spec_hash = expected_asset_spec_hash(
        asset_spec,
        workspace=workspace_dir,
        symbol_palette=symbol_palette,
        visual_bible_sha256=visual_bible_sha256,
        saturation_boost=saturation_boost,
    )
    sh = short_hash(spec_hash)
    versioned_png = assets_dir / f"{asset_id}_{sh}.png"
    versioned_anchors = assets_dir / f"{asset_id}_{sh}.anchors.json"
    versioned_qa = assets_dir / f"{asset_id}_{sh}.qa.json"
    stable_qa = assets_dir / f"{asset_id}.qa.json"
    if not (versioned_png.is_file() and versioned_anchors.is_file()):
        return False
    with contextlib.suppress(OSError, ValueError, KeyError, RuntimeError):
        with Image.open(versioned_png) as im:
            im.verify()
        man = AssetAnchorsManifest.model_validate_json(
            versioned_anchors.read_text(encoding="utf-8")
        )
        if man.spec_hash != spec_hash:
            return False
        if any(a not in man.anchors for a in expected_anchors):
            return False
        if any(r not in man.routes for r in expected_routes):
            return False
        return not (
            man.fallback_used
            and _should_bypass_fallback_cache(
                qa_paths=(versioned_qa, stable_qa),
                has_live_genmedia=has_live_genmedia,
            )
        )
    return False


def _run_stateless_genmedia_batch_prepass(
    selected_scenes: list[dict[str, Any]],
    *,
    workspace: Path,
    symbol_palette: Mapping[str, Any],
    visual_bible: BookVisualBible,
    book_dir: Path | None,
    saturation_boost: float,
    force: bool,
    genmedia_client: Any | None,
) -> tuple[dict[tuple[str, str], tuple[list[bytes], Any]], dict[str, Any]]:
    """Group all pending single-layer stateless GenMedia plates into ONE generateContent Batch job."""
    import genmedia_assets

    pending_items: list[tuple[str, str, dict[str, Any]]] = []
    for sc in selected_scenes:
        scene_id = str(sc["scene_id"])
        assets_dir = workspace / "04_scenes" / scene_id / "assets"
        for asset_spec in sc.get("assets") or []:
            if not _is_stateless_batch_genmedia_eligible(asset_spec):
                continue
            if not force and _is_genmedia_asset_cached(
                asset_spec,
                assets_dir=assets_dir,
                workspace_dir=workspace,
                symbol_palette=symbol_palette,
                visual_bible_sha256=visual_bible.visual_bible_sha256,
                saturation_boost=saturation_boost,
                has_live_genmedia=True,
            ):
                continue
            pending_items.append((scene_id, str(asset_spec["asset_id"]), dict(asset_spec)))

    if not pending_items:
        return {}, {"submitted": False, "eligible_count": 0, "collected_count": 0}

    # Disambiguate keys only if two selected scenes share the exact same asset_id
    id_counts: dict[str, int] = {}
    for _, aid, _ in pending_items:
        id_counts[aid] = id_counts.get(aid, 0) + 1

    batch_requests: list[dict[str, Any]] = []
    key_to_pair: dict[str, tuple[str, str]] = {}
    for scene_id, asset_id, asset_spec in pending_items:
        producer = str(asset_spec["producer"])
        spec_payload = dict(asset_spec.get("spec") or {})
        is_emblem = producer == "icon_emblem"
        transparent_rgba = bool(spec_payload.get("transparent_rgba", is_emblem))
        aspect_ratio = str(spec_payload.get("aspect_ratio", "1:1" if is_emblem else "4:3"))
        image_size = str(spec_payload.get("image_size", "1K" if is_emblem else "2K"))
        custom_size = spec_payload.get("custom_size")
        thinking_level = str(
            spec_payload.get("thinking_level", genmedia_assets.DEFAULT_NB3_THINKING_LEVEL)
        )

        refs = genmedia_assets.load_reference_plate_images(
            visual_bible, book_dir=book_dir, spec=spec_payload
        )
        ref_roles = [(rid, role) for rid, role, _ in refs]
        ref_bytes = [raw for _, _, raw in refs]
        prompt_text = genmedia_assets.build_genmedia_prompt(
            spec=spec_payload,
            producer=producer,
            visual_bible=visual_bible,
            layers=1,
            transparent_rgba=transparent_rgba,
            ref_roles=ref_roles,
        )
        req_body = genmedia_assets.build_nb3_generate_content_request(
            prompt=prompt_text,
            ref_images_bytes=ref_bytes,
            transparent_rgba=transparent_rgba,
            aspect_ratio=aspect_ratio,
            image_size=image_size,
            custom_size=str(custom_size) if custom_size else None,
            thinking_level=thinking_level,  # type: ignore[arg-type]
        )
        batch_key = asset_id if id_counts[asset_id] == 1 else f"{scene_id}__{asset_id}"
        key_to_pair[batch_key] = (scene_id, asset_id)
        batch_requests.append({"key": batch_key, "request": req_body})

    active_client = (
        genmedia_client if genmedia_client is not None else genmedia_assets.make_genmedia_client()
    )
    model_id = visual_bible.model_id or genmedia_assets.GENMEDIA_MODEL
    try:
        batch_job = genmedia_assets.submit_nb3_batch_job(
            batch_requests,
            client=active_client,
            display_name=f"ctl-{workspace.name}-nb3",
            model_id=model_id,
        )
        collected_by_key = genmedia_assets.poll_and_collect_nb3_batch_job(
            batch_job,
            client=active_client,
            model_id=model_id,
        )
    except Exception as exc:  # noqa: BLE001  # Graceful fallback to Standard Interactions
        logger.warning(
            "Stateless NB3 generateContent Batch job failed (%s); falling back per-asset to Standard Interactions.",
            exc,
        )
        return {}, {
            "submitted": True,
            "eligible_count": len(batch_requests),
            "collected_count": 0,
            "error": str(exc),
        }

    results_by_pair: dict[tuple[str, str], tuple[list[bytes], Any]] = {}
    for b_key, val in collected_by_key.items():
        pair = key_to_pair.get(b_key)
        if pair is not None:
            results_by_pair[pair] = val

    return results_by_pair, {
        "submitted": True,
        "eligible_count": len(batch_requests),
        "collected_count": len(results_by_pair),
    }


def render_workspace_assets(
    workspace: Path,
    *,
    scenes_arg: str = "all",
    spec_file: Path | None = None,
    card_engine: str = "playwright",
    force: bool = False,
    update_project: bool = True,
    visual_tier: str | None = None,
    no_genmedia: bool = False,
    batch: bool = False,
    skip_vlm_qa: bool = False,
    visual_bible_path: Path | None = None,
    genmedia_client: Any | None = None,
    qa_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Compile assets for selected scenes, write ``asset_index.json`` & optionally merge ``project.json``."""
    storyboard_path = spec_file or (workspace / "02_pedagogy" / "director_storyboard.json")
    if not storyboard_path.is_file():
        raise FileNotFoundError(f"Storyboard / asset spec file not found: {storyboard_path}")

    sb = json.loads(storyboard_path.read_text(encoding="utf-8"))
    symbol_palette = sb.get("symbol_palette") or {}
    all_scenes = sb.get("scenes") or []

    if scenes_arg.strip().lower() == "all":
        selected_scenes = all_scenes
    else:
        wanted = {s.strip() for s in scenes_arg.split(",") if s.strip()}
        selected_scenes = [s for s in all_scenes if s.get("scene_id") in wanted]
        found_ids = {s.get("scene_id") for s in selected_scenes}
        missing = sorted(wanted - found_ids)
        if missing:
            raise ValueError(f"Requested scene(s) not found in storyboard: {missing}")

    renderer: CardRenderer | None = None
    needs_html = any(
        a.get("producer") in ("html_card", "html_motion")
        for sc in selected_scenes
        for a in (sc.get("assets") or [])
    )
    needs_motion = any(
        a.get("producer") == "html_motion"
        for sc in selected_scenes
        for a in (sc.get("assets") or [])
    )
    needs_genmedia = any(
        a.get("producer") in GENMEDIA_PRODUCERS
        for sc in selected_scenes
        for a in (sc.get("assets") or [])
    )
    if needs_html:
        if card_engine == "takumi" and not needs_motion:
            renderer = TakumiCardRenderer()
        else:
            renderer = PlaywrightCardRenderer()

    project_json = workspace / "project.json"
    manifest = load_project_manifest(project_json) if project_json.is_file() else None
    resolved_theme = _coerce_theme_dict(workspace_dir=workspace)
    effective_visual_tier = (
        visual_tier
        if visual_tier is not None
        else (manifest.config.visual_tier if manifest is not None else "editorial_standard")
    )
    effective_sat_boost = _resolve_project_saturation_boost(workspace, theme=resolved_theme)

    resolved_bible: BookVisualBible | None = None
    resolved_book_dir: Path | None = None
    if needs_genmedia:
        resolved_bible, resolved_book_dir = _resolve_genmedia_bible_and_dir(
            visual_bible_path=visual_bible_path,
            workspace=workspace,
        )

    # Stateless generateContent JSONL Batch pre-pass for pending single-layer GenMedia plates
    batch_results_by_pair: dict[tuple[str, str], tuple[list[bytes], Any]] = {}
    batch_info: dict[str, Any] | None = None
    can_run_stateless_batch = (
        batch
        and needs_genmedia
        and not no_genmedia
        and effective_visual_tier != "deterministic_pro"
        and resolved_bible is not None
        and (genmedia_client is not None or bool(os.environ.get("GEMINI_API_KEY", "").strip()))
    )
    if can_run_stateless_batch and resolved_bible is not None:
        batch_results_by_pair, batch_info = _run_stateless_genmedia_batch_prepass(
            selected_scenes,
            workspace=workspace,
            symbol_palette=symbol_palette,
            visual_bible=resolved_bible,
            book_dir=resolved_book_dir,
            saturation_boost=effective_sat_boost,
            force=force,
            genmedia_client=genmedia_client,
        )

    billing_totals: dict[str, Any] = {
        "genmedia_images_generated": 0,
        "genmedia_layers_billed": 0,
        "genmedia_vlm_qa_calls": 0,
        "decision_qa_calls": 0,
        "helium_qa_calls": 0,
        "nb3_thought_tokens": 0,
        "estimated_api_cost_usd": 0.0,
    }
    summary: dict[str, Any] = {
        "workspace": str(workspace),
        "visual_tier": "deterministic_pro" if no_genmedia else effective_visual_tier,
        "scenes": {},
    }
    if batch_info is not None:
        summary["genmedia_batch"] = batch_info

    try:
        for sc in selected_scenes:
            scene_id = str(sc["scene_id"])
            assets_dir = workspace / "04_scenes" / scene_id / "assets"
            assets_dir.mkdir(parents=True, exist_ok=True)

            scene_records: dict[str, AssetCacheRecord] = {}
            scene_stats: list[dict[str, Any]] = []
            for asset_spec in sc.get("assets") or []:
                aid_key = str(asset_spec.get("asset_id", ""))
                pre_batch = batch_results_by_pair.get((scene_id, aid_key))
                rec, _anc, cached = compile_asset(
                    asset_spec,
                    assets_dir=assets_dir,
                    workspace_dir=workspace,
                    symbol_palette=symbol_palette,
                    card_renderer=renderer,
                    force=force,
                    visual_bible=resolved_bible,
                    book_dir=resolved_book_dir,
                    saturation_boost=effective_sat_boost,
                    visual_tier=effective_visual_tier,
                    no_genmedia=no_genmedia,
                    batch=batch,
                    skip_vlm_qa=skip_vlm_qa,
                    genmedia_client=genmedia_client,
                    billing_out=billing_totals,
                    precomputed_batch_result=pre_batch,
                    qa_fn=qa_fn,
                    theme=resolved_theme,
                )
                scene_records[rec.asset_id] = rec
                stat: dict[str, Any] = {
                    "asset_id": rec.asset_id,
                    "producer": rec.producer,
                    "spec_hash": rec.spec_hash,
                    "cached": cached,
                    "png_path": rec.png_path,
                    "anchors_path": rec.anchors_path,
                }
                if rec.mp4_path:
                    stat["mp4_path"] = rec.mp4_path
                if rec.fallback_used:
                    stat["fallback_used"] = True
                if rec.layers:
                    stat["layers"] = dict(rec.layers)
                scene_stats.append(stat)

            bundle_hash = compute_assets_bundle_hash(
                {aid: rec.spec_hash for aid, rec in scene_records.items()}
            )
            index_payload = {
                "schema_version": "1.0",
                "scene_id": scene_id,
                "assets_bundle_hash": bundle_hash,
                "assets": {aid: rec.model_dump(mode="json") for aid, rec in scene_records.items()},
            }
            save_json_atomic(assets_dir / "asset_index.json", index_payload)
            summary["scenes"][scene_id] = {
                "assets_bundle_hash": bundle_hash,
                "count": len(scene_records),
                "assets": scene_stats,
            }

            if update_project and manifest is not None and scene_id in manifest.scenes:
                entry = manifest.scenes[scene_id]
                entry.assets = scene_records
                entry.assets_bundle_hash = bundle_hash
                if entry.status in ("pending", "stale", "audio_ready"):
                    entry.status = "assets_ready"
    finally:
        if renderer is not None:
            renderer.close()

    if needs_genmedia:
        summary["genmedia_telemetry"] = billing_totals

    if update_project and manifest is not None:
        if (
            billing_totals["genmedia_images_generated"] > 0
            or billing_totals["genmedia_layers_billed"] > 0
            or billing_totals["genmedia_vlm_qa_calls"] > 0
            or billing_totals.get("omni_videos_generated", 0) > 0
            or billing_totals["estimated_api_cost_usd"] > 0.0
        ):
            manifest.telemetry.genmedia_images_generated += int(
                billing_totals["genmedia_images_generated"]
            )
            manifest.telemetry.genmedia_layers_billed += int(
                billing_totals["genmedia_layers_billed"]
            )
            manifest.telemetry.genmedia_vlm_qa_calls += int(billing_totals["genmedia_vlm_qa_calls"])
            manifest.telemetry.decision_qa_calls += int(billing_totals.get("decision_qa_calls", 0))
            manifest.telemetry.helium_qa_calls += int(billing_totals.get("helium_qa_calls", 0))
            manifest.telemetry.nb3_thought_tokens += int(
                billing_totals.get("nb3_thought_tokens", 0)
            )
            added_cost = float(billing_totals["estimated_api_cost_usd"])
            manifest.telemetry.genmedia_estimated_usd = round(
                manifest.telemetry.genmedia_estimated_usd + added_cost, 6
            )
            manifest.telemetry.estimated_api_cost_usd = round(
                manifest.telemetry.estimated_api_cost_usd + added_cost, 6
            )
            if billing_totals.get("actual_api_cost_usd") is not None:
                prev_actual = float(manifest.telemetry.genmedia_actual_usd or 0.0)
                manifest.telemetry.genmedia_actual_usd = round(
                    prev_actual + float(billing_totals["actual_api_cost_usd"]), 6
                )
        manifest.updated_at = datetime.now(UTC)
        save_project_manifest(manifest, project_json)

    return summary


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="render_assets.py",
        description=(
            "Compile HTML/D2/Matplotlib/Motion/GenMedia lecture assets to PNG/MP4 + anchors.json."
        ),
    )
    parser.add_argument(
        "--workspace", type=Path, required=True, help="Chapter workspace directory."
    )
    parser.add_argument(
        "--scenes",
        default="all",
        help="Target scenes: 'all' or comma-separated scene IDs.",
    )
    parser.add_argument(
        "--spec-file",
        type=Path,
        default=None,
        help="Optional explicit storyboard / asset spec JSON path.",
    )
    parser.add_argument(
        "--card-engine",
        choices=("playwright", "takumi"),
        default="playwright",
        help="HTML card renderer backend (default: playwright).",
    )
    parser.add_argument(
        "--visual-tier",
        choices=("deterministic_pro", "editorial_standard"),
        default=None,
        help="Override project.json visual_tier for GenMedia compilation.",
    )
    parser.add_argument(
        "--no-genmedia",
        action="store_true",
        help=(
            "Force deterministic_pro fallback for editorial_plate/icon_emblem "
            "(html_motion still renders locally at $0)."
        ),
    )
    parser.add_argument(
        "--batch",
        action="store_true",
        help=(
            "Route stateless single-turn NB3 plates to generateContent JSONL Batch API (50%% off); "
            "multi-layer & chained edits stay Standard."
        ),
    )
    parser.add_argument(
        "--skip-vlm-qa",
        action="store_true",
        help="Skip Gate B.5 VLM QA calls (deterministic NumPy telemetry still runs).",
    )
    parser.add_argument(
        "--visual-bible",
        type=Path,
        default=None,
        help="Optional explicit path to visual_bible.json (auto-discovered if omitted).",
    )
    parser.add_argument("--force", action="store_true", help="Ignore SHA-256 cache and re-render.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print JSON summary.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        summary = render_workspace_assets(
            args.workspace.resolve(),
            scenes_arg=args.scenes,
            spec_file=args.spec_file.resolve() if args.spec_file else None,
            card_engine=args.card_engine,
            force=args.force,
            visual_tier=args.visual_tier,
            no_genmedia=args.no_genmedia,
            batch=args.batch,
            skip_vlm_qa=args.skip_vlm_qa,
            visual_bible_path=args.visual_bible.resolve() if args.visual_bible else None,
        )
    except (AssetRenderError, FileNotFoundError, ValueError) as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps({"ok": True, **summary}, indent=2))
    else:
        for sid, info in summary["scenes"].items():
            cached_n = sum(1 for a in info["assets"] if a["cached"])
            print(f"OK {sid}: {info['count']} asset(s) ({cached_n} cached)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
