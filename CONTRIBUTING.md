# Contributing to Chapter-to-Lecture

Thanks for helping improve `chapter-to-lecture`! This project is a 100% local, TeX-free, plugin-native Antigravity Plugin — keeping the repository lean, deterministic, and clean of private/copyrighted media is essential.

## Development Setup

Always point `UV_PROJECT_ENVIRONMENT` outside the repository so `.venv/` is never created inside the plugin tree:

**macOS / Linux:**
```bash
export UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv"
uv sync --locked --group dev
```

**Windows PowerShell:**
```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $env:LOCALAPPDATA "chapter-to-lecture\venv"
uv sync --locked --group dev
```

### Zero-Copy Local Antigravity Plugin Loading

Point `~/.gemini/config/plugins.json` at the **parent directory** of your local clone to test edits live without reinstalling:

```json
{
  "entries": [
    {
      "path": "/absolute/path/to/parent-directory-of-clone",
      "include_only": ["chapter-to-lecture"]
    }
  ]
}
```

Validate the plugin layout locally with `agy plugin validate --json .` when `agy` is installed.

## Required Pre-PR Checks & Hygiene Gates

Run every gate below before opening a pull request (matches `.github/workflows/ci.yml`):

```bash
export UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv"

# 1. Bootstrap-safe stdlib preflight (must not create .venv/)
uv run --no-project python skills/chapter-to-lecture/scripts/doctor.py --preflight --json
test ! -d .venv

# 2. Offline-safe full runtime verification (TeX-free, no API key required)
uv run --project . python skills/chapter-to-lecture/scripts/doctor.py --full --allow-missing-api-key --json

# 3. Lint, format & offline pytest suite
uv run --project . --group dev ruff check .
uv run --project . --group dev ruff format --check .
uv run --project . --group dev pytest -v -m "not live_gemini"

# 4. AGENTS.md byte budget (< 10,000 B hard limit; < 9,800 B safe target) & zero tracked lectures
wc -c < rules/AGENTS.md
test -z "$(git ls-files lectures/)"   # LECTURES_TRACKED=0
```

## Key Architectural Invariants

- **4-Way Manifest Version Parity:** `plugin.json`, `.claude-plugin/plugin.json`, `pyproject.toml`, and `uv.lock` (`chapter-to-lecture-runtime`) must share an identical SemVer string (`uv lock` after changing `pyproject.toml`, enforced by `tests/test_plugin_manifests.py`).
- **Stdlib Fast Paths:** `doctor.py --preflight` and `lint_scene.py --hook` must import only Python stdlib modules so `uv run --no-project` executes in `< 200ms` with zero `.venv`.
- **No CLI, No TeX Live, No AGPL:** Keep `[tool.uv] package = false`, zero `[project.scripts]`, zero TeX Live dependencies, zero AGPL packages (`PyMuPDF`), and zero bundled third-party music.
- **Privacy & Copyright Hygiene:** Never commit raw textbook scans, PDFs, audio/video outputs, `lectures/`, `.env`, `project.json`, `book_memory.json`, or `voice_config.json`, and never paste `GEMINI_API_KEY` or copyrighted book pages into issues or PRs.
