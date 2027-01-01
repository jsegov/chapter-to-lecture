"""Bootstrap-safe stdlib helpers for V5 single-source design tokens and offline vendor pack.

Top-level imports are strictly Python standard library so this module can be safely imported
by ``doctor.py`` (``--preflight`` / ``--full``), ``lint_web_scene.py`` (``PostToolUse`` hook
under ``uv run --no-project``), ``render_assets.py``, and ``render_scene.py``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

REQUIRED_TOKEN_SECTIONS: tuple[str, ...] = (
    "schema_version",
    "surfaces",
    "palette",
    "typography",
    "safe_zones_1080p",
    "easings",
)

ALLOWED_VENDOR_LICENSES: frozenset[str] = frozenset({"MIT", "ISC"})
MAX_VENDOR_PACK_BYTES: int = 3 * 1024 * 1024  # 3.0 MiB hard ceiling
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

_SURFACE_CSS_VAR_MAP: tuple[tuple[str, str], ...] = (
    ("canvas_bg", "--ctl-bg-canvas"),
    ("obsidian_void", "--ctl-bg-void"),
    ("obsidian_edge", "--ctl-bg-edge"),
    ("obsidian_center", "--ctl-bg-center"),
    ("obsidian_dim_bg", "--ctl-bg-dim"),
    ("card_bg", "--ctl-card-bg"),
    ("card_bg_top", "--ctl-card-bg-top"),
    ("card_bg_bottom", "--ctl-card-bg-bottom"),
    ("card_bg_elevated", "--ctl-card-bg-elevated"),
    ("card_border", "--ctl-card-border"),
    ("dark_ink", "--ctl-dark-ink"),
    ("scrim_bg", "--ctl-scrim-bg"),
)


def _default_plugin_root() -> Path:
    for env_key in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            candidate = Path(env_val).expanduser().resolve()
            if candidate.is_dir():
                return candidate
    return Path(__file__).resolve().parents[3]


def resolve_skill_assets_dir(plugin_root: Path | None = None) -> Path:
    """Resolve ``<PLUGIN_ROOT>/skills/chapter-to-lecture/assets``."""
    root = plugin_root.expanduser().resolve() if plugin_root is not None else _default_plugin_root()
    return root / "skills" / "chapter-to-lecture" / "assets"


def resolve_tokens_path(plugin_root: Path | None = None) -> Path:
    """Resolve ``<PLUGIN_ROOT>/skills/chapter-to-lecture/assets/ctl_tokens.json``."""
    return resolve_skill_assets_dir(plugin_root) / "ctl_tokens.json"


def resolve_vendor_dir(plugin_root: Path | None = None) -> Path:
    """Resolve ``<PLUGIN_ROOT>/skills/chapter-to-lecture/assets/vendor``."""
    return resolve_skill_assets_dir(plugin_root) / "vendor"


def _file_hex_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def load_ctl_tokens(path: Path | None = None) -> dict[str, Any]:
    """Load and validate ``ctl_tokens.json`` as a plain Python dictionary."""
    tokens_path = path.expanduser().resolve() if path is not None else resolve_tokens_path()
    if not tokens_path.is_file():
        raise FileNotFoundError(f"ctl_tokens.json not found at {tokens_path}")
    data = json.loads(tokens_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"{tokens_path} root must be a JSON object")
    missing = [key for key in REQUIRED_TOKEN_SECTIONS if key not in data]
    if missing:
        raise ValueError(f"{tokens_path} missing required sections: {', '.join(missing)}")
    return data


def tokens_sha256(path: Path | None = None) -> str:
    """Return canonical ``sha256:<64hex>`` digest over ``ctl_tokens.json`` raw bytes."""
    tokens_path = path.expanduser().resolve() if path is not None else resolve_tokens_path()
    if not tokens_path.is_file():
        raise FileNotFoundError(f"ctl_tokens.json not found at {tokens_path}")
    return f"sha256:{_file_hex_sha256(tokens_path)}"


def all_token_hex_colors(tokens: Mapping[str, Any] | None = None) -> set[str]:
    """Return normalized uppercase ``#RRGGBB`` hex color set from surfaces & palette."""
    data = tokens if tokens is not None else load_ctl_tokens()
    colors: set[str] = set()
    for section in ("surfaces", "palette"):
        block = data.get(section)
        if isinstance(block, Mapping):
            for val in block.values():
                if isinstance(val, str) and _HEX_COLOR_RE.fullmatch(val.strip()):
                    colors.add(val.strip().upper())
    return colors


def _fmt_css_float(val: float) -> str:
    fval = float(val)
    if fval.is_integer():
        return str(int(fval))
    return f"{fval:g}"


def render_css_variables(tokens: Mapping[str, Any] | None = None) -> str:
    """Render deterministic ``:root { ... }`` CSS custom properties from ``ctl_tokens.json``."""
    data = tokens if tokens is not None else load_ctl_tokens()
    surfaces = data.get("surfaces")
    palette = data.get("palette")
    typography = data.get("typography")
    safe_zones = data.get("safe_zones_1080p")
    easings = data.get("easings")

    lines: list[str] = [
        "/* Auto-generated from skills/chapter-to-lecture/assets/ctl_tokens.json */",
        ":root {",
    ]

    if isinstance(surfaces, Mapping):
        mapped_surface_keys: set[str] = set()
        for key, css_var in _SURFACE_CSS_VAR_MAP:
            if key in surfaces:
                lines.append(f"  {css_var}: {surfaces[key]};")
                mapped_surface_keys.add(key)
        for key, val in surfaces.items():
            if key not in mapped_surface_keys:
                slug = str(key).lower().replace("_", "-")
                lines.append(f"  --ctl-{slug}: {val};")

    if isinstance(palette, Mapping):
        for key, val in palette.items():
            slug = str(key).lower().replace("_", "-")
            lines.append(f"  --ctl-{slug}: {val};")

    if isinstance(typography, Mapping):
        serif = typography.get("serif")
        sans = typography.get("sans")
        mono = typography.get("mono")
        if serif:
            lines.append(f"  --ctl-font-serif: '{serif}', serif;")
        if sans:
            lines.append(f"  --ctl-font-sans: '{sans}', sans-serif;")
        if mono:
            lines.append(f"  --ctl-font-mono: '{mono}', monospace;")
        if "min_body_px_1080p" in typography:
            lines.append(f"  --ctl-min-body-px: {int(typography['min_body_px_1080p'])}px;")
        if "min_mono_px_1080p" in typography:
            lines.append(f"  --ctl-min-mono-px: {int(typography['min_mono_px_1080p'])}px;")

    if isinstance(safe_zones, Mapping):
        safe_frame = safe_zones.get("safe_frame")
        if isinstance(safe_frame, Mapping):
            for axis in ("x", "y", "w", "h"):
                if axis in safe_frame:
                    lines.append(f"  --ctl-safe-{axis}: {int(safe_frame[axis])}px;")
        if "caption_safe_y_px" in safe_zones:
            lines.append(f"  --ctl-caption-safe-y: {int(safe_zones['caption_safe_y_px'])}px;")

    if isinstance(easings, Mapping):
        for name, bezier in easings.items():
            if isinstance(bezier, (list, tuple)) and len(bezier) == 4:
                slug = str(name).lower().replace("_", "-")
                coords = ", ".join(_fmt_css_float(float(v)) for v in bezier)
                lines.append(f"  --ctl-ease-{slug}: cubic-bezier({coords});")

    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def load_vendor_manifest(vendor_dir: Path | None = None) -> dict[str, Any]:
    """Load and validate ``assets/vendor/manifest.json``."""
    vdir = vendor_dir.expanduser().resolve() if vendor_dir is not None else resolve_vendor_dir()
    manifest_path = vdir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Vendor manifest not found at {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"{manifest_path} root must be a JSON object")
    if not isinstance(data.get("files"), list) or not isinstance(data.get("libraries"), list):
        raise TypeError(f"{manifest_path} must contain 'libraries' and 'files' lists")
    return data


def vendor_sha256(vendor_dir: Path | None = None) -> str:
    """Return deterministic ``sha256:<64hex>`` over ``manifest.json`` and every listed vendor file."""
    vdir = vendor_dir.expanduser().resolve() if vendor_dir is not None else resolve_vendor_dir()
    manifest = load_vendor_manifest(vdir)
    manifest_path = vdir / "manifest.json"

    entries: dict[str, str] = {"manifest.json": _file_hex_sha256(manifest_path)}
    for item in manifest["files"]:
        if not isinstance(item, Mapping) or "path" not in item:
            raise ValueError(f"Invalid vendor manifest file entry: {item!r}")
        rel_path = str(item["path"])
        target = (vdir / rel_path).resolve()
        if not target.is_relative_to(vdir):
            raise ValueError(f"Vendor manifest path escapes vendor directory: {rel_path!r}")
        if not target.is_file():
            raise FileNotFoundError(f"Missing vendored file listed in manifest: {target}")
        entries[rel_path] = _file_hex_sha256(target)

    canonical = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"sha256:{hashlib.sha256(canonical).hexdigest()}"


def web_kit_sha256(vendor_dir: Path | None = None) -> str:
    """Return canonical ``sha256:<64hex>`` over ``assets/vendor/ctl/web_lecture_kit.js``."""
    vdir = vendor_dir.expanduser().resolve() if vendor_dir is not None else resolve_vendor_dir()
    kit_path = vdir / "ctl" / "web_lecture_kit.js"
    if not kit_path.is_file():
        raise FileNotFoundError(f"web_lecture_kit.js not found at {kit_path}")
    return f"sha256:{_file_hex_sha256(kit_path)}"


def verify_vendor_manifest(
    vendor_dir: Path | None = None,
    *,
    max_total_bytes: int = MAX_VENDOR_PACK_BYTES,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify every file, SHA-256 digest, OSI license, LICENSE.txt, and total size cap.

    Returns ``(ok, issues, stats)``.
    """
    vdir = vendor_dir.expanduser().resolve() if vendor_dir is not None else resolve_vendor_dir()
    issues: list[str] = []
    stats: dict[str, Any] = {
        "vendor_dir": str(vdir),
        "library_count": 0,
        "file_count": 0,
        "total_bytes": 0,
    }

    manifest_path = vdir / "manifest.json"
    if not manifest_path.is_file():
        issues.append(f"missing vendor manifest at {manifest_path}")
        return False, issues, stats

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        issues.append(f"invalid vendor manifest.json ({exc})")
        return False, issues, stats

    if not isinstance(manifest, dict):
        issues.append("vendor manifest.json root must be a JSON object")
        return False, issues, stats

    libraries = manifest.get("libraries")
    files = manifest.get("files")
    if not isinstance(libraries, list) or not libraries:
        issues.append("vendor manifest.json missing non-empty 'libraries' list")
    if not isinstance(files, list) or not files:
        issues.append("vendor manifest.json missing non-empty 'files' list")
    if issues:
        return False, issues, stats

    assert isinstance(libraries, list) and isinstance(files, list)
    stats["library_count"] = len(libraries)

    seen_paths: set[str] = set()
    total_bytes = manifest_path.stat().st_size

    # Verify library-level metadata & LICENSE.txt presence
    for lib in libraries:
        if not isinstance(lib, Mapping):
            issues.append(f"invalid library entry in manifest.json: {lib!r}")
            continue
        lib_id = str(lib.get("id") or lib.get("package") or "unknown")
        if "gsap" in lib_id.lower() or "gsap" in str(lib.get("package", "")).lower():
            issues.append(f"forbidden non-OSI library detected: {lib_id}")
        lic = str(lib.get("license", ""))
        if lic not in ALLOWED_VENDOR_LICENSES:
            issues.append(
                f"vendor library {lib_id} license {lic!r} not in {sorted(ALLOWED_VENDOR_LICENSES)}"
            )
        lic_file = lib.get("license_file")
        if not isinstance(lic_file, str) or not lic_file:
            issues.append(f"vendor library {lib_id} missing 'license_file'")
        else:
            lic_path = (vdir / lic_file).resolve()
            if not lic_path.is_relative_to(vdir) or not lic_path.is_file():
                issues.append(f"missing vendor license file {lic_file}")
            elif lic_path.stat().st_size == 0:
                issues.append(f"empty vendor license file {lic_file}")

    # Verify every file entry's path, OSI license, size, and SHA-256 digest
    for entry in files:
        if not isinstance(entry, Mapping):
            issues.append(f"invalid file entry in manifest.json: {entry!r}")
            continue
        rel_path = str(entry.get("path", ""))
        if not rel_path:
            issues.append("vendor file entry missing 'path'")
            continue
        if "gsap" in rel_path.lower():
            issues.append(f"forbidden non-OSI vendor path: {rel_path}")
        if rel_path in seen_paths:
            issues.append(f"duplicate vendor manifest path: {rel_path}")
            continue
        seen_paths.add(rel_path)

        lic = str(entry.get("license", ""))
        if lic not in ALLOWED_VENDOR_LICENSES:
            issues.append(
                f"vendor file {rel_path} license {lic!r} not in {sorted(ALLOWED_VENDOR_LICENSES)}"
            )

        target = (vdir / rel_path).resolve()
        if not target.is_relative_to(vdir):
            issues.append(f"vendor file path escapes vendor root: {rel_path}")
            continue
        if not target.is_file():
            issues.append(f"missing vendor file {rel_path}")
            continue

        actual_bytes = target.stat().st_size
        if actual_bytes == 0:
            issues.append(f"empty vendor file {rel_path}")
            continue
        total_bytes += actual_bytes

        expected_bytes = entry.get("bytes")
        if not isinstance(expected_bytes, int) or expected_bytes != actual_bytes:
            issues.append(
                f"vendor file {rel_path} size {actual_bytes} != manifest {expected_bytes}"
            )

        expected_sha_raw = str(entry.get("sha256", "")).strip().lower()
        expected_sha = expected_sha_raw.removeprefix("sha256:")
        if not _HEX64_RE.fullmatch(expected_sha):
            issues.append(f"vendor file {rel_path} has malformed sha256 {expected_sha_raw!r}")
        else:
            actual_sha = _file_hex_sha256(target)
            if actual_sha != expected_sha:
                issues.append(
                    f"vendor file {rel_path} SHA-256 mismatch "
                    f"(actual={actual_sha[:12]}.. != expected={expected_sha[:12]}..)"
                )

    # Verify required first-party runtime is present in manifest
    if "ctl/web_lecture_kit.js" not in seen_paths:
        issues.append("vendor manifest missing ctl/web_lecture_kit.js")

    # Scan vendor directory on disk for untracked/forbidden files (e.g. gsap or non-.woff2 KaTeX fonts)
    if vdir.is_dir():
        for disk_file in sorted(vdir.rglob("*")):
            if not disk_file.is_file():
                continue
            rel_posix = disk_file.relative_to(vdir).as_posix()
            if rel_posix == "manifest.json":
                continue
            if "gsap" in rel_posix.lower():
                issues.append(f"forbidden GSAP file on disk: {rel_posix}")
            if rel_posix.startswith("katex/fonts/") and not rel_posix.endswith(".woff2"):
                issues.append(f"non-.woff2 KaTeX font bundled: {rel_posix}")
            if rel_posix not in seen_paths:
                issues.append(f"unlisted file in vendor directory: {rel_posix}")

    stats["file_count"] = len(seen_paths)
    stats["total_bytes"] = total_bytes
    if total_bytes > max_total_bytes:
        issues.append(
            f"vendor pack size {total_bytes} B ({total_bytes / (1024 * 1024):.2f} MiB) "
            f"exceeds cap {max_total_bytes} B"
        )

    return len(issues) == 0, issues, stats


__all__ = [
    "ALLOWED_VENDOR_LICENSES",
    "MAX_VENDOR_PACK_BYTES",
    "REQUIRED_TOKEN_SECTIONS",
    "all_token_hex_colors",
    "load_ctl_tokens",
    "load_vendor_manifest",
    "render_css_variables",
    "resolve_skill_assets_dir",
    "resolve_tokens_path",
    "resolve_vendor_dir",
    "tokens_sha256",
    "vendor_sha256",
    "verify_vendor_manifest",
    "web_kit_sha256",
]
