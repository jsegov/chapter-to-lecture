<p align="center">
  <img src="assets/logo.svg" alt="Chapter-to-Lecture Logo" width="112" height="112" />
</p>

<h1 align="center">Chapter-to-Lecture</h1>

<p align="center">
  <strong>Turn textbook chapter photos or PDFs into standalone 18–26 minute 3Blue1Brown-style YouTube lecture videos — 100% locally as a native Antigravity Plugin.</strong>
</p>

---

## Why Chapter-to-Lecture?

- **Plugin-Native, Zero Separate CLI:** Install straight into Antigravity (`agy plugin install`). Internal helper scripts run transparently via `uv run` (`[tool.uv] package = false`, zero custom CLI entrypoints) inside an upgrade-safe persistent cache venv outside `$PLUGIN_ROOT`.
- **100% Local, Zero Docker, Zero TeX Live:** Uses `manim[typst]==0.22.1` + `tex2typst` instead of a 2.5–4.5 GB TeX Live installation (~240–310 MB total Python footprint when reusing local Chrome).
- **Host Agent Native Vision (Zero Extra OCR Spend):** Stage 1 reads normalized textbook pages directly via Antigravity's native `view_file` vision. `GEMINI_API_KEY` is used strictly for Stage 3 audio (`gemini-3.8-flash-tts` with default **`Whiteboard Peer Educator`** Voice Design provisioned once per book at `~$0.01–$0.02` and `$0` synthesis surcharge — offline fallback `Sadaltager`, optional `gemini-transcribe-1` word alignment/QA with Check #4b boundary-speech guard, and one-time cached `lyria-4` ambient stems).
- **Standalone YouTube Subject Craft & 3Blue1Brown Pedagogy First:** Transforms textbook chapters into self-contained subject lectures watchable cold without the book (**18–26 min**, **6–9** focused scenes for 3–5 pillars). Enforces a **60–120s Subject-First Stage-Setting Opening** (Empowerment Promise + 3–4 essential questions + cold human scenario), the **4-Beat Causal Link Law** (*Naive Failure -> Derived Fix -> Breaking Point -> Sibling Extension*), **The Closure Principle** (*Explain Completely >= 45s OR Omit Silently* via internal `omitted_topics[]`), **Mandatory Formula -> Plain-Intuition Double-Read** (every formula read in crisp symbols then immediately translated part-by-part into plain everyday intuition), **unhurried concrete operational scale calibration** on visual rulers/gauges, **zero unpacked company/paper name-drops**, **7-Act Textbook Inversion** (formalism `>= 30%` runtime), deterministic **`L01`–`L11`** standalone self-containment linting (**zero** spoken book/author shoutouts and **zero** `"Further Reading"` end cards anywhere including the final beat — credit books in the YouTube description and muted HTML `.card-citation` footers only, ending cleanly on subject-mastery synthesis), crisp empirical pacing (**165–185 overall WPM**, **175–205 planned speech WPM**, **8–14% deliberate silence**), and the automatic **`Whiteboard Peer Educator`** dyadic peer narrator (zero CP-1 voice choice menu).
- **Hybrid Visual Architecture ("Architecture B"):** ManimCE `v0.22.1` master stage (`lecture_kit.py`) compositing 3× transparent RGBA PNGs + exact normalized `anchors.json` from **Playwright Chrome reuse** (slim trace cards, rubric diffs, Pygments code cards — capped at `<= 40%` runtime & `<= 75w`/card with optional muted corner `source_citation`), **`d2lang` TALA** swimlanes, and **Matplotlib/Seaborn** dark charts — guarded by a 100% stdlib `PostToolUse` AST linter hook (`hooks.json`).
- **YouTube-Ready Deliverable + Surgical Edits:** Outputs `1920×1080 @ 30fps` H.264/AAC `05_output/lecture_final.mp4` (`-14 LUFS`, lossless `-c:v copy` concat) with embedded `FFMETADATA1` chapters and `.srt`/`.vtt` captions. SHA-256 DAG caching lets you edit a single scene and re-stitch in seconds at `$0` TTS cost.

---

## One-Time System Prerequisites

TeX Live (`latex`/`pdflatex`) is **NOT** required. Install only `uv`, `ffmpeg`/`ffprobe`, and native Cairo/Pango headers (macOS/Linux):

| OS | One-Time Install Command | Local Browser |
| :--- | :--- | :--- |
| **macOS** | `brew install uv cairo pkg-config ffmpeg` | Reuses `/Applications/Google Chrome.app` (`0 MB` download) |
| **Ubuntu / Debian / WSL** | `curl -LsSf https://astral.sh/uv/install.sh \| sh` <br> `sudo apt-get update && sudo apt-get install -y libcairo2-dev libpango1.0-dev pkg-config ffmpeg` | Reuses system `google-chrome` / `chromium` (non-Snap) |
| **Windows (PowerShell)** | `winget install astral-sh.uv Gyan.FFmpeg` | Reuses Chrome or Edge (`pycairo`/`manimpango` ship binary wheels) |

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
For zero-copy live editing, add the parent directory of your clone to `~/.gemini/config/plugins.json` with `"include_only": ["chapter-to-lecture"]`.

### Configure `GEMINI_API_KEY` (Audio-Only)
Stage 0 (capture prep), Stage 1 (host native vision ingestion), and Stage 2 (pedagogical outline & storyboard linting) run **without an API key**. Before Stage 3 narration synthesis, export a **Paid-tier Google AI Studio key** (no training on uploaded content; supports production TTS volume):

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

Run the bootstrap-safe stdlib preflight check first (creates no `.venv`):
```bash
uv run --no-project python skills/chapter-to-lecture/scripts/doctor.py --preflight --json
```

Then run full runtime verification (syncs `uv.lock` into the persistent cache venv outside the plugin root):
```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project . python skills/chapter-to-lecture/scripts/doctor.py --full --json
```

---

## Usage & Human-in-the-Loop (HITL) Workflow

Drop textbook chapter photos (single pages or 2-page spreads) or a PDF into your Antigravity session and invoke the skill naturally:

- *"Check my local environment setup for chapter-to-lecture"*
- *"Turn these textbook chapter photos into a 3Blue1Brown-style lecture video"*
- *"Revise Scene 4 narration and re-render only the affected scene"*

The playbook guides you through **Stages 0–6** with four crisp HITL checkpoints:

| Stage | What Happens | Checkpoint |
| :--- | :--- | :--- |
| **Stage 0** | `doctor.py` preflight + `prep_photos.py` (EXIF orient, 2-page spread split, blur/glare check, PDF->PNG) | **CP-0:** Capture sanity check |
| **Stage 1** | Host agent reads normalized pages via `view_file` -> validated `01_ingested/chapter_knowledge.json` | — |
| **Stage 2** | Subject-First Stage-Setting + 3-Tier Closure Triage (`Core` / `Fence Extension` / `Omit Silently`) + 4-Beat Causal Chaining + Mandatory Formula Double-Read, Operational Scale Calibration & No Unpacked Name-Drops -> `lesson_outline.md` -> `director_storyboard.json` (silent `omitted_topics[]`, zero spoken book credits / `"Further Reading"` end cards) + `lint_storyboard.py` (`L01`–`L11`) | **CP-1 (Mandatory Stop):** Approve Subject Title, Empowerment Promise, runtime, Standalone Scope & Silent-Omission table, running example & color locks before TTS spend (auto-locked `Whiteboard Peer Educator`, zero voice menu) |
| **Stage 3** | `tts_align.py` (auto `Whiteboard Peer Educator` Voice Design + multi-beat Goldilocks `gemini-3.8-flash-tts` + 5-point Audio QA w/ Check #4b boundary-speech guard & `<= -36 dBFS` adaptive RMS silence-valley beat splitting + 30fps alignment; silent CLI voice overrides: `--adopt-voice-id`, `--voice`, `--voice-design-preset`, `--design-voice`, `--remix-from`, `--list-voices`, `--delete-voice`, `--audition-text`) + `music_bed.py` (cached `lyria-4` stems or `--no-music`) | — |
| **Stage 4** | `render_assets.py` compiles HTML cards, D2 TALA diagrams & Matplotlib dark charts -> 3× PNG + `anchors.json` | — |
| **Stage 5** | Author `scene.py` (guarded live by `hooks.json` `PostToolUse` AST linter) -> `render_scene.py` draft `480p15` + BBox QA + 3×3 contact sheets -> final `1080p30` | **CP-2 (Optional):** Review 480p15 draft & contact sheets before 1080p30 render |
| **Stage 6** | `assemble.py` lossless `-c:v copy` concat + `-14 LUFS` mastering + `.srt`/`.vtt` captions + chapters + `../book_memory.json` update | **CP-3:** Delivery, grounded Q&A & surgical single-scene edits |

---

## Copyright, Privacy & Open-Source Hygiene

- **Private Workspaces Stay Local:** All chapter captures and rendered outputs live under `./lectures/<book_id>/<chapter_id>/`, which is strictly `.gitignore`d alongside raw photos (`*.jpg`, `*.heic`), `*.pdf`, `*.mp4`, `*.wav`, `.env`, `.venv/`, and `.manim_media/`.
- **Redraw-First Policy:** `figure_policy: "redraw_first"` is enforced by default — every diagram, table, code listing, and plot is redrawn natively in original dark-mode 3b1b styling rather than pasting copyrighted textbook scans.
- **Clean IP & Licensing:** Zero 3Blue1Brown Pi creatures, zero bundled third-party music (background music uses your own `GEMINI_API_KEY` via `lyria-4` cached locally or `--no-music`), and Apache/BSD `pypdfium2` (zero AGPL dependencies).

---

## Development & Offline Test Suite

All unit and integration tests synthesize fixtures inside pytest `tmp_path` and run 100% offline without TeX Live or API spend:

```bash
export UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv"
uv sync --group dev
uv run --project . --group dev ruff check .
uv run --project . --group dev ruff format --check .
uv run --project . --group dev pytest -v -m "not live_gemini"
```

*(Opt-in live Gemini smoke test: `pytest -v -m live_gemini tests/test_live_gemini_tts.py` with `GEMINI_API_KEY` set.)*

---

## License & Font Attributions

- **Code & Templates:** Licensed under the [MIT License](LICENSE).
- **Bundled Static Fonts (`assets/fonts/`):** Licensed under the **SIL Open Font License 1.1 (OFL-1.1)** with full license texts included alongside the fonts:
  - **Computer Modern Unicode Serif** (`cmun{rm,bx,ti,bi}.ttf`) — `assets/fonts/OFL-CMU.txt`
  - **Inter** (`Inter-{Regular,Medium,SemiBold,Bold,Italic}.ttf`) — `assets/fonts/OFL-Inter.txt`
  - **JetBrains Mono NL** (`JetBrainsMonoNL-{Regular,Medium,Bold,Italic}.ttf`, no-ligatures) — `assets/fonts/OFL-JetBrainsMono.txt`
