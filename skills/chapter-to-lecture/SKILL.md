---
name: chapter-to-lecture
description: >-
  Convert textbook chapter photos or PDFs into 20-30 minute 3Blue1Brown-style
  animated lecture videos locally (1080p30 H.264/AAC MP4 with chapter markers
  and captions) using TeX-free ManimCE, Gemini 3.8 Flash TTS, Playwright/D2/Matplotlib
  cards, and FFmpeg. Use when the user uploads textbook pages or a PDF and asks to
  create, plan, inspect, edit, or re-render a video lecture.
license: MIT
compatibility: >-
  Requires local uv, ffmpeg/ffprobe, local Chrome (or Playwright chromium-headless-shell),
  GEMINI_API_KEY (for Stage 3 audio), and cairo/pango dev libraries on macOS/Linux.
---

# Chapter-to-Lecture Execution Playbook

Convert raw textbook chapter photos or PDFs into a polished, YouTube-ready **`1920×1080 @ 30fps` H.264/AAC `.mp4`** lecture video (`05_output/lecture_final.mp4`) with embedded `FFMETADATA1` chapters, `.srt`/`.vtt` captions, and an optional `companion_study_sheet.md`.

> **M0 Skeleton Notice:** Stage 0 preflight (`doctor.py`) and schema validation (`schemas.py`) are active in M0. Stages 0–6 helper scripts and `references/*.md` files lock in Milestones M1a–M1d.

---

## 0. Mandatory Path Binding (`PLUGIN_ROOT` & Persistent `uv` Venv)

Bind `PLUGIN_ROOT` two directories above `[Skill directory: <SKILL_DIR>]` and keep the `uv` virtual environment outside `$PLUGIN_ROOT` so the plugin directory stays clean across upgrades.

**macOS / Linux:**
```bash
PLUGIN_ROOT="$(cd "<SKILL_DIR>/../.." && pwd)"
SCRIPTS="$PLUGIN_ROOT/skills/chapter-to-lecture/scripts"
export UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv"
```

**Windows PowerShell:**
```powershell
$PluginRoot = (Resolve-Path "<SKILL_DIR>\..\..").Path
$Scripts = Join-Path $PluginRoot "skills\chapter-to-lecture\scripts"
$env:UV_PROJECT_ENVIRONMENT = Join-Path $env:LOCALAPPDATA "chapter-to-lecture\venv"
```

Store every chapter workspace strictly under gitignored `./lectures/<book_id>/<chapter_id>/` (with book-level continuity at `./lectures/<book_id>/book_memory.json`). Never write outputs inside `$PLUGIN_ROOT`.

---

## Stage 0 — Environment Preflight & Capture Normalization (**HITL CP-0**)

1. **Bootstrap-safe preflight (100% stdlib, zero venv build):**
   ```bash
   uv run --no-project python "$SCRIPTS/doctor.py" --preflight --json
   ```
   - If any system prerequisite (`uv`, `ffmpeg`/`ffprobe`, `cairo`/`pango` dev headers, bundled fonts) fails, stop immediately and give the user the exact OS remediation command from the JSON output.
   - If only `gemini_api_key` is missing, warn the user that Stages 0–2 can proceed now (Stage 1 uses host native vision), while `GEMINI_API_KEY` is required before Stage 3.

2. **Full runtime verification (syncs `uv.lock` into persistent venv on first run):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/doctor.py" --full --json
   ```

3. **Normalize raw chapter photos or PDF:**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/prep_photos.py" \
       --workspace "<CHAPTER_DIR>" \
       --inputs "<RAW_INPUT_PATHS_OR_DIR>"
   ```

4. **HITL Checkpoint CP-0 (Capture Sanity):** Inspect `inputs/normalized/prep_report.json` (page count, 2-page spread splits, blur/glare flags). Pause if any page needs a retake; otherwise report page count and proceed to Stage 1.

---

## Stage 1 — Host Agent Native Vision Ingestion

- Load `references/storyboard_schema.md` (locked in M1d).
- Read `<CHAPTER_DIR>/inputs/normalized/*.png` directly using native **`view_file`** in batches of 4–6 pages (zero extra OCR API spend).
- Emit `<CHAPTER_DIR>/01_ingested/chapter_knowledge.json` (`figure_policy: "redraw_first"`, typed blocks, verified LaTeX equations, acyclic `concept_dag`, `implicit_prerequisites`, `source_pages`) and `<CHAPTER_DIR>/01_ingested/chapter.md`.
- Validate strictly before continuing:
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/schemas.py" validate chapter_knowledge \
      "<CHAPTER_DIR>/01_ingested/chapter_knowledge.json"
  ```

---

## Stage 2 — Pedagogical Direction (**HITL CP-1**) & Storyboard Compilation

- Load `references/3b1b_style_spec.md` and check `<CHAPTER_DIR>/../book_memory.json` (if present) for mastered concepts, shared `voice_config_ref`, and locked `symbol_palette` hex colors.
- Draft `<CHAPTER_DIR>/02_pedagogy/lesson_outline.md` using the 7-Act Textbook Inversion, 5-bucket content triage, single persistent running example, and adaptive runtime budget.
- **HITL Checkpoint CP-1 (MANDATORY STOP):** Present `lesson_outline.md` (runtime, scene arc, running example, cuts/offloads, palette locks) and wait for explicit user approval before compiling the full storyboard or spending TTS budget.
- After CP-1 approval, write `<CHAPTER_DIR>/02_pedagogy/director_storyboard.json` (and optional `05_output/companion_study_sheet.md`) and lint until exit `0`:
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/lint_storyboard.py" \
      --workspace "<CHAPTER_DIR>" --json
  ```

---

## Stage 3 — Audio-First Narration, QA, Alignment & Cached Music

1. **Synthesize narration, run 5-point Audio QA & word-level alignment (`fps=30`):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/tts_align.py" \
       --workspace "<CHAPTER_DIR>" --scenes all --mode standard
   ```
   *(Use `--mode flex` or `--mode batch` for discounted throughput; pass specific `<scene_id>`s on targeted edits.)*

2. **Build background music bed from cached `lyria-4` stems (or omit with `--no-music`):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/music_bed.py" \
       --workspace "<CHAPTER_DIR>"
   ```

---

## Stage 4 — Local Asset Pre-Pass (`render_assets.py`)

- Load `references/lecture_kit_api.md`.
- Compile HTML/CSS cards (Playwright Chrome + Pygments), D2 TALA swimlanes, and Matplotlib/Seaborn dark plots into 3× transparent RGBA PNGs + `anchors.json`:
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_assets.py" \
      --workspace "<CHAPTER_DIR>" --scenes all
  ```

---

## Stage 5 — ManimCE Scene Authoring, Draft QA (**HITL CP-2**) & Final 1080p30 Render

- Load `references/lecture_kit_api.md` and `references/qa_rubric.md`.
- Author `<CHAPTER_DIR>/04_scenes/<scene_id>/scene.py` subclassing `LectureScene` against `03_audio/<scene_id>_audio_manifest.json` and `assets/*.anchors.json`.
- **Automatic AST Hook:** `hooks.json` runs `lint_scene.py --hook` after every edit to `04_scenes/<scene_id>/scene.py`. Fix all reported errors before rendering; optionally run standalone with audio-cue parity:
  ```bash
  uv run --no-project python "$SCRIPTS/lint_scene.py" \
    "<CHAPTER_DIR>/04_scenes/<scene_id>/scene.py" \
    --audio-manifest "<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json"
  ```
- **Draft render (`480p15`) + BBox check + 3×3 contact sheet:**
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_scene.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --quality draft --workers 3
  ```
- Inspect each `qa_contact_sheet.png` via `view_file` and `geometry_report.json` (max 3 repair iterations/scene).
- **HITL Checkpoint CP-2 (Optional):** Offer a fast draft preview (`assemble.py --quality draft`) and contact-sheet review before 1080p30 production rendering.
- **Final 1080p30 render:**
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_scene.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --quality final --workers 3
  ```

---

## Stage 6 — Lossless FFmpeg Assembly, Delivery & **HITL CP-3**

1. **Assemble lossless `-c:v copy` video + `-14 LUFS` mastered audio + `.srt`/`.vtt` captions + `FFMETADATA1` chapters:**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/assemble.py" \
       --workspace "<CHAPTER_DIR>" --quality final
   ```
2. Audit Gate C metrics (`assembly_report.json`), commit mastered concepts and locked symbol colors to `<CHAPTER_DIR>/../book_memory.json`, and deliver `05_output/lecture_final.mp4` (**HITL CP-3**), supporting grounded Q&A and surgical single-scene rebuilds.

---

## Progressive-Disclosure References (Loaded On Demand)

- `references/3b1b_style_spec.md` — Empirical pacing, 7-act inversion, `_C` palette, spoken-math rules (Stage 2, Stage 5)
- `references/storyboard_schema.md` — Shared Pydantic v2 IR & manifest contracts (Stage 1, Stage 2)
- `references/lecture_kit_api.md` — `lecture_kit.py` API, asset payloads & RITL-DOC recipes (Stage 4, Stage 5)
- `references/qa_rubric.md` — 3-Gate QA rubric & repair loop criteria (Stage 5, Stage 6)
