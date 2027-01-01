"""Unit and live smoke tests for bootstrap-safe skills/chapter-to-lecture/scripts/doctor.py."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import struct
import subprocess
import sys
import wave
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCTOR_PATH = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts" / "doctor.py"


def _load_doctor_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ctl_doctor", DOCTOR_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ctl_doctor"] = mod
    spec.loader.exec_module(mod)
    return mod


doctor = _load_doctor_module()


def _path_without_latex() -> str:
    entries = os.environ.get("PATH", "").split(os.pathsep)
    kept = [p for p in entries if p and not (Path(p) / "latex").exists()]
    return os.pathsep.join(kept)


def test_doctor_top_level_imports_are_stdlib_only() -> None:
    """doctor.py must never import third-party packages at module top level."""
    tree = ast.parse(DOCTOR_PATH.read_text(encoding="utf-8"))
    stdlib = set(sys.stdlib_module_names) | {"__future__"}

    top_level_imports: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_level_imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_level_imports.add(node.module.split(".")[0])

    non_stdlib = top_level_imports - stdlib
    assert not non_stdlib, f"Non-stdlib top-level imports in doctor.py: {sorted(non_stdlib)}"


def test_native_cairo_pango_macos_failure_remediation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        doctor.shutil, "which", lambda name: "/usr/bin/pkg-config" if name == "pkg-config" else None
    )
    monkeypatch.setattr(
        doctor,
        "_run_cmd",
        lambda args, **kw: subprocess.CompletedProcess(
            args, returncode=1, stdout="", stderr="not found"
        ),
    )
    res = doctor.check_native_cairo_pango(system="Darwin")
    assert res.status == "fail"
    assert res.remediation is not None and "brew install cairo pkg-config ffmpeg" in res.remediation


def test_native_cairo_pango_linux_missing_pango(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        doctor.shutil, "which", lambda name: "/usr/bin/pkg-config" if name == "pkg-config" else None
    )

    def fake_run(args: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        pkg = args[-1]
        if pkg == "cairo":
            return subprocess.CompletedProcess(args, returncode=0, stdout="1.18.0\n", stderr="")
        return subprocess.CompletedProcess(args, returncode=1, stdout="", stderr="missing")

    monkeypatch.setattr(doctor, "_run_cmd", fake_run)
    res = doctor.check_native_cairo_pango(system="Linux")
    assert res.status == "fail"
    assert "pango" in res.detail
    assert (
        res.remediation is not None
        and "libcairo2-dev libpango1.0-dev pkg-config ffmpeg" in res.remediation
    )


def test_native_cairo_pango_windows_skips_pkg_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    res = doctor.check_native_cairo_pango(system="Windows")
    assert res.status == "pass"
    assert "prebuilt" in res.detail.lower()


@pytest.mark.parametrize(
    ("system", "expected_fix"),
    [
        ("Darwin", "brew install ffmpeg"),
        ("Linux", "sudo apt-get update && sudo apt-get install -y ffmpeg"),
        ("Windows", "winget install Gyan.FFmpeg"),
    ],
)
def test_ffmpeg_missing_remediation_per_os(
    monkeypatch: pytest.MonkeyPatch,
    system: str,
    expected_fix: str,
) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    res = doctor.check_ffmpeg_toolchain(system=system)
    assert res.status == "fail"
    assert res.remediation == expected_fix


def test_ffmpeg_missing_required_filter_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda name: f"/usr/bin/{name}")

    def fake_run(args: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        if "-version" in args:
            return subprocess.CompletedProcess(args, 0, "ffmpeg version 7.1\n", "")
        if "-encoders" in args:
            return subprocess.CompletedProcess(args, 0, " V..... libx264\n A..... aac\n", "")
        if "-filters" in args:
            # Deliberately omit sidechaincompress
            return subprocess.CompletedProcess(args, 0, " loudnorm eq adelay acrossfade\n", "")
        return subprocess.CompletedProcess(args, 1, "", "")

    monkeypatch.setattr(doctor, "_run_cmd", fake_run)
    res = doctor.check_ffmpeg_toolchain(system="Linux")
    assert res.status == "fail"
    assert "sidechaincompress" in res.detail


def test_platform_python_uv_missing_uv_and_bad_python(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    res, uv_ver = doctor.check_platform_python_uv(
        system="Windows",
        arch="AMD64",
        python_version_info=(3, 10, 12),
        venv_path=tmp_path / "venv",
    )
    assert res.status == "fail"
    assert uv_ver is None
    assert "winget install astral-sh.uv" in (res.remediation or "")
    assert "3.10.12" in res.detail


def test_browser_preflight_snap_warning_and_missing_fail(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(doctor, "_probe_playwright_headless_shell", lambda system: None)

    monkeypatch.setattr(
        doctor, "_probe_system_browsers", lambda system: ("/snap/bin/chromium", True)
    )
    warn_res = doctor.check_browser_playwright(
        system="Linux",
        mode="preflight",
        plugin_root=tmp_path,
        venv_path=tmp_path / "venv",
    )
    assert warn_res.status == "warn"
    assert "Snap" in warn_res.detail

    monkeypatch.setattr(doctor, "_probe_system_browsers", lambda system: (None, False))
    fail_res = doctor.check_browser_playwright(
        system="Linux",
        mode="preflight",
        plugin_root=tmp_path,
        venv_path=tmp_path / "venv",
    )
    assert fail_res.status == "fail"
    assert "playwright install chromium-headless-shell" in (fail_res.remediation or "")


def test_gemini_api_key_masked_and_never_leaked(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "AIzaSyTEST_SUPER_SECRET_KEY_NEVER_PRINT_999"
    monkeypatch.setenv("GEMINI_API_KEY", secret)

    res = doctor.check_gemini_api_key(system="Linux", mode="preflight")
    assert res.status == "pass"
    assert f"SET (len={len(secret)})" in res.detail
    assert secret not in res.detail
    assert secret[:12] not in res.detail
    assert secret[-12:] not in res.detail

    # Also verify subprocess stdout & stderr never contain the key in JSON or human mode
    for extra_args in (["--preflight", "--json"], ["--preflight"]):
        proc = subprocess.run(
            [sys.executable, str(DOCTOR_PATH), *extra_args],
            env={**os.environ, "GEMINI_API_KEY": secret},
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0
        combined = proc.stdout + proc.stderr
        assert secret not in combined
        assert secret[:10] not in combined
        assert f"SET (len={len(secret)})" in proc.stdout


def test_gemini_api_key_unset_behavior(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    preflight_res = doctor.check_gemini_api_key(system="Linux", mode="preflight")
    assert preflight_res.status == "warn"
    assert "Stages 0-2" in preflight_res.detail
    assert "Paid-tier" in (preflight_res.remediation or "")

    full_res = doctor.check_gemini_api_key(system="Linux", mode="full")
    assert full_res.status == "fail"
    assert "Paid-tier" in (full_res.remediation or "")


def test_bundled_fonts_detects_missing_files(tmp_path: Path) -> None:
    fonts_dir = tmp_path / "assets" / "fonts"
    fonts_dir.mkdir(parents=True)
    # Create only one file; others missing
    (fonts_dir / "cmunrm.ttf").write_bytes(b"fake")

    res = doctor.check_bundled_fonts(plugin_root=tmp_path)
    assert res.status == "fail"
    assert "Inter-Regular.ttf" in res.detail
    assert "OFL-CMU.txt" in res.detail


def test_tex_free_info_passes_with_or_without_latex(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    without_tex = doctor.check_tex_free_info()
    assert without_tex.status == "pass"
    assert "NOT required" in without_tex.detail

    monkeypatch.setattr(
        doctor.shutil, "which", lambda name: "/usr/bin/latex" if name == "latex" else None
    )
    with_tex = doctor.check_tex_free_info()
    assert with_tex.status == "pass"
    assert "escape hatch" in with_tex.detail


def test_live_preflight_json_via_uv_no_project(tmp_path: Path) -> None:
    """Live smoke test: runs via `uv run --no-project` with TeX stripped and creates no .venv."""
    env = {
        **os.environ,
        "PATH": _path_without_latex(),
        "UV_PROJECT_ENVIRONMENT": str(tmp_path / "ctl-venv"),
    }
    env.pop("GEMINI_API_KEY", None)

    proc = subprocess.run(
        ["uv", "run", "--no-project", "python", str(DOCTOR_PATH), "--preflight", "--json"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    payload = json.loads(proc.stdout)

    assert payload["status"] == "ok"
    assert payload["mode"] == "preflight"
    assert Path(payload["plugin_root"]).resolve() == REPO_ROOT.resolve()
    assert payload["venv_path"] == str(tmp_path / "ctl-venv")

    checks_by_id = {c["id"]: c for c in payload["checks"]}
    assert checks_by_id["platform_python_uv"]["status"] == "pass"
    assert checks_by_id["ffmpeg_toolchain"]["status"] == "pass"
    assert checks_by_id["native_cairo_pango"]["status"] == "pass"
    assert checks_by_id["browser_playwright"]["status"] in ("pass", "warn")
    assert checks_by_id["gemini_api_key"]["status"] == "warn"
    assert checks_by_id["bundled_fonts"]["status"] == "pass"
    assert checks_by_id["tex_free_info"]["status"] == "pass"
    assert "python_runtime_smoke" not in checks_by_id
    assert "bundled_v4_assets" not in checks_by_id
    assert "bundled_v5_webscene_assets" not in checks_by_id
    assert "v4_postprod_filters" not in checks_by_id

    # Must NOT create .venv inside repo root or tmp_path/ctl-venv
    assert not (REPO_ROOT / ".venv").exists()
    assert not (tmp_path / "ctl-venv").exists()


def test_live_full_json_smoke_without_latex() -> None:
    """Live full-mode smoke test inside synced venv with TeX stripped and dummy API key."""
    sentinel = "DUMMY_TEST_API_KEY_FOR_FULL_DOCTOR_SMOKE"
    env = {
        **os.environ,
        "PATH": _path_without_latex(),
        "GEMINI_API_KEY": sentinel,
    }
    proc = subprocess.run(
        [sys.executable, str(DOCTOR_PATH), "--full", "--json"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert sentinel not in proc.stdout
    assert sentinel not in proc.stderr

    payload = json.loads(proc.stdout)
    assert payload["status"] == "ok"
    assert payload["mode"] == "full"
    checks_by_id = {c["id"]: c for c in payload["checks"]}
    assert checks_by_id["bundled_v4_assets"]["status"] == "pass"
    assert checks_by_id["bundled_v5_webscene_assets"]["status"] == "pass"
    assert checks_by_id["v4_postprod_filters"]["status"] in ("pass", "warn")
    assert checks_by_id["python_runtime_smoke"]["status"] == "pass"
    assert "google-genai" in checks_by_id["python_runtime_smoke"]["detail"]
    assert (
        "google.genai.voices+_interactions_errors" in checks_by_id["python_runtime_smoke"]["detail"]
    )
    assert checks_by_id["browser_playwright"]["status"] in ("pass", "warn")
    assert checks_by_id["gemini_api_key"]["status"] == "pass"
    assert checks_by_id["tex_free_info"]["status"] == "pass"


def test_python_runtime_smoke_verifies_genai_v3_voices_surface(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """check_python_runtime_smoke() verifies google-genai >= 3.0, voices, and _interactions_errors offline."""
    import importlib.metadata

    ok_res = doctor.check_python_runtime_smoke(plugin_root=REPO_ROOT, venv_path=tmp_path / "venv")
    assert ok_res.status == "pass", ok_res.detail
    assert "google-genai" in ok_res.detail
    assert "google.genai.voices+_interactions_errors" in ok_res.detail

    # Simulate outdated google-genai 2.x distribution -> must fail offline
    orig_version = importlib.metadata.version

    def fake_version(pkg: str) -> str:
        if pkg == "google-genai":
            return "2.9.0"
        return orig_version(pkg)

    monkeypatch.setattr(importlib.metadata, "version", fake_version)
    old_res = doctor.check_python_runtime_smoke(plugin_root=REPO_ROOT, venv_path=tmp_path / "venv")
    assert old_res.status == "fail"
    assert "google-genai version '2.9.0' < 3.0" in old_res.detail

    # Simulate missing google.genai._interactions_errors module -> must fail offline
    monkeypatch.setattr(importlib.metadata, "version", orig_version)
    orig_import = doctor.importlib.import_module

    def fake_import(name: str, package: str | None = None) -> object:
        if name == "google.genai._interactions_errors":
            raise ImportError("missing _interactions_errors")
        return orig_import(name, package)

    monkeypatch.setattr(doctor.importlib, "import_module", fake_import)
    miss_res = doctor.check_python_runtime_smoke(plugin_root=REPO_ROOT, venv_path=tmp_path / "venv")
    assert miss_res.status == "fail"
    assert "google.genai._interactions_errors" in miss_res.detail


def test_allow_missing_api_key_in_full_mode_unit_and_cli(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    strict_res = doctor.check_gemini_api_key(system="Linux", mode="full")
    assert strict_res.status == "fail"

    relaxed_res = doctor.check_gemini_api_key(
        system="Linux",
        mode="full",
        allow_missing_api_key=True,
    )
    assert relaxed_res.status == "warn"
    assert "Stages 0-2" in relaxed_res.detail

    # Even with --allow-missing-api-key, failing any other check (e.g., missing fonts) still fails overall
    report_missing_fonts = doctor.run_doctor(
        mode="full",
        plugin_root=tmp_path,
        allow_missing_api_key=True,
    )
    assert report_missing_fonts["status"] == "fail"
    checks_map = {c["id"]: c for c in report_missing_fonts["checks"]}  # type: ignore[index]
    assert checks_map["gemini_api_key"]["status"] == "warn"
    assert checks_map["bundled_fonts"]["status"] == "fail"

    # Live CLI check: unset GEMINI_API_KEY fails without flag, passes with --allow-missing-api-key
    env_no_key = {k: v for k, v in os.environ.items() if k != "GEMINI_API_KEY"}
    env_no_key["PATH"] = _path_without_latex()

    proc_fail = subprocess.run(
        [sys.executable, str(DOCTOR_PATH), "--full", "--json"],
        cwd=REPO_ROOT,
        env=env_no_key,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_fail.returncode == 1
    payload_fail = json.loads(proc_fail.stdout)
    assert payload_fail["status"] == "fail"
    assert {c["id"]: c["status"] for c in payload_fail["checks"]}["gemini_api_key"] == "fail"

    proc_ok = subprocess.run(
        [sys.executable, str(DOCTOR_PATH), "--full", "--allow-missing-api-key", "--json"],
        cwd=REPO_ROOT,
        env=env_no_key,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, f"stderr={proc_ok.stderr}\nstdout={proc_ok.stdout}"
    payload_ok = json.loads(proc_ok.stdout)
    assert payload_ok["status"] == "ok"
    checks_ok = {c["id"]: c for c in payload_ok["checks"]}
    assert checks_ok["gemini_api_key"]["status"] == "warn"
    assert checks_ok["bundled_v4_assets"]["status"] == "pass"
    assert checks_ok["bundled_v5_webscene_assets"]["status"] == "pass"
    assert checks_ok["v4_postprod_filters"]["status"] in ("pass", "warn")
    assert checks_ok["python_runtime_smoke"]["status"] == "pass"
    assert checks_ok["browser_playwright"]["status"] in ("pass", "warn")


def test_full_mode_playwright_probes_msedge_between_chrome_and_headless_shell(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import types

    def _install_fake_playwright(succeed_channel: str | None) -> list[str]:
        launched: list[str] = []

        class FakePage:
            def set_content(self, _html: str) -> None:
                pass

            def eval_on_selector(self, _sel: str, _expr: str) -> dict[str, int]:
                return {"width": 120, "height": 40}

        class FakeBrowser:
            def new_page(self) -> FakePage:
                return FakePage()

            def close(self) -> None:
                pass

        class FakeChromium:
            def launch(self, **kwargs: object) -> FakeBrowser:
                channel = str(kwargs.get("channel") or "chromium-headless-shell")
                launched.append(channel)
                if channel == succeed_channel:
                    return FakeBrowser()
                raise RuntimeError(f"{channel} unavailable")

        class FakeContext:
            def __enter__(self) -> object:
                return types.SimpleNamespace(chromium=FakeChromium())

            def __exit__(self, *_args: object) -> None:
                pass

        fake_pw = types.ModuleType("playwright")
        fake_sync_api = types.ModuleType("playwright.sync_api")
        fake_sync_api.sync_playwright = lambda: FakeContext()  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "playwright", fake_pw)
        monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)
        return launched

    # 1. Chrome missing, Edge succeeds -> PASS with exact probe order [chrome, msedge]
    launched_edge = _install_fake_playwright("msedge")
    edge_res = doctor.check_browser_playwright(
        system="Windows",
        mode="full",
        plugin_root=tmp_path,
        venv_path=tmp_path / "venv",
    )
    assert launched_edge == ["chrome", "msedge"]
    assert edge_res.status == "pass"
    assert 'channel="msedge"' in edge_res.detail

    # 2. Chrome & Edge missing, chromium-headless-shell succeeds -> WARN after trying all 3
    launched_hs = _install_fake_playwright("chromium-headless-shell")
    hs_res = doctor.check_browser_playwright(
        system="Windows",
        mode="full",
        plugin_root=tmp_path,
        venv_path=tmp_path / "venv",
    )
    assert launched_hs == ["chrome", "msedge", "chromium-headless-shell"]
    assert hs_res.status == "warn"
    assert "chromium-headless-shell" in hs_res.detail

    # 3. All three fail -> FAIL listing chrome, msedge, and chromium-headless-shell
    launched_none = _install_fake_playwright(None)
    fail_res = doctor.check_browser_playwright(
        system="Windows",
        mode="full",
        plugin_root=tmp_path,
        venv_path=tmp_path / "venv",
    )
    assert launched_none == ["chrome", "msedge", "chromium-headless-shell"]
    assert fail_res.status == "fail"
    assert "msedge" in fail_res.detail


def test_preflight_detects_ubuntu_snap_chromium_shell_wrapper(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    snap_path_wrapper = tmp_path / "chromium-browser-path"
    snap_path_wrapper.write_text('#!/bin/sh\nexec /snap/bin/chromium "$@"\n', encoding="utf-8")

    snap_run_wrapper = tmp_path / "chromium-browser-run"
    snap_run_wrapper.write_text('#!/bin/bash\nexec snap run chromium "$@"\n', encoding="utf-8")

    non_snap_wrapper = tmp_path / "google-chrome"
    non_snap_wrapper.write_text(
        '#!/bin/sh\nexec /opt/google/chrome/chrome "$@"\n', encoding="utf-8"
    )

    assert doctor._is_snap_browser_wrapper(str(snap_path_wrapper)) is True
    assert doctor._is_snap_browser_wrapper(str(snap_run_wrapper)) is True
    assert doctor._is_snap_browser_wrapper(str(non_snap_wrapper)) is False

    monkeypatch.setattr(doctor, "_probe_playwright_headless_shell", lambda _sys: None)
    monkeypatch.setattr(
        doctor.shutil,
        "which",
        lambda name: str(snap_path_wrapper) if name == "chromium-browser" else None,
    )
    browser_path, is_snap = doctor._probe_system_browsers("Linux")
    assert browser_path == str(snap_path_wrapper)
    assert is_snap is True

    res = doctor.check_browser_playwright(
        system="Linux",
        mode="preflight",
        plugin_root=tmp_path,
        venv_path=tmp_path / "venv",
    )
    assert res.status == "warn"
    assert "Snap Chromium" in res.detail


def test_is_path_writable_rejects_existing_file_and_file_ancestor(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    existing_file = tmp_path / "not_a_dir"
    existing_file.write_text("blocking file", encoding="utf-8")

    assert doctor._is_path_writable(existing_file) is False
    assert doctor._is_path_writable(existing_file / "nested" / "venv") is False
    assert doctor._is_path_writable(tmp_path / "valid_new_venv") is True

    monkeypatch.setattr(doctor, "_detect_uv_version", lambda: ("/usr/bin/uv", "0.7.0"))
    res, _uv = doctor.check_platform_python_uv(
        system="Linux",
        arch="x86_64",
        python_version_info=(3, 12, 0),
        venv_path=existing_file,
    )
    assert res.status == "fail"
    assert "not writable" in res.detail


def _write_minimal_png_header(path: Path, width: int, height: int) -> None:
    """Write a minimal PNG signature + IHDR chunk (enough for stdlib struct verification)."""
    ihdr_len = struct.pack(">I", 13)
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + ihdr_len + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00")


def _write_pcm_wav(
    path: Path,
    *,
    sample_rate: int = 48_000,
    channels: int = 1,
    sampwidth: int = 2,
    nframes: int = 480,
) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00" * (nframes * channels * sampwidth))


def _populate_valid_v4_assets(root: Path) -> None:
    bg_dir = root / "assets" / "backgrounds"
    bg_dir.mkdir(parents=True, exist_ok=True)
    for name in doctor.REQUIRED_V4_BACKGROUNDS:
        _write_minimal_png_header(bg_dir / name, 1920, 1080)

    icons_dir = root / "assets" / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)
    (icons_dir / "LICENSE-Lucide-ISC.txt").write_text("ISC License\n", encoding="utf-8")
    icons: dict[str, dict[str, object]] = {}
    for name in doctor.CORE_V4_ICON_NAMES:
        icons[name] = {"category": "core", "primitives": [{"type": "path", "d": "M0 0 L24 24"}]}
    idx = 0
    while len(icons) < 96:
        icons[f"icon-{idx}"] = {
            "category": "extra",
            "primitives": [{"type": "circle", "cx": 12, "cy": 12, "r": 5}],
        }
        idx += 1
    (icons_dir / "lucide_paths.json").write_text(
        json.dumps({"schema_version": "1.0", "license": "ISC", "icons": icons}),
        encoding="utf-8",
    )

    sfx_dir = root / "assets" / "sfx"
    sfx_dir.mkdir(parents=True, exist_ok=True)
    for name in doctor.REQUIRED_V4_SFX:
        _write_pcm_wav(sfx_dir / name)

    motion_dir = root / "skills" / "chapter-to-lecture" / "templates" / "motion"
    motion_dir.mkdir(parents=True, exist_ok=True)
    for name in doctor.REQUIRED_V4_MOTION_TEMPLATES:
        (motion_dir / name).write_text(
            "<!doctype html><script>window.__ctlSetTime = (t) => t;</script>",
            encoding="utf-8",
        )


def test_bundled_v4_assets_passes_on_real_repo() -> None:
    res = doctor.check_bundled_v4_assets(plugin_root=REPO_ROOT)
    assert res.status == "pass", res.detail
    assert res.id == "bundled_v4_assets"
    assert "12 themed 1920x1080 backdrops (3 themes x 4 moods)" in res.detail
    assert "96 Lucide ISC icons" in res.detail
    assert "8 48kHz mono 16-bit SFX WAVs" in res.detail
    assert "2 motion templates (__ctlSetTime)" in res.detail


def test_bundled_v4_assets_detects_corrupted_and_wrong_dimension_png(tmp_path: Path) -> None:
    _populate_valid_v4_assets(tmp_path)
    assert doctor.check_bundled_v4_assets(plugin_root=tmp_path).status == "pass"

    bg_dir = tmp_path / "assets" / "backgrounds"
    _write_minimal_png_header(bg_dir / "warm_chalkboard_curiosity.png", 640, 360)
    (bg_dir / "warm_chalkboard_build.png").write_bytes(b"not-a-valid-png-header")
    (bg_dir / "warm_chalkboard_resolution.png").unlink()

    res = doctor.check_bundled_v4_assets(plugin_root=tmp_path)
    assert res.status == "fail"
    assert "warm_chalkboard_curiosity.png: 640x360 != 1920x1080" in res.detail
    assert "warm_chalkboard_build.png: invalid PNG/IHDR header" in res.detail
    assert "missing backdrop warm_chalkboard_resolution.png" in res.detail


def test_bundled_v4_assets_detects_missing_and_invalid_wav(tmp_path: Path) -> None:
    _populate_valid_v4_assets(tmp_path)
    sfx_dir = tmp_path / "assets" / "sfx"

    _write_pcm_wav(sfx_dir / "whoosh_in.wav", sample_rate=24_000)
    _write_pcm_wav(sfx_dir / "tick_soft.wav", channels=2)
    _write_pcm_wav(sfx_dir / "lock_click.wav", sampwidth=1)
    (sfx_dir / "pop_reveal.wav").write_bytes(b"RIFFcorrupt")
    (sfx_dir / "chime_ponder.wav").unlink()

    res = doctor.check_bundled_v4_assets(plugin_root=tmp_path)
    assert res.status == "fail"
    assert "24000Hz != 48000Hz" in res.detail
    assert "2ch != 1ch" in res.detail
    assert "8-bit != 16-bit" in res.detail
    assert "invalid WAV pop_reveal.wav" in res.detail
    assert "missing sfx chime_ponder.wav" in res.detail


def test_bundled_v4_assets_detects_icon_pack_and_motion_template_failures(tmp_path: Path) -> None:
    _populate_valid_v4_assets(tmp_path)
    icons_dir = tmp_path / "assets" / "icons"
    motion_dir = tmp_path / "skills" / "chapter-to-lecture" / "templates" / "motion"

    # 1. Missing license + too few icons + missing __ctlSetTime hook
    (icons_dir / "LICENSE-Lucide-ISC.txt").unlink()
    (icons_dir / "lucide_paths.json").write_text(
        json.dumps(
            {"license": "ISC", "icons": {"users": {"primitives": [{"type": "path", "d": "M0 0"}]}}}
        ),
        encoding="utf-8",
    )
    (motion_dir / "act_stinger.html").write_text(
        "<html><body>no hook</body></html>", encoding="utf-8"
    )
    (motion_dir / "animated_code_diff.html").unlink()

    res = doctor.check_bundled_v4_assets(plugin_root=tmp_path)
    assert res.status == "fail"
    assert "LICENSE-Lucide-ISC.txt" in res.detail
    assert "has 1 icons (< 90)" in res.detail
    assert "missing core icons" in res.detail
    assert "act_stinger.html missing __ctlSetTime hook" in res.detail
    assert "missing motion template animated_code_diff.html" in res.detail

    # 2. Missing lucide_paths.json completely
    (icons_dir / "lucide_paths.json").unlink()
    res_missing = doctor.check_bundled_v4_assets(plugin_root=tmp_path)
    assert res_missing.status == "fail"
    assert "missing assets/icons/lucide_paths.json" in res_missing.detail


def test_preflight_skips_full_only_v4_checks(tmp_path: Path) -> None:
    """Preflight mode must NOT run full-only V4/V5 asset or optional filter checks."""
    report = doctor.run_doctor(mode="preflight", plugin_root=tmp_path)
    checks_by_id = {c["id"]: c for c in report["checks"]}  # type: ignore[index]
    assert "bundled_v4_assets" not in checks_by_id
    assert "bundled_v5_webscene_assets" not in checks_by_id
    assert "v4_postprod_filters" not in checks_by_id
    assert "python_runtime_smoke" not in checks_by_id


def test_v4_postprod_filters_advisory_warn_never_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQUIRED_FFMPEG_FILTERS stays unchanged; missing optional V4 filters only emit WARN."""
    assert doctor.REQUIRED_FFMPEG_FILTERS == (
        "loudnorm",
        "sidechaincompress",
        "eq",
        "adelay",
        "acrossfade",
    )
    monkeypatch.setattr(doctor.shutil, "which", lambda name: f"/usr/bin/{name}")

    def fake_minimal_ffmpeg(args: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        if "-version" in args:
            return subprocess.CompletedProcess(args, 0, "ffmpeg version 7.1\n", "")
        if "-encoders" in args:
            return subprocess.CompletedProcess(args, 0, " V..... libx264\n A..... aac\n", "")
        if "-filters" in args:
            return subprocess.CompletedProcess(
                args, 0, " loudnorm sidechaincompress eq adelay acrossfade\n", ""
            )
        return subprocess.CompletedProcess(args, 1, "", "")

    monkeypatch.setattr(doctor, "_run_cmd", fake_minimal_ffmpeg)

    # Required toolchain check still PASSES with minimal filter set
    tc_res = doctor.check_ffmpeg_toolchain(system="Linux")
    assert tc_res.status == "pass"
    assert "optional V4 filters missing" in tc_res.detail

    # Advisory V4 filter check returns WARN (never FAIL)
    v4_warn = doctor.check_v4_postprod_filters(system="Linux")
    assert v4_warn.id == "v4_postprod_filters"
    assert v4_warn.status == "warn"
    assert "lutrgb" in v4_warn.detail

    # When all optional V4 filters are present -> PASS
    all_filters = " " + " ".join(doctor.OPTIONAL_V4_FFMPEG_FILTERS) + "\n"
    monkeypatch.setattr(
        doctor,
        "_run_cmd",
        lambda args, **kw: subprocess.CompletedProcess(args, 0, all_filters, ""),
    )
    v4_pass = doctor.check_v4_postprod_filters(system="Linux")
    assert v4_pass.status == "pass"


def _populate_valid_v5_webscene_assets(root: Path, *, include_templates: bool = True) -> None:
    skill_dir = root / "skills" / "chapter-to-lecture"
    assets_dir = skill_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    tokens = {
        "schema_version": "2.0",
        "theme_id": "warm_chalkboard",
        "polarity": "dark_matte",
        "surfaces": {
            "canvas_bg": "#19231F",
            "card_bg": "#202D28",
            "dark_ink": "#010101",
        },
        "palette": {"BLUE": "#93D2EC", "WHITE": "#FFFFFF"},
        "typography": {
            "display": "Source Serif 4",
            "serif": "Source Serif 4",
            "sans": "Inter",
            "mono": "JetBrainsMonoNL",
            "min_body_px_1080p": 24,
            "min_mono_px_1080p": 17,
        },
        "safe_zones_1080p": {
            "width_px": 1920,
            "height_px": 1080,
            "safe_frame": {"x": 69, "y": 61, "w": 1782, "h": 864},
            "caption_safe_y_px": 925,
        },
        "easings": {"out_cubic": [0.33, 1.0, 0.68, 1.0]},
    }
    (assets_dir / "ctl_tokens.json").write_text(json.dumps(tokens, indent=2), encoding="utf-8")

    vendor_dir = assets_dir / "vendor"
    (vendor_dir / "ctl").mkdir(parents=True, exist_ok=True)
    (vendor_dir / "d3").mkdir(parents=True, exist_ok=True)

    vendor_payloads = {
        "ctl/LICENSE.txt": (
            "ctl",
            "chapter-to-lecture/web_lecture_kit",
            "1.0.0",
            "MIT",
            b"MIT License\n",
        ),
        "ctl/web_lecture_kit.js": (
            "ctl",
            "chapter-to-lecture/web_lecture_kit",
            "1.0.0",
            "MIT",
            b"window.__ctlCollectSfx = () => ({}); window.__ctlBeatOffsets = () => ({});\n",
        ),
        "d3/LICENSE.txt": ("d3", "d3", "7.9.2", "ISC", b"ISC License\n"),
        "d3/d3.min.js": ("d3", "d3", "7.9.2", "ISC", b"/* d3 stub */\n"),
    }
    files_list: list[dict[str, object]] = []
    for rel_path, (lib_id, pkg, ver, lic, raw) in vendor_payloads.items():
        target = vendor_dir / rel_path
        target.write_bytes(raw)
        files_list.append(
            {
                "path": rel_path,
                "library": lib_id,
                "package": pkg,
                "version": ver,
                "license": lic,
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        )

    manifest = {
        "schema_version": "1.0",
        "allowed_licenses": ["MIT", "ISC"],
        "libraries": [
            {
                "id": "ctl",
                "package": "chapter-to-lecture/web_lecture_kit",
                "version": "1.0.0",
                "license": "MIT",
                "license_file": "ctl/LICENSE.txt",
            },
            {
                "id": "d3",
                "package": "d3",
                "version": "7.9.2",
                "license": "ISC",
                "license_file": "d3/LICENSE.txt",
            },
        ],
        "files": files_list,
    }
    (vendor_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if include_templates:
        ws_dir = skill_dir / "templates" / "web_scenes"
        ws_dir.mkdir(parents=True, exist_ok=True)
        for name in doctor.REQUIRED_V5_WEBSCENE_TEMPLATES:
            if name == "_base_web_scene.html":
                body = (
                    '<!doctype html><script src="https://ctl.local/vendor/ctl/web_lecture_kit.js">'
                    "</script><script>window.__ctlSetTime = (t) => t;</script>"
                )
            else:
                body = '{% extends "_base_web_scene.html" %}<script>window.__ctlSetTime = (t) => t;</script>'
            (ws_dir / name).write_text(body, encoding="utf-8")


def test_bundled_v5_webscene_assets_passes_on_real_repo() -> None:
    res = doctor.check_bundled_v5_webscene_assets(plugin_root=REPO_ROOT)
    assert res.status == "pass", res.detail
    assert res.id == "bundled_v5_webscene_assets"
    assert "ctl_tokens.json v2.0" in res.detail
    assert "MIT/ISC vendor files" in res.detail
    assert "web_lecture_kit.js" in res.detail
    assert f"{len(doctor.REQUIRED_V5_WEBSCENE_TEMPLATES)} web_scenes templates" in res.detail


def test_bundled_v5_webscene_assets_detects_corrupt_sha256_and_missing_vendor_file(
    tmp_path: Path,
) -> None:
    _populate_valid_v5_webscene_assets(tmp_path)
    assert doctor.check_bundled_v5_webscene_assets(plugin_root=tmp_path).status == "pass"

    vendor_dir = tmp_path / "skills" / "chapter-to-lecture" / "assets" / "vendor"
    # Same byte length, tampered content -> SHA-256 mismatch
    (vendor_dir / "d3" / "d3.min.js").write_bytes(b"/* d3 HACK */\n")
    # Missing license file & unlisted GSAP file on disk
    (vendor_dir / "d3" / "LICENSE.txt").unlink()
    (vendor_dir / "gsap_bad.js").write_bytes(b"// forbidden\n")

    res = doctor.check_bundled_v5_webscene_assets(plugin_root=tmp_path)
    assert res.status == "fail"
    assert "SHA-256 mismatch" in res.detail
    assert "missing vendor file d3/LICENSE.txt" in res.detail
    assert "forbidden GSAP file on disk: gsap_bad.js" in res.detail
    assert "unlisted file in vendor directory: gsap_bad.js" in res.detail


def test_bundled_v5_webscene_assets_detects_bad_tokens_and_disallowed_license(
    tmp_path: Path,
) -> None:
    _populate_valid_v5_webscene_assets(tmp_path)
    assets_dir = tmp_path / "skills" / "chapter-to-lecture" / "assets"

    tokens = json.loads((assets_dir / "ctl_tokens.json").read_text(encoding="utf-8"))
    tokens["surfaces"]["canvas_bg"] = "#FFFFFF"
    tokens["safe_zones_1080p"]["caption_safe_y_px"] = 999
    (assets_dir / "ctl_tokens.json").write_text(json.dumps(tokens), encoding="utf-8")

    manifest_path = assets_dir / "vendor" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["libraries"][1]["license"] = "AGPL-3.0"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    res = doctor.check_bundled_v5_webscene_assets(plugin_root=tmp_path)
    assert res.status == "fail"
    assert "surfaces.canvas_bg='#FFFFFF' != '#19231F'" in res.detail
    assert "caption_safe_y_px=999 != 925" in res.detail
    assert "AGPL-3.0" in res.detail


def test_bundled_v5_webscene_assets_detects_missing_template_and_missing_hook(
    tmp_path: Path,
) -> None:
    _populate_valid_v5_webscene_assets(tmp_path)
    ws_dir = tmp_path / "skills" / "chapter-to-lecture" / "templates" / "web_scenes"

    # Strip required hooks & delete one template
    (ws_dir / "_base_web_scene.html").write_text(
        "<html><body>empty base</body></html>", encoding="utf-8"
    )
    (ws_dir / "world_3d_orbit.html").write_text(
        "<html><body>no hook</body></html>", encoding="utf-8"
    )
    (ws_dir / "act_stinger_v2.html").unlink()

    res = doctor.check_bundled_v5_webscene_assets(plugin_root=tmp_path)
    assert res.status == "fail"
    assert "_base_web_scene.html missing __ctlSetTime or web_lecture_kit.js" in res.detail
    assert (
        "world_3d_orbit.html missing __ctlSetTime hook or _base_web_scene.html extends"
        in res.detail
    )
    assert "missing web_scenes template act_stinger_v2.html" in res.detail

    # When templates/web_scenes/ directory is absent altogether (but tokens + vendor OK) -> WARN
    warn_root = tmp_path / "no_templates_yet"
    _populate_valid_v5_webscene_assets(warn_root, include_templates=False)
    warn_res = doctor.check_bundled_v5_webscene_assets(plugin_root=warn_root)
    assert warn_res.status == "warn"
    assert "templates/web_scenes/ directory not yet present" in warn_res.detail


def test_v5_postprod_filters_advisory_warn_and_preflight_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OPTIONAL_V5_FFMPEG_FILTERS=('lut3d', 'atempo') is advisory --full-only and never weakens V4 locks."""
    assert doctor.OPTIONAL_V5_FFMPEG_FILTERS == ("lut3d", "atempo")
    assert doctor.REQUIRED_FFMPEG_FILTERS == (
        "loudnorm",
        "sidechaincompress",
        "eq",
        "adelay",
        "acrossfade",
    )
    assert doctor.OPTIONAL_V4_FFMPEG_FILTERS == (
        "lutrgb",
        "gblur",
        "blend",
        "alphamerge",
        "overlay",
        "fade",
        "highpass",
        "equalizer",
    )

    # Preflight mode must skip v5_postprod_filters
    pre = doctor.run_doctor(mode="preflight", plugin_root=tmp_path)
    pre_ids = {c["id"] for c in pre["checks"]}  # type: ignore[index]
    assert "v5_postprod_filters" not in pre_ids

    monkeypatch.setattr(doctor.shutil, "which", lambda name: f"/usr/bin/{name}")

    # Missing both lut3d and atempo -> WARN (never FAIL), mentioning lutrgb fallback + atempo
    monkeypatch.setattr(
        doctor,
        "_run_cmd",
        lambda args, **kw: subprocess.CompletedProcess(
            args, 0, " loudnorm sidechaincompress eq adelay acrossfade lutrgb\n", ""
        ),
    )
    v5_warn = doctor.check_v5_postprod_filters(system="Linux")
    assert v5_warn.id == "v5_postprod_filters"
    assert v5_warn.status == "warn"
    assert "lut3d" in v5_warn.detail
    assert "lutrgb" in v5_warn.detail
    assert "atempo" in v5_warn.detail

    # Present lut3d ONLY (missing atempo) -> WARN mentioning atempo
    monkeypatch.setattr(
        doctor,
        "_run_cmd",
        lambda args, **kw: subprocess.CompletedProcess(args, 0, " TSC lut3d V->V\n", ""),
    )
    v5_warn_atempo = doctor.check_v5_postprod_filters(system="Linux")
    assert v5_warn_atempo.id == "v5_postprod_filters"
    assert v5_warn_atempo.status == "warn"
    assert "atempo" in v5_warn_atempo.detail
    assert "lut3d" not in v5_warn_atempo.detail

    # Present both lut3d and atempo -> PASS
    monkeypatch.setattr(
        doctor,
        "_run_cmd",
        lambda args, **kw: subprocess.CompletedProcess(
            args, 0, " TSC lut3d V->V\n ... atempo A->A\n", ""
        ),
    )
    v5_pass = doctor.check_v5_postprod_filters(system="Linux")
    assert v5_pass.id == "v5_postprod_filters"
    assert v5_pass.status == "pass"
    assert "lut3d" in v5_pass.detail
    assert "atempo" in v5_pass.detail


def test_bundled_v5_webscene_assets_verifies_phase2_templates(tmp_path: Path) -> None:
    """Doctor checks all 6 Phase 1 + 4 Phase 2 bundled WebScene templates (10 total)."""
    phase2_templates = (
        "eval_harness_replay.html",
        "sim_playground_canvas.html",
        "world_map_flyin.html",
        "normal_relight_stage.html",
    )
    for tpl in phase2_templates:
        assert tpl in doctor.REQUIRED_V5_WEBSCENE_TEMPLATES
    assert len(doctor.REQUIRED_V5_WEBSCENE_TEMPLATES) == 10

    _populate_valid_v5_webscene_assets(tmp_path)
    ok_res = doctor.check_bundled_v5_webscene_assets(plugin_root=tmp_path)
    assert ok_res.status == "pass", ok_res.detail
    assert "10 web_scenes templates" in ok_res.detail

    ws_dir = tmp_path / "skills" / "chapter-to-lecture" / "templates" / "web_scenes"
    (ws_dir / "world_map_flyin.html").unlink()
    (ws_dir / "normal_relight_stage.html").unlink()
    fail_res = doctor.check_bundled_v5_webscene_assets(plugin_root=tmp_path)
    assert fail_res.status == "fail"
    assert "missing web_scenes template world_map_flyin.html" in fail_res.detail
    assert "missing web_scenes template normal_relight_stage.html" in fail_res.detail


def test_bundled_fonts_rejects_fvar_variable_font(tmp_path: Path) -> None:
    """Pure-stdlib SFNT check in check_bundled_fonts rejects any variable .ttf carrying fvar."""
    fonts_dir = tmp_path / "assets" / "fonts"
    fonts_dir.mkdir(parents=True)

    def _sfnt(tags: tuple[bytes, ...]) -> bytes:
        hdr = struct.pack(">IHHHH", 0x00010000, len(tags), 0, 0, 0)
        recs = bytearray()
        off = 12 + len(tags) * 16
        for tag in tags:
            recs.extend(struct.pack(">4sIII", tag, 0, off, 4))
            off += 4
        return hdr + bytes(recs) + b"\x00\x00\x00\x00" * len(tags)

    static_bytes = _sfnt((b"head", b"glyf"))
    for fname in doctor.REQUIRED_FONTS:
        (fonts_dir / fname).write_bytes(static_bytes)
    for ofl in doctor.REQUIRED_OFL_FILES:
        (fonts_dir / ofl).write_text("SIL OPEN FONT LICENSE Version 1.1\n", encoding="utf-8")

    ok_res = doctor.check_bundled_fonts(plugin_root=tmp_path)
    assert ok_res.status == "pass", ok_res.detail
    assert "25 static .ttf fonts" in ok_res.detail

    # Overwrite one bundled font with a synthetic variable font (`fvar` table)
    (fonts_dir / "Inter-Black.ttf").write_bytes(_sfnt((b"head", b"fvar", b"glyf")))
    fail_res = doctor.check_bundled_fonts(plugin_root=tmp_path)
    assert fail_res.status == "fail"
    assert "fvar" in fail_res.detail
    assert "Inter-Black.ttf" in fail_res.detail


def test_bundled_v6_themes_passes_and_detects_corrupt_manifest(tmp_path: Path) -> None:
    """check_bundled_v6_themes validates all 3 bundled JSONs, photometry, bloom=False, and v2.0 sync."""
    ok_res = doctor.check_bundled_v6_themes(plugin_root=REPO_ROOT)
    assert ok_res.status == "pass", ok_res.detail
    assert ok_res.id == "bundled_v6_themes"

    # Copy valid themes + ctl_tokens.json into tmp_path, then corrupt bloom & add legacy manifest
    src_assets = REPO_ROOT / "skills" / "chapter-to-lecture" / "assets"
    dst_assets = tmp_path / "skills" / "chapter-to-lecture" / "assets"
    (dst_assets / "themes").mkdir(parents=True)
    for tf in (src_assets / "themes").glob("*.json"):
        (dst_assets / "themes" / tf.name).write_bytes(tf.read_bytes())
    (dst_assets / "ctl_tokens.json").write_bytes((src_assets / "ctl_tokens.json").read_bytes())
    assert doctor.check_bundled_v6_themes(plugin_root=tmp_path).status == "pass"

    chalk_path = dst_assets / "themes" / "warm_chalkboard.json"
    chalk = json.loads(chalk_path.read_text(encoding="utf-8"))
    chalk["postprod"]["enable_bloom"] = True
    chalk_path.write_text(json.dumps(chalk), encoding="utf-8")

    bad_res = doctor.check_bundled_v6_themes(plugin_root=tmp_path)
    assert bad_res.status == "fail"
    assert "enable_bloom" in bad_res.detail
