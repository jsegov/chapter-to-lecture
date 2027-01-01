#!/usr/bin/env python3
"""Bootstrap-safe environment diagnostics for the chapter-to-lecture Antigravity plugin.

Top-level imports are strictly Python standard library so `--preflight` can run via
`uv run --no-project` BEFORE `uv` attempts to build `pycairo` / `manimpango` or create
a virtual environment.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib
import importlib.metadata
import io
import json
import logging
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

try:
    import ctl_tokens
except ImportError:  # pragma: no cover - fallback when imported without scripts/ on sys.path
    _scripts_dir = str(Path(__file__).resolve().parent)
    if _scripts_dir not in sys.path:
        sys.path.insert(0, _scripts_dir)
    import ctl_tokens

CheckStatus = Literal["pass", "warn", "fail"]

REQUIRED_FONTS: tuple[str, ...] = (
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

REQUIRED_OFL_FILES: tuple[str, ...] = (
    "OFL-CMU.txt",
    "OFL-IBMPlex.txt",
    "OFL-Inter.txt",
    "OFL-JetBrainsMono.txt",
    "OFL-SourceSerif4.txt",
)

MAX_BUNDLED_FONT_BYTES: int = 2_000_000
_CJK_FONT_NAME_RE = re.compile(
    r"(?:cjk|sourcehan|notosans(?:sc|tc|jp|kr|hk)|notoserif(?:sc|tc|jp|kr|hk)|"
    r"wqy|simsun|simhei|msyh|pingfang|hiragino|meiryo|malgun)",
    re.IGNORECASE,
)
_ttf_has_fvar_table = ctl_tokens.ttf_has_fvar_table
_LEGACY_DARK_PREFIX: str = "obs" + "idian"

REQUIRED_THEME_MOODS: tuple[str, ...] = ("curiosity", "build", "derivation", "resolution")
REQUIRED_V4_BACKGROUNDS: tuple[str, ...] = tuple(
    f"{theme_id}_{mood}.png"
    for theme_id in ctl_tokens.VALID_THEME_IDS
    for mood in REQUIRED_THEME_MOODS
)
REQUIRED_V6_BACKGROUNDS: tuple[str, ...] = REQUIRED_V4_BACKGROUNDS
EXPECTED_V4_BG_DIMENSIONS: tuple[int, int] = (1920, 1080)
PNG_SIGNATURE: bytes = b"\x89PNG\r\n\x1a\n"

REQUIRED_V4_SFX: tuple[str, ...] = (
    "whoosh_in.wav",
    "whoosh_out.wav",
    "tick_soft.wav",
    "pop_reveal.wav",
    "bloom_formula.wav",
    "chime_ponder.wav",
    "thud_alert.wav",
    "lock_click.wav",
)
EXPECTED_V4_SFX_SAMPLE_RATE = 48_000
EXPECTED_V4_SFX_CHANNELS = 1
EXPECTED_V4_SFX_SAMPLE_WIDTH = 2  # 16-bit PCM
MAX_SFX_PACK_BYTES = 512 * 1024

CORE_V4_ICON_NAMES: tuple[str, ...] = (
    "users",
    "building-2",
    "scale",
    "shield-check",
    "bot",
    "alert-triangle",
    "file-check",
    "database",
    "book-open",
)
MIN_V4_ICON_COUNT = 90

REQUIRED_V4_MOTION_TEMPLATES: tuple[str, ...] = (
    "act_stinger.html",
    "animated_code_diff.html",
)

REQUIRED_V5_TOKEN_SECTIONS: tuple[str, ...] = (
    "schema_version",
    "surfaces",
    "palette",
    "typography",
    "safe_zones_1080p",
    "easings",
)
REQUIRED_V5_WEBSCENE_TEMPLATES: tuple[str, ...] = (
    "_base_web_scene.html",
    "world_3d_orbit.html",
    "data_morph_katex.html",
    "terminal_notebook_replay.html",
    "trace_stream_panel.html",
    "act_stinger_v2.html",
    "eval_harness_replay.html",
    "sim_playground_canvas.html",
    "world_map_flyin.html",
    "normal_relight_stage.html",
)
ALLOWED_V5_VENDOR_LICENSES: frozenset[str] = frozenset({"MIT", "ISC"})
MAX_V5_VENDOR_PACK_BYTES: int = 3 * 1024 * 1024
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

REQUIRED_FFMPEG_ENCODERS: tuple[str, ...] = ("libx264", "aac")
REQUIRED_FFMPEG_FILTERS: tuple[str, ...] = (
    "loudnorm",
    "sidechaincompress",
    "eq",
    "adelay",
    "acrossfade",
)
OPTIONAL_V4_FFMPEG_FILTERS: tuple[str, ...] = (
    "lutrgb",
    "gblur",
    "blend",
    "alphamerge",
    "overlay",
    "fade",
    "highpass",
    "equalizer",
)
OPTIONAL_V5_FFMPEG_FILTERS: tuple[str, ...] = ("lut3d", "atempo")

EXPECTED_MANIM_VERSION = "0.22.1"
MIN_D2_VERSION = (0, 12, 1)


@dataclass
class CheckResult:
    id: str
    status: CheckStatus
    detail: str
    remediation: str | None = None


def resolve_plugin_root(override: str | None = None) -> Path:
    """Resolve <PLUGIN_ROOT> from explicit flag, env, or script path."""
    if override:
        return Path(override).expanduser().resolve()
    for env_key in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            return Path(env_val).expanduser().resolve()
    return Path(__file__).resolve().parents[3]


def resolve_venv_path(system: str | None = None) -> Path:
    """Resolve the persistent uv venv path (outside <PLUGIN_ROOT>)."""
    env_venv = os.environ.get("UV_PROJECT_ENVIRONMENT", "").strip()
    if env_venv:
        return Path(env_venv).expanduser()
    sys_name = system or platform.system()
    if sys_name == "Windows":
        local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_app_data) / "chapter-to-lecture" / "venv"
    xdg_cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(xdg_cache) / "chapter-to-lecture" / "venv"


def _run_cmd(
    args: list[str],
    *,
    env: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _is_path_writable(target: Path) -> bool:
    if target.exists() and not target.is_dir():
        return False
    probe = target
    while not probe.exists():
        parent = probe.parent
        if parent == probe:
            return False
        probe = parent
    if not probe.is_dir():
        return False
    return os.access(probe, os.W_OK)


def _parse_semver(version_str: str) -> tuple[int, ...] | None:
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", version_str)
    if not match:
        return None
    parts = [int(match.group(1)), int(match.group(2))]
    if match.group(3) is not None:
        parts.append(int(match.group(3)))
    return tuple(parts)


def _detect_uv_version() -> tuple[str | None, str | None]:
    uv_bin = shutil.which("uv")
    if not uv_bin:
        return None, None
    proc = _run_cmd([uv_bin, "--version"])
    if proc is None or proc.returncode != 0:
        return uv_bin, None
    match = re.search(r"(\d+\.\d+\.\d+)", proc.stdout.strip())
    return uv_bin, (match.group(1) if match else proc.stdout.strip())


def check_platform_python_uv(
    *,
    system: str,
    arch: str,
    python_version_info: tuple[int, int, int],
    venv_path: Path,
) -> tuple[CheckResult, str | None]:
    uv_bin, uv_version = _detect_uv_version()
    py_str = f"{python_version_info[0]}.{python_version_info[1]}.{python_version_info[2]}"
    py_ok = (3, 11) <= (python_version_info[0], python_version_info[1]) < (3, 15)
    writable = _is_path_writable(venv_path)

    issues: list[str] = []
    remediations: list[str] = []

    if not uv_bin or not uv_version:
        issues.append("uv not found on PATH")
        if system == "Darwin":
            remediations.append(
                "brew install uv  # or: curl -LsSf https://astral.sh/uv/install.sh | sh"
            )
        elif system == "Windows":
            remediations.append("winget install astral-sh.uv")
        else:
            remediations.append("curl -LsSf https://astral.sh/uv/install.sh | sh")

    if not py_ok:
        issues.append(f"Python {py_str} outside required range >=3.11,<3.15")
        remediations.append("uv python install 3.12")

    if not writable:
        issues.append(f"UV_PROJECT_ENVIRONMENT parent not writable: {venv_path}")
        remediations.append(
            f"Set UV_PROJECT_ENVIRONMENT to a writable directory (currently {venv_path})"
        )

    if issues:
        return (
            CheckResult(
                id="platform_python_uv",
                status="fail",
                detail=f"{system}/{arch}, Python {py_str}, uv={uv_version or 'missing'}: "
                + "; ".join(issues),
                remediation=" && ".join(remediations),
            ),
            uv_version,
        )

    return (
        CheckResult(
            id="platform_python_uv",
            status="pass",
            detail=f"{system}/{arch}, Python {py_str}, uv {uv_version}, venv cache writable at {venv_path}",
            remediation=None,
        ),
        uv_version,
    )


def _ffmpeg_remediation(system: str) -> str:
    if system == "Darwin":
        return "brew install ffmpeg"
    if system == "Windows":
        return "winget install Gyan.FFmpeg"
    return "sudo apt-get update && sudo apt-get install -y ffmpeg"


def check_ffmpeg_toolchain(*, system: str) -> CheckResult:
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    if not ffmpeg_bin or not ffprobe_bin:
        missing = [
            name for name, path in (("ffmpeg", ffmpeg_bin), ("ffprobe", ffprobe_bin)) if not path
        ]
        return CheckResult(
            id="ffmpeg_toolchain",
            status="fail",
            detail=f"Missing required binary: {', '.join(missing)}",
            remediation=_ffmpeg_remediation(system),
        )

    ver_proc = _run_cmd([ffmpeg_bin, "-version"])
    ver_label = "unknown"
    if ver_proc and ver_proc.returncode == 0:
        first_line = ver_proc.stdout.splitlines()[0] if ver_proc.stdout else ""
        ver_match = re.search(r"ffmpeg version (\S+)", first_line)
        if ver_match:
            ver_label = ver_match.group(1)

    enc_proc = _run_cmd([ffmpeg_bin, "-hide_banner", "-encoders"])
    flt_proc = _run_cmd([ffmpeg_bin, "-hide_banner", "-filters"])
    if not enc_proc or enc_proc.returncode != 0 or not flt_proc or flt_proc.returncode != 0:
        return CheckResult(
            id="ffmpeg_toolchain",
            status="fail",
            detail="Failed to query ffmpeg encoders/filters",
            remediation=_ffmpeg_remediation(system),
        )

    enc_out = enc_proc.stdout
    flt_out = flt_proc.stdout

    missing_enc = [
        enc for enc in REQUIRED_FFMPEG_ENCODERS if not re.search(rf"\b{re.escape(enc)}\b", enc_out)
    ]
    missing_flt = [
        flt for flt in REQUIRED_FFMPEG_FILTERS if not re.search(rf"\b{re.escape(flt)}\b", flt_out)
    ]

    if missing_enc or missing_flt:
        parts: list[str] = []
        if missing_enc:
            parts.append(f"missing encoders: {', '.join(missing_enc)}")
        if missing_flt:
            parts.append(f"missing filters: {', '.join(missing_flt)}")
        return CheckResult(
            id="ffmpeg_toolchain",
            status="fail",
            detail=f"ffmpeg {ver_label} incomplete ({'; '.join(parts)})",
            remediation=_ffmpeg_remediation(system),
        )

    missing_v4_flt = [
        flt
        for flt in OPTIONAL_V4_FFMPEG_FILTERS
        if not re.search(rf"\b{re.escape(flt)}\b", flt_out)
    ]
    v4_note = (
        f"; optional V4 filters missing: {', '.join(missing_v4_flt)}"
        if missing_v4_flt
        else "; optional V4 postprod filters verified"
    )

    return CheckResult(
        id="ffmpeg_toolchain",
        status="pass",
        detail=(
            f"ffmpeg {ver_label} + ffprobe found; "
            f"{', '.join(REQUIRED_FFMPEG_ENCODERS)}, {', '.join(REQUIRED_FFMPEG_FILTERS)} verified"
            f"{v4_note}"
        ),
        remediation=None,
    )


def check_v4_postprod_filters(*, system: str) -> CheckResult:
    """Advisory (non-blocking) check for optional V4 FFmpeg post-production filters."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return CheckResult(
            id="v4_postprod_filters",
            status="warn",
            detail="ffmpeg not found; unable to verify optional V4 post-production filters",
            remediation=_ffmpeg_remediation(system),
        )

    flt_proc = _run_cmd([ffmpeg_bin, "-hide_banner", "-filters"])
    if not flt_proc or flt_proc.returncode != 0:
        return CheckResult(
            id="v4_postprod_filters",
            status="warn",
            detail="Failed to query ffmpeg filters for optional V4 post-production features",
            remediation=_ffmpeg_remediation(system),
        )

    flt_out = flt_proc.stdout
    missing_v4 = [
        flt
        for flt in OPTIONAL_V4_FFMPEG_FILTERS
        if not re.search(rf"\b{re.escape(flt)}\b", flt_out)
    ]
    if missing_v4:
        return CheckResult(
            id="v4_postprod_filters",
            status="warn",
            detail=(
                "Optional V4 FFmpeg post-production filters unavailable "
                f"(bloom/overlay/SFX EQ may be limited): {', '.join(missing_v4)}"
            ),
            remediation=_ffmpeg_remediation(system),
        )

    return CheckResult(
        id="v4_postprod_filters",
        status="pass",
        detail=(
            f"All {len(OPTIONAL_V4_FFMPEG_FILTERS)} optional V4 post-production filters verified "
            f"({', '.join(OPTIONAL_V4_FFMPEG_FILTERS)})"
        ),
        remediation=None,
    )


def check_v5_postprod_filters(*, system: str) -> CheckResult:
    """Advisory (non-blocking) check for optional V5 FFmpeg filters (``lut3d``, ``atempo``)."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return CheckResult(
            id="v5_postprod_filters",
            status="warn",
            detail="ffmpeg not found; unable to verify optional V5 filters (lut3d, atempo)",
            remediation=_ffmpeg_remediation(system),
        )

    flt_proc = _run_cmd([ffmpeg_bin, "-hide_banner", "-filters"])
    if not flt_proc or flt_proc.returncode != 0:
        return CheckResult(
            id="v5_postprod_filters",
            status="warn",
            detail="Failed to query ffmpeg filters for optional V5 support (lut3d, atempo)",
            remediation=_ffmpeg_remediation(system),
        )

    flt_out = flt_proc.stdout
    missing_v5 = [
        flt
        for flt in OPTIONAL_V5_FFMPEG_FILTERS
        if not re.search(rf"\b{re.escape(flt)}\b", flt_out)
    ]
    if missing_v5:
        notes: list[str] = []
        if "lut3d" in missing_v5:
            notes.append("Step-4 book_unifier.cube will fall back cleanly to lutrgb")
        if "atempo" in missing_v5:
            notes.append("MLA isochronic dubbing time-stretch in dub_lecture.py will be limited")
        note_str = f" ({'; '.join(notes)})" if notes else ""
        return CheckResult(
            id="v5_postprod_filters",
            status="warn",
            detail=f"Optional V5 FFmpeg filter(s) unavailable{note_str}: {', '.join(missing_v5)}",
            remediation=_ffmpeg_remediation(system),
        )

    return CheckResult(
        id="v5_postprod_filters",
        status="pass",
        detail=(
            f"All {len(OPTIONAL_V5_FFMPEG_FILTERS)} optional V5 post-production filters verified "
            f"({', '.join(OPTIONAL_V5_FFMPEG_FILTERS)})"
        ),
        remediation=None,
    )


def check_native_cairo_pango(*, system: str) -> CheckResult:
    if system == "Windows":
        return CheckResult(
            id="native_cairo_pango",
            status="pass",
            detail="Windows uses prebuilt pycairo and manimpango wheels; pkg-config not required",
            remediation=None,
        )

    pkg_config = shutil.which("pkg-config")
    env = os.environ.copy()
    if system == "Darwin":
        brew_pc_dirs = [
            "/opt/homebrew/lib/pkgconfig",
            "/usr/local/lib/pkgconfig",
            "/opt/homebrew/opt/cairo/lib/pkgconfig",
            "/usr/local/opt/cairo/lib/pkgconfig",
        ]
        existing = [d for d in brew_pc_dirs if Path(d).is_dir()]
        if existing:
            prev = env.get("PKG_CONFIG_PATH", "")
            env["PKG_CONFIG_PATH"] = ":".join([*([prev] if prev else []), *existing])
        remediation = "brew install cairo pkg-config ffmpeg"
        required_pkgs = ("cairo",)
    else:
        remediation = "sudo apt-get update && sudo apt-get install -y libcairo2-dev libpango1.0-dev pkg-config ffmpeg"
        required_pkgs = ("cairo", "pango", "pangocairo")

    if not pkg_config:
        return CheckResult(
            id="native_cairo_pango",
            status="fail",
            detail="pkg-config not found; native cairo/pango dev libraries cannot be verified",
            remediation=remediation,
        )

    missing_pkgs: list[str] = []
    versions: list[str] = []
    for pkg in required_pkgs:
        exists_proc = _run_cmd([pkg_config, "--exists", pkg], env=env)
        if not exists_proc or exists_proc.returncode != 0:
            missing_pkgs.append(pkg)
            continue
        ver_proc = _run_cmd([pkg_config, "--modversion", pkg], env=env)
        ver = ver_proc.stdout.strip() if ver_proc and ver_proc.returncode == 0 else "found"
        versions.append(f"{pkg} {ver}")

    if missing_pkgs:
        return CheckResult(
            id="native_cairo_pango",
            status="fail",
            detail=f"Missing pkg-config libraries: {', '.join(missing_pkgs)}",
            remediation=remediation,
        )

    return CheckResult(
        id="native_cairo_pango",
        status="pass",
        detail=f"pkg-config verified: {', '.join(versions)}",
        remediation=None,
    )


def _is_snap_browser_wrapper(path_str: str) -> bool:
    """Return True if path_str points to a Snap binary or Ubuntu Snap shell wrapper."""
    if "/snap/" in path_str:
        return True
    try:
        path = Path(path_str)
        real = str(path.resolve())
        if "/snap/" in real:
            return True
        if path.stat().st_size <= 8192:
            with path.open("rb") as fh:
                head = fh.read(8192)
            if head.startswith(b"#!"):
                text = head.decode("utf-8", errors="ignore").lower()
                if "/snap/" in text or re.search(r"\bsnap\b", text):
                    return True
    except OSError:
        pass
    return False


def _probe_system_browsers(system: str) -> tuple[str | None, bool]:
    """Return (browser_path, is_snap) for local Chrome/Edge/Chromium."""
    candidates: list[str] = []
    if system == "Darwin":
        candidates.extend(
            [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            ]
        )
        which_names = ("google-chrome", "chromium")
    elif system == "Windows":
        program_files = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        for base in program_files:
            if base:
                candidates.append(
                    str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
                )
                candidates.append(
                    str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
                )
        which_names = ("chrome", "msedge")
    else:
        which_names = (
            "google-chrome",
            "google-chrome-stable",
            "microsoft-edge",
            "chromium",
            "chromium-browser",
        )

    for path_str in candidates:
        if Path(path_str).is_file():
            return path_str, False

    snap_fallback: str | None = None
    for name in which_names:
        found = shutil.which(name)
        if not found:
            continue
        if _is_snap_browser_wrapper(found):
            snap_fallback = found
            continue
        return found, False

    if snap_fallback:
        return snap_fallback, True
    return None, False


def _probe_playwright_headless_shell(system: str) -> Path | None:
    search_roots: list[Path] = []
    env_pw = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if env_pw and env_pw != "0":
        search_roots.append(Path(env_pw).expanduser())
    if system == "Darwin":
        search_roots.append(Path.home() / "Library" / "Caches" / "ms-playwright")
    elif system == "Windows":
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        search_roots.append(Path(local_app) / "ms-playwright")
    else:
        search_roots.append(Path.home() / ".cache" / "ms-playwright")

    for root in search_roots:
        if not root.is_dir():
            continue
        for pattern in ("chromium_headless_shell-*", "chromium-*"):
            matches = sorted(root.glob(pattern))
            if matches:
                return matches[-1]
    return None


def _playwright_remediation(system: str, plugin_root: Path, venv_path: Path) -> str:
    if system == "Windows":
        cmd = (
            f'$env:UV_PROJECT_ENVIRONMENT="{venv_path}"; '
            f'uv run --project "{plugin_root}" playwright install chromium-headless-shell'
        )
    else:
        cmd = (
            f'UV_PROJECT_ENVIRONMENT="{venv_path}" '
            f'uv run --project "{plugin_root}" playwright install chromium-headless-shell'
        )
        if system == "Linux":
            cmd += (
                f' && UV_PROJECT_ENVIRONMENT="{venv_path}" '
                f'uv run --project "{plugin_root}" playwright install-deps chromium-headless-shell'
            )
    return cmd


def check_browser_playwright(
    *,
    system: str,
    mode: Literal["preflight", "full"],
    plugin_root: Path,
    venv_path: Path,
) -> CheckResult:
    remediation = _playwright_remediation(system, plugin_root, venv_path)

    if mode == "preflight":
        browser_path, is_snap = _probe_system_browsers(system)
        pw_cache = _probe_playwright_headless_shell(system)

        if browser_path and not is_snap:
            return CheckResult(
                id="browser_playwright",
                status="pass",
                detail=f"Local Chrome/Edge detected at {browser_path} (0 MB Playwright browser download)",
                remediation=None,
            )
        if pw_cache:
            note = f"Playwright browser cache found at {pw_cache}"
            if is_snap and browser_path:
                note = f"Snap Chromium ({browser_path}) is unreliable; using {note}"
            return CheckResult(
                id="browser_playwright",
                status="warn",
                detail=note,
                remediation=None,
            )
        if is_snap and browser_path:
            return CheckResult(
                id="browser_playwright",
                status="warn",
                detail=(
                    f"Only Snap Chromium detected at {browser_path}; Snap confinement can break "
                    "Playwright rendering — install Chrome or Playwright chromium-headless-shell"
                ),
                remediation=remediation,
            )
        return CheckResult(
            id="browser_playwright",
            status="fail",
            detail="No local Chrome/Edge binary or Playwright chromium-headless-shell cache detected",
            remediation=remediation,
        )

    # Full mode: actually launch headless browser via Playwright and verify getBoundingClientRect()
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        return CheckResult(
            id="browser_playwright",
            status="fail",
            detail=f"Unable to import playwright.sync_api: {exc}",
            remediation=f'UV_PROJECT_ENVIRONMENT="{venv_path}" uv sync --project "{plugin_root}"',
        )

    errors: dict[str, str] = {}
    try:
        with sync_playwright() as p:
            for label, kwargs in (
                ("chrome", {"channel": "chrome", "headless": True}),
                ("msedge", {"channel": "msedge", "headless": True}),
                ("chromium-headless-shell", {"headless": True}),
            ):
                try:
                    browser = p.chromium.launch(**kwargs)
                    try:
                        page = browser.new_page()
                        page.set_content(
                            "<div id='ctl-probe' style='width:120px;height:40px'>ok</div>"
                        )
                        rect = page.eval_on_selector(
                            "#ctl-probe",
                            "el => el.getBoundingClientRect().toJSON()",
                        )
                    finally:
                        browser.close()
                    if (
                        not isinstance(rect, dict)
                        or rect.get("width") != 120
                        or rect.get("height") != 40
                    ):
                        raise RuntimeError(f"Unexpected getBoundingClientRect() result: {rect!r}")
                    if label == "chrome":
                        return CheckResult(
                            id="browser_playwright",
                            status="pass",
                            detail='Playwright launched local Chrome (channel="chrome", 0 MB download) and verified getBoundingClientRect()',
                            remediation=None,
                        )
                    if label == "msedge":
                        return CheckResult(
                            id="browser_playwright",
                            status="pass",
                            detail='Playwright launched local Edge (channel="msedge", 0 MB download) and verified getBoundingClientRect()',
                            remediation=None,
                        )
                    prior_errs = "; ".join(f"{k}: {v}" for k, v in errors.items())
                    return CheckResult(
                        id="browser_playwright",
                        status="warn",
                        detail=(
                            f"Local Chrome/Edge unavailable ({prior_errs}); Playwright fell back to "
                            "chromium-headless-shell and verified getBoundingClientRect()"
                        ),
                        remediation=None,
                    )
                except Exception as exc:  # noqa: BLE001
                    msg = str(exc)
                    errors[label] = msg.splitlines()[0] if msg else type(exc).__name__
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        errors["playwright"] = msg.splitlines()[0] if msg else type(exc).__name__

    err_summary = "; ".join(f"{k}: {v}" for k, v in errors.items())
    return CheckResult(
        id="browser_playwright",
        status="fail",
        detail=f"Playwright browser launch failed ({err_summary})",
        remediation=remediation,
    )


def check_gemini_api_key(
    *,
    system: str,
    mode: Literal["preflight", "full"],
    allow_missing_api_key: bool = False,
) -> CheckResult:
    raw_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if raw_key:
        # Never expose raw key characters; report length only.
        return CheckResult(
            id="gemini_api_key",
            status="pass",
            detail=f"GEMINI_API_KEY is SET (len={len(raw_key)})",
            remediation=None,
        )

    export_cmd = (
        '$env:GEMINI_API_KEY="<your-paid-tier-key>"'
        if system == "Windows"
        else 'export GEMINI_API_KEY="<your-paid-tier-key>"'
    )
    status: CheckStatus = "warn" if (mode == "preflight" or allow_missing_api_key) else "fail"
    return CheckResult(
        id="gemini_api_key",
        status=status,
        detail=(
            "GEMINI_API_KEY is unset (blocks Stage 3 Voice Design/TTS/alignment/music; "
            "Stages 0-2 can still run because Stage 1 uses host native vision)"
        ),
        remediation=(
            "Set a Paid-tier Google AI Studio API key (no training on uploaded content, "
            f"required for gemini-3.8-flash-tts and Gemini Voice Design production volume): {export_cmd}"
        ),
    )


def check_bundled_fonts(*, plugin_root: Path) -> CheckResult:
    fonts_dir = plugin_root / "assets" / "fonts"
    required = (*REQUIRED_FONTS, *REQUIRED_OFL_FILES)
    missing_or_empty: list[str] = []
    for filename in required:
        path = fonts_dir / filename
        if not path.is_file() or path.stat().st_size == 0:
            missing_or_empty.append(filename)

    if missing_or_empty:
        return CheckResult(
            id="bundled_fonts",
            status="fail",
            detail=f"Missing or empty bundled font/license assets in {fonts_dir}: {', '.join(missing_or_empty)}",
            remediation="Reinstall the chapter-to-lecture plugin (`agy plugin install https://github.com/jsegov/chapter-to-lecture`) to restore assets/fonts/.",
        )

    fvar_fonts: list[str] = []
    invalid_sfnt: list[str] = []
    cjk_or_bloat: list[str] = []
    for ttf_path in sorted(fonts_dir.glob("*.ttf")):
        fsize = ttf_path.stat().st_size
        if fsize > MAX_BUNDLED_FONT_BYTES or _CJK_FONT_NAME_RE.search(ttf_path.name):
            cjk_or_bloat.append(f"{ttf_path.name} ({fsize / (1024 * 1024):.2f} MiB)")
        try:
            if ctl_tokens.ttf_has_fvar_table(ttf_path):
                fvar_fonts.append(ttf_path.name)
        except (OSError, ValueError) as exc:
            invalid_sfnt.append(f"{ttf_path.name} ({exc})")

    font_issues: list[str] = []
    if fvar_fonts:
        font_issues.append(f"variable font(s) with fvar table forbidden: {', '.join(fvar_fonts)}")
    if invalid_sfnt:
        font_issues.append(f"unreadable/invalid SFNT font(s): {', '.join(invalid_sfnt)}")
    if cjk_or_bloat:
        font_issues.append(
            f"forbidden CJK or oversized (>2MB) .ttf bloat: {', '.join(cjk_or_bloat)}"
        )

    if font_issues:
        return CheckResult(
            id="bundled_fonts",
            status="fail",
            detail=f"Bundled font validation failed in {fonts_dir}: " + "; ".join(font_issues),
            remediation=(
                "Replace variable font with static .ttf weights and remove any CJK .ttf binaries "
                "from assets/fonts/."
            ),
        )

    return CheckResult(
        id="bundled_fonts",
        status="pass",
        detail=(
            f"All {len(REQUIRED_FONTS)} static .ttf fonts (zero fvar, zero CJK bloat) and "
            f"{len(REQUIRED_OFL_FILES)} OFL-1.1 license files verified in {fonts_dir}"
        ),
        remediation=None,
    )


def _read_png_dimensions(path: Path) -> tuple[int, int] | str:
    """Validate PNG signature and IHDR chunk using stdlib struct; return (w, h) or error."""
    try:
        with path.open("rb") as fh:
            header = fh.read(24)
    except OSError as exc:
        return f"unreadable ({exc})"
    if len(header) < 24 or header[:8] != PNG_SIGNATURE or header[12:16] != b"IHDR":
        return "invalid PNG/IHDR header"
    width, height = struct.unpack(">II", header[16:24])
    return width, height


def check_bundled_v4_assets(*, plugin_root: Path) -> CheckResult:
    """Validate bundled themed backdrops, Lucide icons, micro-SFX WAVs, and motion templates (stdlib-only)."""
    issues: list[str] = []

    # 1. Themed ambient mood backdrops (12x 1920x1080 PNGs across 3 themes x 4 moods)
    bg_dir = plugin_root / "assets" / "backgrounds"
    expected_bgs = set(REQUIRED_V4_BACKGROUNDS)
    if bg_dir.is_dir():
        legacy_bgs = sorted(
            p.name
            for p in bg_dir.glob("*.png")
            if p.name.lower().startswith(f"{_LEGACY_DARK_PREFIX}_")
        )
        if legacy_bgs:
            issues.append(
                f"forbidden removed legacy dark-void backdrop(s) present: {', '.join(legacy_bgs)}"
            )
        unexpected_bgs = sorted(
            p.name
            for p in bg_dir.glob("*.png")
            if p.name not in expected_bgs
            and not p.name.lower().startswith(f"{_LEGACY_DARK_PREFIX}_")
        )
        if unexpected_bgs:
            issues.append(
                f"unexpected backdrop PNG(s) in assets/backgrounds: {', '.join(unexpected_bgs)}"
            )

    for filename in REQUIRED_V4_BACKGROUNDS:
        bg_path = bg_dir / filename
        if not bg_path.is_file():
            issues.append(f"missing backdrop {filename}")
            continue
        dims = _read_png_dimensions(bg_path)
        if isinstance(dims, str):
            issues.append(f"backdrop {filename}: {dims}")
        elif dims != EXPECTED_V4_BG_DIMENSIONS:
            issues.append(
                f"backdrop {filename}: {dims[0]}x{dims[1]} != "
                f"{EXPECTED_V4_BG_DIMENSIONS[0]}x{EXPECTED_V4_BG_DIMENSIONS[1]}"
            )

    # 2. Curated Lucide stroke icon pack + ISC license
    icons_dir = plugin_root / "assets" / "icons"
    license_path = icons_dir / "LICENSE-Lucide-ISC.txt"
    if not license_path.is_file() or license_path.stat().st_size == 0:
        issues.append("missing or empty assets/icons/LICENSE-Lucide-ISC.txt")
    else:
        try:
            lic_text = license_path.read_text(encoding="utf-8")
            if "ISC" not in lic_text:
                issues.append("assets/icons/LICENSE-Lucide-ISC.txt missing ISC notice")
        except OSError as exc:
            issues.append(f"assets/icons/LICENSE-Lucide-ISC.txt unreadable ({exc})")

    icon_count = 0
    icons_json_path = icons_dir / "lucide_paths.json"
    if not icons_json_path.is_file():
        issues.append("missing assets/icons/lucide_paths.json")
    else:
        try:
            icon_data = json.loads(icons_json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            issues.append(f"invalid assets/icons/lucide_paths.json ({exc})")
        else:
            if not isinstance(icon_data, dict):
                issues.append("assets/icons/lucide_paths.json root must be a JSON object")
            else:
                if icon_data.get("license") != "ISC":
                    issues.append(
                        f"assets/icons/lucide_paths.json license={icon_data.get('license')!r} != 'ISC'"
                    )
                icons_map = icon_data.get("icons")
                if not isinstance(icons_map, dict):
                    issues.append("assets/icons/lucide_paths.json missing 'icons' object")
                else:
                    icon_count = len(icons_map)
                    if icon_count < MIN_V4_ICON_COUNT:
                        issues.append(
                            f"assets/icons/lucide_paths.json has {icon_count} icons (< {MIN_V4_ICON_COUNT})"
                        )
                    missing_core: list[str] = []
                    for core_name in CORE_V4_ICON_NAMES:
                        entry = icons_map.get(core_name)
                        if not isinstance(entry, dict):
                            missing_core.append(core_name)
                            continue
                        primitives = entry.get("primitives")
                        paths = entry.get("paths")
                        has_geom = (isinstance(primitives, list) and len(primitives) > 0) or (
                            isinstance(paths, list) and len(paths) > 0
                        )
                        if not has_geom:
                            missing_core.append(core_name)
                    if missing_core:
                        issues.append(
                            f"lucide_paths.json missing core icons: {', '.join(missing_core)}"
                        )

    # 3. Bundled D-minor micro-SFX WAV pack (8x 48 kHz mono 16-bit PCM)
    sfx_dir = plugin_root / "assets" / "sfx"
    total_sfx_bytes = 0
    for filename in REQUIRED_V4_SFX:
        sfx_path = sfx_dir / filename
        if not sfx_path.is_file():
            issues.append(f"missing sfx {filename}")
            continue
        file_size = sfx_path.stat().st_size
        if file_size == 0:
            issues.append(f"empty sfx {filename}")
            continue
        total_sfx_bytes += file_size
        try:
            with wave.open(str(sfx_path), "rb") as wf:
                rate = wf.getframerate()
                channels = wf.getnchannels()
                sampwidth = wf.getsampwidth()
                nframes = wf.getnframes()
        except (wave.Error, EOFError, OSError) as exc:
            issues.append(f"invalid WAV {filename} ({exc})")
            continue
        wav_errs: list[str] = []
        if rate != EXPECTED_V4_SFX_SAMPLE_RATE:
            wav_errs.append(f"{rate}Hz != {EXPECTED_V4_SFX_SAMPLE_RATE}Hz")
        if channels != EXPECTED_V4_SFX_CHANNELS:
            wav_errs.append(f"{channels}ch != {EXPECTED_V4_SFX_CHANNELS}ch")
        if sampwidth != EXPECTED_V4_SFX_SAMPLE_WIDTH:
            wav_errs.append(f"{sampwidth * 8}-bit != {EXPECTED_V4_SFX_SAMPLE_WIDTH * 8}-bit")
        if nframes <= 0:
            wav_errs.append("0 frames")
        if wav_errs:
            issues.append(f"sfx {filename}: {', '.join(wav_errs)}")

    if total_sfx_bytes > MAX_SFX_PACK_BYTES:
        issues.append(f"SFX pack size {total_sfx_bytes} B exceeds {MAX_SFX_PACK_BYTES} B cap")

    # 4. Playwright deterministic motion templates (must expose __ctlSetTime)
    motion_dir = plugin_root / "skills" / "chapter-to-lecture" / "templates" / "motion"
    for filename in REQUIRED_V4_MOTION_TEMPLATES:
        tpl_path = motion_dir / filename
        if not tpl_path.is_file():
            issues.append(f"missing motion template {filename}")
            continue
        try:
            tpl_text = tpl_path.read_text(encoding="utf-8")
        except OSError as exc:
            issues.append(f"motion template {filename} unreadable ({exc})")
            continue
        if "__ctlSetTime" not in tpl_text:
            issues.append(f"motion template {filename} missing __ctlSetTime hook")

    if issues:
        return CheckResult(
            id="bundled_v4_assets",
            status="fail",
            detail="Bundled V4 asset verification failed: " + "; ".join(issues),
            remediation=(
                "Reinstall the chapter-to-lecture plugin or run "
                "`uv run python skills/chapter-to-lecture/scripts/build_tier1_assets.py` "
                "to restore bundled V4 assets."
            ),
        )

    return CheckResult(
        id="bundled_v4_assets",
        status="pass",
        detail=(
            f"Verified {len(REQUIRED_V4_BACKGROUNDS)} themed 1920x1080 backdrops (3 themes x 4 moods), "
            f"{icon_count} Lucide ISC icons + license, "
            f"{len(REQUIRED_V4_SFX)} 48kHz mono 16-bit SFX WAVs ({total_sfx_bytes / 1024:.1f} KB), "
            f"and {len(REQUIRED_V4_MOTION_TEMPLATES)} motion templates (__ctlSetTime)"
        ),
        remediation=None,
    )


def _file_sha256_hex(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def check_bundled_v5_webscene_assets(*, plugin_root: Path) -> CheckResult:
    """Validate bundled V6 tokens, pure-MIT/ISC vendor pack SHA-256, and WebScene templates (stdlib-only)."""
    issues: list[str] = []
    skill_dir = plugin_root / "skills" / "chapter-to-lecture"
    remediation = (
        "Reinstall the chapter-to-lecture plugin to restore "
        "skills/chapter-to-lecture/assets/{ctl_tokens.json,themes/,vendor/} and templates/web_scenes/."
    )

    # 1. Single-source V6 design tokens (ctl_tokens.json v2.0)
    tokens_path = skill_dir / "assets" / "ctl_tokens.json"
    if not tokens_path.is_file():
        issues.append("missing skills/chapter-to-lecture/assets/ctl_tokens.json")
    else:
        try:
            tokens_data = json.loads(tokens_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            issues.append(f"invalid ctl_tokens.json ({exc})")
        else:
            if not isinstance(tokens_data, dict):
                issues.append("ctl_tokens.json root must be a JSON object")
            else:
                missing_sections = [s for s in REQUIRED_V5_TOKEN_SECTIONS if s not in tokens_data]
                if missing_sections:
                    issues.append(
                        f"ctl_tokens.json missing sections: {', '.join(missing_sections)}"
                    )
                if tokens_data.get("schema_version") != "2.0":
                    issues.append(
                        f"ctl_tokens.json schema_version={tokens_data.get('schema_version')!r} != '2.0'"
                    )
                if tokens_data.get("theme_id") != ctl_tokens.DEFAULT_THEME_ID:
                    issues.append(
                        f"ctl_tokens.json theme_id={tokens_data.get('theme_id')!r} != {ctl_tokens.DEFAULT_THEME_ID!r}"
                    )
                if tokens_data.get("polarity") != "dark_matte":
                    issues.append(
                        f"ctl_tokens.json polarity={tokens_data.get('polarity')!r} != 'dark_matte'"
                    )
                surfaces = tokens_data.get("surfaces")
                if not isinstance(surfaces, dict):
                    issues.append("ctl_tokens.json missing surfaces object")
                else:
                    if str(surfaces.get("canvas_bg", "")).upper() != "#19231F":
                        issues.append(
                            f"ctl_tokens.json surfaces.canvas_bg={surfaces.get('canvas_bg')!r} != '#19231F'"
                        )
                    legacy_keys = [k for k in surfaces if _LEGACY_DARK_PREFIX in str(k).lower()]
                    if legacy_keys:
                        issues.append(
                            f"ctl_tokens.json surfaces contains removed legacy key(s): {', '.join(sorted(legacy_keys))}"
                        )
                for sec_name in ("surfaces", "palette", "accents", "syntax"):
                    block = tokens_data.get(sec_name)
                    if isinstance(block, dict):
                        for k, val in block.items():
                            if (
                                isinstance(val, str)
                                and val.strip().upper() in ctl_tokens.BANNED_OBSIDIAN_HEXES
                            ):
                                issues.append(
                                    f"ctl_tokens.json {sec_name}.{k} uses banned legacy hex {val!r}"
                                )
                safe_zones = tokens_data.get("safe_zones_1080p")
                if not isinstance(safe_zones, dict):
                    issues.append("ctl_tokens.json missing safe_zones_1080p object")
                else:
                    if safe_zones.get("caption_safe_y_px") != 925:
                        issues.append(
                            f"ctl_tokens.json caption_safe_y_px={safe_zones.get('caption_safe_y_px')!r} != 925"
                        )
                    if safe_zones.get("safe_frame") != {"x": 69, "y": 61, "w": 1782, "h": 864}:
                        issues.append(
                            f"ctl_tokens.json safe_frame={safe_zones.get('safe_frame')!r} != expected 1080p box"
                        )

    # 2. Pure-MIT/ISC offline vendor pack + SHA-256 manifest + LICENSE.txt + web_lecture_kit.js
    vendor_dir = skill_dir / "assets" / "vendor"
    manifest_path = vendor_dir / "manifest.json"
    vendor_file_count = 0
    total_vendor_bytes = 0
    if not manifest_path.is_file():
        issues.append("missing skills/chapter-to-lecture/assets/vendor/manifest.json")
    else:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            issues.append(f"invalid vendor/manifest.json ({exc})")
        else:
            if not isinstance(manifest, dict):
                issues.append("vendor/manifest.json root must be a JSON object")
            else:
                libraries = manifest.get("libraries")
                files = manifest.get("files")
                if not isinstance(libraries, list) or not libraries:
                    issues.append("vendor/manifest.json missing non-empty 'libraries' list")
                if not isinstance(files, list) or not files:
                    issues.append("vendor/manifest.json missing non-empty 'files' list")

                resolved_vendor = vendor_dir.resolve()
                total_vendor_bytes = manifest_path.stat().st_size

                if isinstance(libraries, list):
                    for lib in libraries:
                        if not isinstance(lib, dict):
                            issues.append(f"invalid library entry in vendor/manifest.json: {lib!r}")
                            continue
                        lib_id = str(lib.get("id") or lib.get("package") or "unknown")
                        if (
                            "gsap" in lib_id.lower()
                            or "gsap" in str(lib.get("package", "")).lower()
                        ):
                            issues.append(f"forbidden non-OSI vendor library: {lib_id}")
                        lic = str(lib.get("license", ""))
                        if lic not in ALLOWED_V5_VENDOR_LICENSES:
                            issues.append(
                                f"vendor library {lib_id} license {lic!r} not in {sorted(ALLOWED_V5_VENDOR_LICENSES)}"
                            )
                        lic_file = lib.get("license_file")
                        if not isinstance(lic_file, str) or not lic_file:
                            issues.append(f"vendor library {lib_id} missing license_file")
                        else:
                            lic_path = (vendor_dir / lic_file).resolve()
                            if (
                                not lic_path.is_relative_to(resolved_vendor)
                                or not lic_path.is_file()
                            ):
                                issues.append(f"missing vendor license file {lic_file}")
                            elif lic_path.stat().st_size == 0:
                                issues.append(f"empty vendor license file {lic_file}")

                seen_paths: set[str] = set()
                if isinstance(files, list):
                    for entry in files:
                        if not isinstance(entry, dict):
                            issues.append(f"invalid file entry in vendor/manifest.json: {entry!r}")
                            continue
                        rel_path = str(entry.get("path", ""))
                        if not rel_path:
                            issues.append("vendor/manifest.json file entry missing 'path'")
                            continue
                        if "gsap" in rel_path.lower():
                            issues.append(f"forbidden GSAP vendor path: {rel_path}")
                        if rel_path in seen_paths:
                            issues.append(f"duplicate vendor/manifest.json path: {rel_path}")
                            continue
                        seen_paths.add(rel_path)

                        lic = str(entry.get("license", ""))
                        if lic not in ALLOWED_V5_VENDOR_LICENSES:
                            issues.append(
                                f"vendor file {rel_path} license {lic!r} not in {sorted(ALLOWED_V5_VENDOR_LICENSES)}"
                            )

                        target = (vendor_dir / rel_path).resolve()
                        if not target.is_relative_to(resolved_vendor):
                            issues.append(f"vendor file path escapes vendor root: {rel_path}")
                            continue
                        if not target.is_file():
                            issues.append(f"missing vendor file {rel_path}")
                            continue
                        actual_size = target.stat().st_size
                        if actual_size == 0:
                            issues.append(f"empty vendor file {rel_path}")
                            continue
                        total_vendor_bytes += actual_size

                        expected_size = entry.get("bytes")
                        if not isinstance(expected_size, int) or expected_size != actual_size:
                            issues.append(
                                f"vendor file {rel_path} size {actual_size} != manifest {expected_size}"
                            )

                        expected_sha = (
                            str(entry.get("sha256", "")).strip().lower().removeprefix("sha256:")
                        )
                        if not _HEX64_RE.fullmatch(expected_sha):
                            issues.append(f"vendor file {rel_path} has invalid sha256")
                        else:
                            actual_sha = _file_sha256_hex(target)
                            if actual_sha != expected_sha:
                                issues.append(
                                    f"vendor file {rel_path} SHA-256 mismatch "
                                    f"({actual_sha[:12]}.. != {expected_sha[:12]}..)"
                                )

                vendor_file_count = len(seen_paths)
                if "ctl/web_lecture_kit.js" not in seen_paths:
                    issues.append("vendor/manifest.json missing ctl/web_lecture_kit.js")
                else:
                    kit_path = vendor_dir / "ctl" / "web_lecture_kit.js"
                    if kit_path.is_file():
                        try:
                            kit_text = kit_path.read_text(encoding="utf-8")
                        except OSError as exc:
                            issues.append(f"ctl/web_lecture_kit.js unreadable ({exc})")
                        else:
                            if (
                                "__ctlCollectSfx" not in kit_text
                                or "__ctlBeatOffsets" not in kit_text
                            ):
                                issues.append(
                                    "ctl/web_lecture_kit.js missing __ctlCollectSfx/__ctlBeatOffsets hooks"
                                )

                if vendor_dir.is_dir():
                    for disk_file in sorted(vendor_dir.rglob("*")):
                        if not disk_file.is_file():
                            continue
                        rel_posix = disk_file.relative_to(vendor_dir).as_posix()
                        if rel_posix == "manifest.json":
                            continue
                        if "gsap" in rel_posix.lower():
                            issues.append(f"forbidden GSAP file on disk: {rel_posix}")
                        if rel_posix.startswith("katex/fonts/") and not rel_posix.endswith(
                            ".woff2"
                        ):
                            issues.append(f"non-.woff2 KaTeX font bundled: {rel_posix}")
                        if rel_posix not in seen_paths:
                            issues.append(f"unlisted file in vendor directory: {rel_posix}")

                if total_vendor_bytes > MAX_V5_VENDOR_PACK_BYTES:
                    issues.append(
                        f"vendor pack size {total_vendor_bytes} B exceeds "
                        f"{MAX_V5_VENDOR_PACK_BYTES} B (3.0 MiB) cap"
                    )

    # 3. Tier-A WebScene templates (skills/chapter-to-lecture/templates/web_scenes/*.html)
    web_scenes_dir = skill_dir / "templates" / "web_scenes"
    web_scenes_dir_present = web_scenes_dir.is_dir()
    if web_scenes_dir_present:
        for filename in REQUIRED_V5_WEBSCENE_TEMPLATES:
            tpl_path = web_scenes_dir / filename
            if not tpl_path.is_file():
                issues.append(f"missing web_scenes template {filename}")
                continue
            try:
                tpl_text = tpl_path.read_text(encoding="utf-8")
            except OSError as exc:
                issues.append(f"web_scenes template {filename} unreadable ({exc})")
                continue
            if not tpl_text.strip():
                issues.append(f"empty web_scenes template {filename}")
                continue
            if filename == "_base_web_scene.html":
                if "__ctlSetTime" not in tpl_text and "web_lecture_kit.js" not in tpl_text:
                    issues.append(
                        "web_scenes/_base_web_scene.html missing __ctlSetTime or web_lecture_kit.js"
                    )
            elif "__ctlSetTime" not in tpl_text and "_base_web_scene.html" not in tpl_text:
                issues.append(
                    f"web_scenes/{filename} missing __ctlSetTime hook or _base_web_scene.html extends"
                )

    if issues:
        return CheckResult(
            id="bundled_v5_webscene_assets",
            status="fail",
            detail="Bundled V5 WebScene asset verification failed: " + "; ".join(issues),
            remediation=remediation,
        )

    if not web_scenes_dir_present:
        return CheckResult(
            id="bundled_v5_webscene_assets",
            status="warn",
            detail=(
                f"Verified ctl_tokens.json, {vendor_file_count} MIT/ISC vendor files "
                f"({total_vendor_bytes / (1024 * 1024):.2f} MiB, SHA-256 OK), and web_lecture_kit.js; "
                f"templates/web_scenes/ directory not yet present "
                f"(0/{len(REQUIRED_V5_WEBSCENE_TEMPLATES)} templates)"
            ),
            remediation=remediation,
        )

    return CheckResult(
        id="bundled_v5_webscene_assets",
        status="pass",
        detail=(
            f"Verified ctl_tokens.json v2.0, {vendor_file_count} MIT/ISC vendor files "
            f"({total_vendor_bytes / (1024 * 1024):.2f} MiB, SHA-256 OK), "
            f"web_lecture_kit.js, and {len(REQUIRED_V5_WEBSCENE_TEMPLATES)} web_scenes templates"
        ),
        remediation=None,
    )


def check_bundled_v6_themes(*, plugin_root: Path) -> CheckResult:
    """Validate all 3 bundled V6 ThemeManifest JSONs, WCAG+APCA photometry & ctl_tokens.json v2.0 parity."""
    issues: list[str] = []
    skill_assets = plugin_root / "skills" / "chapter-to-lecture" / "assets"
    themes_dir = skill_assets / "themes"
    remediation = (
        "Restore skills/chapter-to-lecture/assets/themes/{warm_chalkboard,engineering_vellum,"
        "editorial_broadsheet}.json and ctl_tokens.json v2.0 (with zero legacy dark-void presets)."
    )

    if not themes_dir.is_dir():
        return CheckResult(
            id="bundled_v6_themes",
            status="fail",
            detail=f"Missing V6 themes directory: {themes_dir}",
            remediation=remediation,
        )

    expected_files = {f"{tid}.json" for tid in ctl_tokens.VALID_THEME_IDS}
    for json_path in sorted(themes_dir.glob("*.json")):
        if json_path.stem.lower() in ctl_tokens.REMOVED_LEGACY_PRESETS or (
            _LEGACY_DARK_PREFIX in json_path.name.lower()
        ):
            issues.append(f"forbidden removed legacy theme manifest present: {json_path.name}")
        elif json_path.name not in expected_files:
            issues.append(f"unexpected theme manifest in themes/: {json_path.name}")

    loaded_themes: dict[str, dict[str, object]] = {}
    for tid in ctl_tokens.VALID_THEME_IDS:
        tpath = themes_dir / f"{tid}.json"
        if not tpath.is_file():
            issues.append(f"missing theme manifest {tpath.name}")
            continue
        try:
            data = json.loads(tpath.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            issues.append(f"invalid {tpath.name} ({exc})")
            continue
        if not isinstance(data, dict):
            issues.append(f"{tpath.name} root must be a JSON object")
            continue
        if data.get("theme_id") != tid:
            issues.append(f"{tpath.name} theme_id={data.get('theme_id')!r} != {tid!r}")
        if data.get("schema_version") != "2.0":
            issues.append(f"{tpath.name} schema_version={data.get('schema_version')!r} != '2.0'")
        photometry_errs = ctl_tokens.validate_theme_photometry(data)
        for err in photometry_errs:
            issues.append(f"{tid}: {err}")
        loaded_themes[tid] = data

    # Verify ctl_tokens.json v2.0 matches compiled default theme (warm_chalkboard)
    tokens_path = skill_assets / "ctl_tokens.json"
    default_theme = loaded_themes.get(ctl_tokens.DEFAULT_THEME_ID)
    if default_theme is not None and tokens_path.is_file():
        try:
            tokens_data = json.loads(tokens_path.read_text(encoding="utf-8"))
            expected_compiled = ctl_tokens.compile_tokens_dict(default_theme)
        except (OSError, json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
            issues.append(
                f"failed to compare ctl_tokens.json against {ctl_tokens.DEFAULT_THEME_ID}: {exc}"
            )
        else:
            if tokens_data != expected_compiled:
                mismatched_keys = sorted(
                    k
                    for k in set(tokens_data) | set(expected_compiled)
                    if tokens_data.get(k) != expected_compiled.get(k)
                )
                issues.append(
                    f"ctl_tokens.json v2.0 out of sync with {ctl_tokens.DEFAULT_THEME_ID}.json "
                    f"(diff keys: {', '.join(mismatched_keys)})"
                )
    elif not tokens_path.is_file():
        issues.append("missing ctl_tokens.json for v2.0 parity check")

    if issues:
        return CheckResult(
            id="bundled_v6_themes",
            status="fail",
            detail="Bundled V6 theme validation failed: " + "; ".join(issues),
            remediation=remediation,
        )

    return CheckResult(
        id="bundled_v6_themes",
        status="pass",
        detail=(
            f"All {len(ctl_tokens.VALID_THEME_IDS)} V6 themes "
            f"({', '.join(ctl_tokens.VALID_THEME_IDS)}) passed WCAG+APCA+CIELAB photometry, "
            "bloom-off & zero-legacy-preset gates, and ctl_tokens.json v2.0 parity"
        ),
        remediation=None,
    )


def check_tex_free_info() -> CheckResult:
    latex_bin = shutil.which("latex")
    if latex_bin:
        return CheckResult(
            id="tex_free_info",
            status="pass",
            detail=f"TeX-free MathTypst mode active; TeX Live NOT required (optional latex escape hatch available at {latex_bin})",
            remediation=None,
        )
    return CheckResult(
        id="tex_free_info",
        status="pass",
        detail="TeX-free MathTypst mode active; TeX Live NOT required",
        remediation=None,
    )


def _find_d2_binary() -> str | None:
    venv_d2 = Path(sys.executable).resolve().parent / (
        "d2.exe" if platform.system() == "Windows" else "d2"
    )
    if venv_d2.is_file():
        return str(venv_d2)
    return shutil.which("d2")


def check_python_runtime_smoke(*, plugin_root: Path, venv_path: Path) -> CheckResult:
    remediation = f'UV_PROJECT_ENVIRONMENT="{venv_path}" uv sync --project "{plugin_root}"'
    failures: list[str] = []
    verified: list[str] = []

    required_modules = (
        "manim",
        "typst",
        "tex2typst",
        "d2lang",
        "matplotlib",
        "seaborn",
        "playwright",
        "jinja2",
        "google.genai",
        "pydantic",
        "pypdfium2",
        "PIL",
        "pygments",
    )

    loaded: dict[str, object] = {}
    # Silence any noisy import-time stdout banners (e.g., Manim/Matplotlib font init)
    # so `--json` stdout stays strictly valid JSON.
    prev_level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            for mod_name in required_modules:
                try:
                    loaded[mod_name] = importlib.import_module(mod_name)
                except Exception as exc:  # noqa: BLE001
                    failures.append(f"import {mod_name}: {exc}")
    finally:
        logging.disable(prev_level)

    if "manim" in loaded:
        manim_ver = getattr(loaded["manim"], "__version__", "unknown")
        if manim_ver != EXPECTED_MANIM_VERSION:
            failures.append(f"manim version {manim_ver!r} != expected {EXPECTED_MANIM_VERSION!r}")
        else:
            verified.append(f"manim {manim_ver}")

    if "pydantic" in loaded:
        pyd_ver = getattr(loaded["pydantic"], "__version__", "0")
        parsed = _parse_semver(str(pyd_ver))
        if not parsed or parsed[0] < 2:
            failures.append(f"pydantic version {pyd_ver!r} < 2.0")
        else:
            verified.append(f"pydantic {pyd_ver}")

    if "typst" in loaded:
        try:
            svg_bytes = loaded["typst"].compile(b"$kappa = (P_o - P_e)/(1 - P_e)$", format="svg")  # type: ignore[attr-defined]
            if not svg_bytes or b"<svg" not in svg_bytes:
                failures.append("typst.compile returned non-SVG output")
            else:
                verified.append("typst.compile(svg)")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"typst.compile failed: {exc}")

    if "tex2typst" in loaded:
        try:
            converted = loaded["tex2typst"].tex2typst(r"\frac{P_o - P_e}{1 - P_e}")  # type: ignore[attr-defined]
            if not converted or "P_o" not in converted:
                failures.append(f"tex2typst returned unexpected result: {converted!r}")
            else:
                verified.append("tex2typst")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"tex2typst failed: {exc}")

    if "google.genai" in loaded:
        try:
            genai_ver = importlib.metadata.version("google-genai")
            parsed_genai = _parse_semver(str(genai_ver))
            if not parsed_genai or parsed_genai[0] < 3:
                failures.append(
                    f"google-genai version {genai_ver!r} < 3.0 (required for Voice Design & Interactions API)"
                )
            else:
                verified.append(f"google-genai {genai_ver}")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"google-genai version check failed: {exc}")

        genai_submods_ok = True
        for submod_name in ("google.genai.voices", "google.genai._interactions_errors"):
            try:
                submod = importlib.import_module(submod_name)
                if submod_name == "google.genai.voices" and not hasattr(submod, "Voice"):
                    failures.append("google.genai.voices missing Voice model")
                    genai_submods_ok = False
                elif submod_name == "google.genai._interactions_errors" and not (
                    hasattr(submod, "APITimeoutError") and hasattr(submod, "NotFoundError")
                ):
                    failures.append(
                        "google.genai._interactions_errors missing APITimeoutError/NotFoundError"
                    )
                    genai_submods_ok = False
            except Exception as exc:  # noqa: BLE001
                failures.append(f"import {submod_name}: {exc}")
                genai_submods_ok = False
        if genai_submods_ok:
            verified.append("google.genai.voices+_interactions_errors")

    if "d2lang" in loaded:
        d2_bin = _find_d2_binary()
        if not d2_bin:
            failures.append("d2 CLI binary from d2lang not found")
        else:
            proc = _run_cmd([d2_bin, "--version"])
            ver_out = proc.stdout.strip() if proc and proc.returncode == 0 else ""
            parsed_d2 = _parse_semver(ver_out)
            if not parsed_d2 or parsed_d2 < MIN_D2_VERSION:
                failures.append(f"d2 --version {ver_out!r} < {'.'.join(map(str, MIN_D2_VERSION))}")
            else:
                verified.append(f"d2 {ver_out}")

    if failures:
        return CheckResult(
            id="python_runtime_smoke",
            status="fail",
            detail="; ".join(failures),
            remediation=remediation,
        )

    return CheckResult(
        id="python_runtime_smoke",
        status="pass",
        detail=f"All {len(required_modules)} runtime packages imported and verified ({', '.join(verified)})",
        remediation=None,
    )


def run_doctor(
    *,
    mode: Literal["preflight", "full"],
    plugin_root: Path | None = None,
    system: str | None = None,
    arch: str | None = None,
    python_version_info: tuple[int, int, int] | None = None,
    allow_missing_api_key: bool = False,
) -> dict[str, object]:
    resolved_root = plugin_root or resolve_plugin_root()
    sys_name = system or platform.system()
    arch_name = arch or platform.machine()
    py_info = python_version_info or (
        sys.version_info.major,
        sys.version_info.minor,
        sys.version_info.micro,
    )
    venv_path = resolve_venv_path(sys_name)

    checks: list[CheckResult] = []
    plat_check, uv_version = check_platform_python_uv(
        system=sys_name,
        arch=arch_name,
        python_version_info=py_info,
        venv_path=venv_path,
    )
    checks.append(plat_check)
    checks.append(check_ffmpeg_toolchain(system=sys_name))
    checks.append(check_native_cairo_pango(system=sys_name))
    checks.append(
        check_browser_playwright(
            system=sys_name,
            mode=mode,
            plugin_root=resolved_root,
            venv_path=venv_path,
        )
    )
    checks.append(
        check_gemini_api_key(
            system=sys_name,
            mode=mode,
            allow_missing_api_key=allow_missing_api_key,
        )
    )
    checks.append(check_bundled_fonts(plugin_root=resolved_root))
    checks.append(check_tex_free_info())

    if mode == "full":
        checks.append(check_v4_postprod_filters(system=sys_name))
        checks.append(check_v5_postprod_filters(system=sys_name))
        checks.append(check_bundled_v4_assets(plugin_root=resolved_root))
        checks.append(check_bundled_v5_webscene_assets(plugin_root=resolved_root))
        checks.append(check_bundled_v6_themes(plugin_root=resolved_root))
        checks.append(check_python_runtime_smoke(plugin_root=resolved_root, venv_path=venv_path))

    overall_status = "fail" if any(c.status == "fail" for c in checks) else "ok"
    return {
        "status": overall_status,
        "mode": mode,
        "plugin_root": str(resolved_root),
        "venv_path": str(venv_path),
        "platform": {
            "system": sys_name,
            "arch": arch_name,
            "python": f"{py_info[0]}.{py_info[1]}.{py_info[2]}",
            "uv": uv_version,
        },
        "checks": [asdict(c) for c in checks],
    }


def _format_human(report: dict[str, object]) -> str:
    plat = report["platform"]
    assert isinstance(plat, dict)
    lines = [
        f"chapter-to-lecture doctor ({report['mode']}): {str(report['status']).upper()}",
        f"  Plugin root: {report['plugin_root']}",
        f"  Venv path:   {report['venv_path']}",
        f"  Platform:    {plat['system']} ({plat['arch']}) | Python {plat['python']} | uv {plat['uv'] or 'missing'}",
        "",
    ]
    checks = report["checks"]
    assert isinstance(checks, list)
    for item in checks:
        assert isinstance(item, dict)
        tag = f"[{str(item['status']).upper():4s}]"
        lines.append(f"  {tag} {item['id']}: {item['detail']}")
        if item.get("remediation"):
            lines.append(f"         Fix: {item['remediation']}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="doctor.py",
        description="Bootstrap-safe preflight and full runtime diagnostics for chapter-to-lecture.",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--preflight",
        action="store_true",
        help="Check OS prerequisites, fonts, browser, and env without importing venv dependencies (default).",
    )
    mode_group.add_argument(
        "--full",
        action="store_true",
        help="Run preflight checks plus bundled V4 assets, optional V4 FFmpeg filters, Python runtime, Typst, tex2typst, D2, and Playwright smoke tests.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    parser.add_argument(
        "--plugin-root",
        default=None,
        help="Override <PLUGIN_ROOT> directory (defaults to repo/plugin root).",
    )
    parser.add_argument(
        "--allow-missing-api-key",
        action="store_true",
        help=(
            "In --full mode, downgrade missing GEMINI_API_KEY from fail to warn while still "
            "strictly enforcing all local runtime, Playwright, Typst, and D2 checks."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    mode: Literal["preflight", "full"] = "full" if args.full else "preflight"
    root = resolve_plugin_root(args.plugin_root)
    report = run_doctor(
        mode=mode,
        plugin_root=root,
        allow_missing_api_key=args.allow_missing_api_key,
    )
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_human(report))
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
