<p align="center">
  <img src="assets/logo.svg" alt="Chapter-to-Lecture Logo" width="112" height="112" />
</p>

<h1 align="center">Chapter-to-Lecture</h1>

<p align="center">
  <strong>Turn textbook chapter photos or PDFs into standalone 18–26 minute 3Blue1Brown-style YouTube lecture videos — 100% locally as a native Antigravity Plugin.</strong>
</p>

<p align="center">
  <a href="https://github.com/jsegov/chapter-to-lecture/actions/workflows/ci.yml"><img src="https://github.com/jsegov/chapter-to-lecture/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%E2%80%933.14-3776AB.svg" alt="Python 3.11-3.14" />
  <img src="https://img.shields.io/badge/ManimCE-0.22.1%20(TeX--free%20Typst)-58C4DD.svg" alt="ManimCE 0.22.1 TeX-free" />
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/Antigravity%20Plugin-v0.1.0-83C167.svg" alt="Antigravity Plugin v0.1.0" /></a>
</p>

---

## Why Chapter-to-Lecture?

- **Plugin-Native, Zero Separate CLI, Zero MCP:** Install straight into Antigravity (`agy plugin install`). Internal helper scripts run transparently via `uv run` (`[tool.uv] package = false`, `12` lightweight Python deps) inside a persistent cache venv outside `$PLUGIN_ROOT`.
- **100% Local, Zero Docker, Zero TeX Live:** Uses `manim[typst]==0.22.1` + `tex2typst` instead of a 2.5–4.5 GB TeX Live installation (~240–310 MB total Python footprint when reusing local Chrome or Edge).
- **Host Agent Native Vision (`$0` OCR) & Single-Key Gemini Integration:** Stage 1 reads normalized textbook pages directly via Antigravity's native `view_file` vision. A single `GEMINI_API_KEY` (zero GCP/Vertex, zero MCP) powers Stage 3 audio (`gemini-3.8-flash-tts` with automatic book-wide **`Whiteboard Peer Educator`** Voice Design, optional `gemini-transcribe-1` alignment/QA, and one-time cached `lyria-4` ambient stems) plus optional Stage 4 **`editorial_standard`** visual plates (`gemini-nano-banana-3` `1..6` layers at `medium` thinking, 50%-off stateless `generateContent` JSONL Batch, and 3-stage `gemini-decision-2` -> `gemini-helium` Gate B.5 conditioned on a book-wide `BookVisualBible`; offline `$0` `deterministic_pro` mode works anytime via `--no-genmedia`).
- **Standalone YouTube Pedagogy & Cinema Motion Grammar:** Turns chapter scans into self-contained **18–26 minute** (`6–9` scene) lectures watchable cold without the book — intuition before formalism, causal 4-beat progression, mandatory plain-English formula translation, concrete scale calibration, crisp pacing (`165–185` WPM), and deterministic `L01`–`L15` linting (zero spoken book plugs or `"Further Reading"` end cards, `<= 20%` split-stage cap, `>= 40%` carry-morph continuity, and first-equation Concrete-Before-Abstraction; see [`SKILL.md`](skills/chapter-to-lecture/SKILL.md) and [`3b1b_style_spec.md`](skills/chapter-to-lecture/references/3b1b_style_spec.md)).
- **Dual-Engine Visual Architecture (ManimCE `CinemaKit` v2 + Co-Equal Offline `WebScene`):** ManimCE `v0.22.1` master stage ([`lecture_kit_api.md`](skills/chapter-to-lecture/references/lecture_kit_api.md) & [`visual_craft_and_genmedia.md`](skills/chapter-to-lecture/references/visual_craft_and_genmedia.md)) featuring unboxed `ParallaxDiorama` multi-layer plates, HUD-pinned `HeaderBar`, plane-aware geometry QA, pre-baked obsidian canvases, **96** ISC Lucide `SafeIcon`s, `d2lang` TALA swimlanes (`card.trace_route(...)`), and `ctl_dark_viridis` Matplotlib charts — paired with a co-equal offline Playwright **`WebScene`** engine ([`web_scene_api.md`](skills/chapter-to-lecture/references/web_scene_api.md)) running 6 pure-MIT/ISC archetypes (`three`, `d3`, `observable-plot`, `flubber`, `katex`, `roughjs`, `@xterm/xterm`, `web_lecture_kit.js`; zero GSAP/CDN/Node.js) over `https://ctl.local/**` synced via single-source `ctl_tokens.json` and guarded live by a 100% stdlib `PostToolUse` hook (`CTL001`–`CTL020` + `WCTL001`–`WCTL008` + DOM Gate C).
- **Cinema Mastering, D-Minor Micro-SFX, YouTube Publish Pack & Surgical Edits:** Single-pass Step 4 post-production (full-bleed mask-free overlay pass-through, opt-in `gbrp` bloom, `#030509` edge dips, and mixed Manim/`WebScene` `bt709` parity) + 8 bundled D-minor studio micro-SFX cues (`assemble.py`, `--no-sfx` override) + two-pass `-14 LUFS` mastering and lossless `-c:v copy` concat into `05_output/lecture_final.mp4` (`1920×1080 @ 30fps`) with embedded `FFMETADATA1` chapters, `.srt`/`.vtt` captions, and ready-to-paste `05_output/youtube_publish_pack.md`. SHA-256 DAG caching lets you revise visuals or a single beat and re-stitch in seconds.

---

## One-Time System Prerequisites

TeX Live (`latex`/`pdflatex`) is **NOT** required. Install only `uv`, `ffmpeg`/`ffprobe`, and native Cairo/Pango build prerequisites (macOS/Linux):

| OS | One-Time Install Command | Local Browser |
| :--- | :--- | :--- |
| **macOS** | `brew install uv cairo pango pkg-config ffmpeg` *(plus `xcode-select --install` if needed for `pycairo`)* | Reuses `/Applications/Google Chrome.app` (`0 MB` download) |
| **Ubuntu / Debian / WSL** | `curl -LsSf https://astral.sh/uv/install.sh \| sh` *(then open a new shell or `source ~/.local/bin/env`)* <br> `sudo apt-get update && sudo apt-get install -y build-essential libcairo2-dev libpango1.0-dev pkg-config ffmpeg` | Reuses system `google-chrome` / non-Snap `chromium` |
| **Windows (PowerShell)** | `winget install astral-sh.uv` <br> `winget install Gyan.FFmpeg` | Reuses Chrome or Edge (`pycairo`/`manimpango` ship binary wheels) |

*(If Chrome/Edge is unavailable, `doctor.py` prints the exact minimal `playwright install chromium-headless-shell` fallback.)*

---

## Installation

### Install as an Antigravity Plugin
```bash
agy plugin install https://github.com/jsegov/chapter-to-lecture
```

### Local Development / Contributor Install
```bash
git clone https://github.com/jsegov/chapter-to-lecture.git
cd chapter-to-lecture
agy plugin validate --json .
agy plugin install .
```

For zero-copy live editing without reinstalling, point `~/.gemini/config/plugins.json` at the **parent directory** of your clone:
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

### Configure `GEMINI_API_KEY` (Stage 3 Audio & Optional Stage 4 Editorial Plates)
Stage 0 (capture prep), Stage 1 (host native vision ingestion), and Stage 2 (pedagogical outline & storyboard linting) run **100% offline without an API key**. Before Stage 3 narration synthesis (and optional Stage 4 `editorial_standard` `gemini-nano-banana-3` plates / one-time `BookVisualBible`), export a **Paid-tier Google AI Studio key** (no training on uploaded content; supports Voice Design and production TTS volume; zero GCP/MCP required):

```bash
# macOS / Linux
export GEMINI_API_KEY="<your-paid-tier-google-ai-studio-key>"
```
```powershell
# Windows PowerShell
$env:GEMINI_API_KEY = "<your-paid-tier-google-ai-studio-key>"
```

---

## Verify Your Setup (`doctor.py`)

- **If installed via `agy plugin install`:** Open Antigravity and ask:
  > *"Check my local environment setup for chapter-to-lecture"*
  *(Antigravity binds `$PLUGIN_ROOT` and runs `doctor.py` automatically.)*
- **From a cloned repository:** Run both checks directly from the repo root.

1. **Bootstrap-safe stdlib preflight** (creates zero `.venv`):
   ```bash
   uv run --no-project python skills/chapter-to-lecture/scripts/doctor.py --preflight --json
   ```

2. **Full runtime verification** (syncs `uv.lock` into the persistent cache venv outside the repo; add `--allow-missing-api-key` to verify Stages 0–2 offline before exporting `GEMINI_API_KEY`):

   ```bash
   # macOS / Linux (offline Stages 0-2 check; omit --allow-missing-api-key once GEMINI_API_KEY is exported)
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project . python skills/chapter-to-lecture/scripts/doctor.py --full --allow-missing-api-key --json
   ```
   ```powershell
   # Windows PowerShell (offline Stages 0-2 check; omit --allow-missing-api-key once GEMINI_API_KEY is set)
   $env:UV_PROJECT_ENVIRONMENT = Join-Path $env:LOCALAPPDATA "chapter-to-lecture\venv"
   uv run --project . python skills/chapter-to-lecture/scripts/doctor.py --full --allow-missing-api-key --json
   ```

---

## Quickstart Walkthrough & Output Layout

1. **Upload & Prompt:** Drop textbook chapter photos (`.jpg`/`.heic`/`.png`, single pages or 2-page spreads) or a `.pdf` into Antigravity and say:
   > *"Turn these textbook chapter photos into a 3Blue1Brown-style lecture video"*
2. **Capture Check (CP-0) -> Native Vision Ingestion (Stage 1):** `prep_photos.py` deskews pages, splits 2-page spreads, and flags blur/glare; Antigravity then reads normalized PNGs directly via `view_file` at `$0` OCR cost.
3. **Outline & Visual Bible Sign-Off (CP-1 — Mandatory Stop):** Review the Subject Title, Empowerment Promise, 18–26 min runtime budget, Standalone Scope & Silent-Omission table, running example, symbol palette, Manim/`WebScene` engine plan, and (once per book) `<BOOK_DIR>/visual_bible/style_contact_sheet.png` **before spending any TTS/GenMedia budget**.
4. **Audio, Assets & Optional Draft Preview (Stages 3–5 / CP-2):** `tts_align.py` synthesizes narration with the book-wide `Whiteboard Peer Educator` voice, `render_assets.py` builds 3× RGBA cards/diagrams/charts, `$0` Playwright `html_motion` clips, and 3-stage Gate B.5–audited `editorial_plate`s, and `render_scene.py` renders `CinemaKit` v2 + `ParallaxDiorama` / co-equal `WebScene` `480p15` drafts + 3×3 contact sheets (guarded by `CTL001`–`CTL020`, `WCTL001`–`WCTL008`, DOM Gate C, and [`qa_rubric.md`](skills/chapter-to-lecture/references/qa_rubric.md)) before committing CPU to `1080p30`.
5. **Final Delivery & Surgical Revisions (Stage 6 / CP-3):** Receive `lecture_final.mp4`, `.srt`/`.vtt` captions, and ready-to-paste `05_output/youtube_publish_pack.md` (verified `00:00` YouTube chapters, title candidates, source attribution, and pinned comment draft) — then iterate on any scene with *"Revise Scene 4 narration and re-render only the affected scene"*.

### Stage-by-Stage HITL Pipeline

| Stage | What Happens | Checkpoint |
| :--- | :--- | :--- |
| **Stage 0** | `doctor.py` preflight & `--full` (verifies `bundled_v4_assets` & `bundled_v5_webscene_assets`) + `prep_photos.py` (EXIF orient, 2-page spread split, blur/glare check, PDF->PNG) | **CP-0:** Capture sanity check |
| **Stage 1** | Host agent reads normalized pages via `view_file` -> validated `01_ingested/chapter_knowledge.json` | — |
| **Stage 2** | Subject-First outline + 3-Tier Closure Triage + 4-Beat Causal Chaining + Formula Double-Read + V5 Cinema Motion & Manim/`WebScene` engine plan + optional one-time `visual_bible.py --init-book` -> `director_storyboard.json` + `lint_storyboard.py` (`L01`–`L15`) | **CP-1 (Mandatory Stop):** Approve outline, scope, runtime, palette & `BookVisualBible` (`--approve`) before TTS/GenMedia spend |
| **Stage 3** | `tts_align.py` (`Whiteboard Peer Educator` Voice Design + Goldilocks `gemini-3.8-flash-tts` + 5-point Audio QA w/ Check #4b & `<= -36 dBFS` valley splits + 30fps `words[]` alignment) + `music_bed.py` (cached `lyria-4` stems or `--no-music`) | — |
| **Stage 4** | `render_assets.py` compiles HTML cards, D2 TALA diagrams, `ctl_dark_viridis` Matplotlib charts, `$0` Playwright `html_motion` clips (up to `45s` over `https://ctl.local/**`), and 3-stage Gate B.5–audited (`gemini-decision-2` -> `gemini-helium`) `gemini-nano-banana-3` `1..6`-layer plates (`--batch` stateless `generateContent` Batch 50% off; `--no-genmedia` for `$0` fallback) | — |
| **Stage 5** | Author ManimCE `scene.py` (`ParallaxDiorama`, HUD-pinned `HeaderBar`, `CinemaKit` v2, `CTL001`–`CTL020`) and/or co-equal `WebScene` (6 pure-MIT/ISC Tier-A templates or Tier-B `scene.html`, `WCTL001`–`WCTL008` + DOM Gate C, 4-worker 2D sharding / 1-worker WebGL2) -> `render_scene.py` draft `480p15` + contact sheets -> final `1080p30` with single-pass Step 4 stream parity | **CP-2 (Optional):** Review 480p15 draft & contact sheets before 1080p30 render |
| **Stage 6** | `assemble.py` NumPy D-minor micro-SFX bus (`--no-sfx` override) + `-14 LUFS` mastering + lossless `-c:v copy` concat across mixed Manim/`WebScene` clips + `.srt`/`.vtt` captions + chapters + `youtube_publish_pack.md` + `../book_memory.json` update | **CP-3:** Delivery, grounded Q&A & surgical single-scene edits |

### Generated Workspace Output Tree (Strictly Gitignored)

```text
lectures/<book_id>/
├── book_memory.json                # Shared multi-chapter concept memory, voice & visual bible refs
├── voice_config.json               # Book-wide Whiteboard Peer Educator Voice Design lock
├── visual_bible.json               # Book-wide obsidian_isometric_minimal style lock (1-time)
├── visual_bible/                   # 4 reference plates + CP-1 style_contact_sheet.png
└── <chapter_id>/
    ├── project.json                # SHA-256 DAG cache & modality-split API cost ledger
    ├── inputs/normalized/          # Deskewed, split PNG pages + prep_report.json
    ├── 01_ingested/                # chapter_knowledge.json + chapter.md
    ├── 02_pedagogy/                # lesson_outline.md + director_storyboard.json + lint report
    ├── 03_audio/                   # Per-scene WAV chunks, QA JSON & 30fps audio manifests
    ├── 04_scenes/<scene_id>/       # scene.py or scene.html, assets + anchors, overlays/sfx, web_gate_c_report.json, QA sheet
    └── 05_output/
        ├── lecture_final.mp4       # 1920x1080 @ 30fps H.264/AAC (-14 LUFS) w/ embedded chapters
        ├── captions.srt            # SubRip captions
        ├── captions.vtt            # WebVTT captions
        ├── youtube_publish_pack.md # Ready-to-paste YouTube titles, 00:00 chapters, attribution & pinned comment
        └── assembly_report.json    # Gate C sync, loudness, micro-SFX & stream-copy audit
```

---

## Troubleshooting

1. **Chrome / Ubuntu Snap Chromium / Playwright fallback:** Ubuntu's Snap-packaged Chromium runs inside a confined sandbox that breaks Playwright IPC. Install non-Snap Google Chrome, or install Playwright's minimal fallback inside the cache venv:
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project . playwright install chromium-headless-shell
   # Minimal Linux containers lacking browser shared libs:
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project . playwright install-deps chromium-headless-shell
   ```
   On Windows, `doctor.py` and `render_assets.py` automatically reuse system Chrome or Microsoft Edge.
2. **Missing `ffmpeg`, Cairo/Pango headers, or C compiler (`pycairo` / `manimpango` build errors):** On Linux/WSL, both `pycairo` and `manimpango` compile from source wheels, so install `build-essential` alongside Cairo/Pango (`sudo apt-get install -y build-essential libcairo2-dev libpango1.0-dev pkg-config ffmpeg`). On macOS, run `brew install uv cairo pango pkg-config ffmpeg` and ensure Xcode Command Line Tools (`xcode-select --install`) are present. On Windows, install `uv` and `ffmpeg` in two separate `winget install` commands (`winget install astral-sh.uv`, then `winget install Gyan.FFmpeg`).
3. **`GEMINI_API_KEY` Paid vs Free Tier & Offline Stages 0–2:** Stages 0–2 need no API key — pass `--allow-missing-api-key` to `doctor.py --full` to validate your local toolchain offline. Stage 3 (and optional Stage 4 `editorial_standard` GenMedia; omit anytime via `--no-genmedia`) requires a **Paid-tier** Google AI Studio key for zero-training data handling, Voice Design provisioning (`whiteboard-peer`), and production TTS daily request quotas.
4. **`UV_PROJECT_ENVIRONMENT` Cache Location & Clean Reset:** The virtual environment intentionally lives outside `$PLUGIN_ROOT` (`~/.cache/chapter-to-lecture/venv` on macOS/Linux; `%LOCALAPPDATA%\chapter-to-lecture\venv` on Windows) so plugin upgrades stay clean and `.venv/` never pollutes the repo. Override `UV_PROJECT_ENVIRONMENT` to any writable path on custom filesystems, or delete that cache directory (`rm -rf "${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv"`) to perform a clean rebuild without touching plugin files.
5. **Zero-Cost Single-Scene Surgical Re-Renders:** Every chunk, asset, and scene is SHA-256 cached in `project.json`. Visual edits in `04_scenes/<scene_id>/scene.py` (or `scene.html`) re-render only that scene (`$0` TTS, `0` asset rebuilds) and re-stitch via lossless `-c:v copy`. Narration edits re-synthesize only the modified SHA-256 chunk before re-rendering and stitching the affected scene.

---

## Copyright, Privacy & Open-Source Hygiene

- **Private Workspaces Stay Local:** All chapter captures and rendered outputs live under `./lectures/<book_id>/<chapter_id>/`, which is strictly `.gitignore`d alongside raw photos (`*.jpg`, `*.heic`), `*.pdf`, `*.mp4`, `*.wav` (except the 8 original bundled studio micro-SFX WAVs in `assets/sfx/`), `.env`, `voice_config.json`, `visual_bible.json`, `web_gate_c_report.json`, `youtube_publish_pack.md`, `.venv/`, and `.manim_media/`.
- **Redraw-First Policy:** `figure_policy: "redraw_first"` is enforced by default — every diagram, table, code listing, and plot is redrawn natively in original dark-mode 3b1b styling rather than pasting copyrighted textbook scans.
- **Clean IP & Licensing:** Zero 3Blue1Brown Pi creatures, zero bundled third-party music (background music uses your own `GEMINI_API_KEY` via `lyria-4` cached locally or `--no-music`), pure-MIT/ISC offline WebScene vendor pack (zero GSAP, zero CDN, zero Node.js), and Apache/BSD `pypdfium2` (zero AGPL dependencies).

---

## Development & Offline Test Suite

All unit and integration tests synthesize fixtures inside pytest `tmp_path` and run 100% offline without TeX Live or API spend (see [`CONTRIBUTING.md`](CONTRIBUTING.md) for all required pre-PR gates):

```bash
# macOS / Linux
export UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv"
uv sync --locked --group dev
uv run --project . --group dev ruff check .
uv run --project . --group dev ruff format --check .
uv run --project . --group dev pytest -v -m "not live_gemini"
```

```powershell
# Windows PowerShell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $env:LOCALAPPDATA "chapter-to-lecture\venv"
uv sync --locked --group dev
uv run --project . --group dev ruff check .
uv run --project . --group dev ruff format --check .
uv run --project . --group dev pytest -v -m "not live_gemini"
```

*(Opt-in live Gemini smoke test: `uv run --project . --group dev pytest -v -m live_gemini tests/test_live_gemini_tts.py` with `GEMINI_API_KEY` set.)*

---

## Release Notes, Contributing & Licensing

- **Release Notes:** See [`CHANGELOG.md`](CHANGELOG.md).
- **Contributing:** See [`CONTRIBUTING.md`](CONTRIBUTING.md).
- **Code, Templates, Design Tokens, `WebLectureKit`, Obsidian Canvases & Micro-SFX:** Licensed under the [MIT License](LICENSE).
- **Bundled Static Fonts (`assets/fonts/`):** Computer Modern Unicode Serif, Inter, and JetBrains Mono NL are licensed under the **SIL Open Font License 1.1 (OFL-1.1)** — see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and the full license texts in `assets/fonts/OFL-*.txt`.
- **Bundled Vector Icon Paths (`assets/icons/`):** Curated stroke-only icon path definitions (`96` Lucide icons in `assets/icons/lucide_paths.json`) are licensed under the **ISC License** — see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and `assets/icons/LICENSE-Lucide-ISC.txt`.
- **Bundled Offline `WebScene` Libraries (`skills/chapter-to-lecture/assets/vendor/`):** Seven pinned OSI-approved **MIT/ISC** libraries (`d3`, `@observablehq/plot`, `flubber`, `katex`, `roughjs`, `@xterm/xterm`, `three`) plus first-party `web_lecture_kit.js`, SHA-256 verified via `manifest.json` — see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and each library's bundled `LICENSE.txt`.
