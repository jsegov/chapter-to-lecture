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

Convert raw textbook chapter photos or PDFs into a YouTube-ready **`1920×1080 @ 30fps` H.264/AAC `.mp4`** lecture (`05_output/lecture_final.mp4`) with embedded `FFMETADATA1` chapter markers, `.srt`/`.vtt` captions, and an optional `companion_study_sheet.md` — 100% locally with zero TeX Live, zero Docker, and zero separate CLI.

---

## 0. Mandatory Path Binding & Workspace Layout

Bind `PLUGIN_ROOT` two directories above `[Skill directory: <SKILL_DIR>]` and keep the `uv` virtual environment outside `$PLUGIN_ROOT` so plugin upgrades stay clean.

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

**Private Workspace Boundary (Strictly Gitignored):**
- Per-chapter workspace: `./lectures/<book_id>/<chapter_id>/` (denoted `<CHAPTER_DIR>` below; NEVER inside `$PLUGIN_ROOT`).
- Multi-chapter memory: `./lectures/<book_id>/book_memory.json` (`<CHAPTER_DIR>/../book_memory.json`).
- Never expand bare `$PLUGIN_DATA/music` in shell commands — `music_bed.py` resolves persistent local app-data caching inside Python.

---

## Stage 0 — Environment Preflight & Capture Normalization (**HITL CP-0**)

1. **Bootstrap-safe preflight (100% stdlib, zero venv build):**
   ```bash
   uv run --no-project python "$SCRIPTS/doctor.py" --preflight --json
   ```
   - If any OS/toolchain check (`platform_python_uv`, `ffmpeg_toolchain`, `native_cairo_pango`, `browser_playwright`, `bundled_fonts`) reports `fail`, stop immediately and present its exact `remediation` command to the user.
   - If only `gemini_api_key` warns, inform the user that Stages 0–2 can proceed immediately (Stage 1 uses host native vision), while `GEMINI_API_KEY` must be exported before Stage 3.

2. **Full runtime verification (syncs `uv.lock` into persistent venv on first run):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/doctor.py" --full --json
   ```

3. **Normalize raw chapter photos or PDF into `<CHAPTER_DIR>/inputs/normalized/`:**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/prep_photos.py" \
       --workspace "<CHAPTER_DIR>" \
       --inputs "<RAW_INPUT_PATHS_OR_DIR>" \
       --book-id "<book_id>" \
       --chapter-id "<chapter_id>" \
       --chapter-title "<Chapter Title>" \
       --json
   ```
   *(Optional flags: `--spread-aspect 1.20`, `--overlap-pct 0.04`, `--pdf-dpi 200`, `--no-split` | `--force-split`, `--force`.)*

4. **HITL Checkpoint CP-0 (Capture Sanity Check):**
   - Inspect `<CHAPTER_DIR>/inputs/normalized/prep_report.json` (normalized page count, 2-page spread splits, blur/glare/resolution warnings).
   - If `has_critical_warnings` is `true` or pages look missing, pause and ask the user whether to retake/re-upload or proceed; if clean, briefly report page count & splits and continue to Stage 1.

---

## Stage 1 — Host Agent Native Vision Ingestion

- Load [`references/storyboard_schema.md`](./references/storyboard_schema.md) before emitting JSON.
- Read `<CHAPTER_DIR>/inputs/normalized/p*.png` directly via native **`view_file`** in batches of **3–4 pages per turn** (zero extra OCR API calls).
- Extract & stitch across page breaks:
  - Populate `source_pages[].printed_page` and flag any gaps in `source_provenance.missing_printed_pages`.
  - Stitch split paragraphs, multi-page code listings, and lists into typed `KnowledgeBlock` objects preserving `provenance.printed_pages`.
  - Decompose every figure/table into `figures[]` with `figure_policy: "redraw_first"`, normalized `[0, 1]` `regions[]`, and complete `extracted_data_or_spec`.
  - Build acyclic `concept_dag` + `implicit_prerequisites` cross-checked against `<CHAPTER_DIR>/../book_memory.json`.
- Write `<CHAPTER_DIR>/01_ingested/chapter_knowledge.json` and human-readable `<CHAPTER_DIR>/01_ingested/chapter.md`, then validate strictly (checks Pydantic v2 `StrictModel`, Kahn DAG acyclicity, referential integrity, and `tex2typst` + `typst.compile()` math dry-run):
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/schemas.py" validate chapter_knowledge \
      "<CHAPTER_DIR>/01_ingested/chapter_knowledge.json" --json
  ```

---

## Stage 2 — Pedagogical Direction (**HITL CP-1**) & Storyboard Compilation

- Load [`references/3b1b_style_spec.md`](./references/3b1b_style_spec.md) and [`references/storyboard_schema.md`](./references/storyboard_schema.md).
- Inspect `<CHAPTER_DIR>/../book_memory.json` (if present) for prior mastered concepts, `voice_config_ref`, and locked `global_symbol_color_ledger` hex colors (recording any notation collisions).
- Draft `<CHAPTER_DIR>/02_pedagogy/lesson_outline.md` using the CP-1 template:
  - Prerequisite audit (`KNOWN` / `RECAP_INLINE` / `PRE_TRAINING_PRIMER`).
  - 5-bucket content triage (`AMPLIFY ~60%`, `KEEP & VISUALIZE ~25%`, `COMPRESS ~15%`, `CUT 0%`, `OFFLOAD -> companion_study_sheet.md`) and adaptive runtime budget.
  - Single persistent running example, canonical `_C` symbol color locks (`<= 4` active colors/frame), and 7-Act Textbook Inversion scene roadmap.
- **HITL Checkpoint CP-1 (MANDATORY STOP — Highest Leverage):**
  - Present `lesson_outline.md` clearly to the user and wait for explicit approval or steering (runtime, cuts/offloads, prerequisites, running example, voice) before compiling `director_storyboard.json` or spending TTS budget.
- After CP-1 approval:
  - Write `<CHAPTER_DIR>/02_pedagogy/director_storyboard.json` and optional `<CHAPTER_DIR>/05_output/companion_study_sheet.md`.
  - Run deterministic pedagogical, pacing, schema, and math linter (`L01`–`L10`, writes `02_pedagogy/storyboard_lint_report.json`) and iterate until exit `0`:
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/lint_storyboard.py" \
        --workspace "<CHAPTER_DIR>" --strict --json
    ```
    *(Omit `--strict` only if intentional non-blocking warnings are documented.)*

---

## Stage 3 — Audio-First Narration, QA, Alignment & Cached Music

Confirm `GEMINI_API_KEY` is exported in the environment before running Stage 3.

1. **Synthesize Goldilocks TTS chunks, run 5-point Audio QA & frame-quantized (`fps=30`) word alignment:**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/tts_align.py" \
       --workspace "<CHAPTER_DIR>" --scenes all --mode standard
   ```
   - Outputs `03_audio/voice_config.json`, SHA-256 cached `03_audio/<scene_id>/<short_hash>.{wav,qa.json}`, and `03_audio/<scene_id>_audio_manifest.json`.
   - Useful flags: `--mode flex` or `--mode batch` (discounted throughput), `--aligner gemini-transcribe-1|faster-whisper|mms-fa`, `--bootstrap-voice` (lock voice before batching), `--dry-run`, `--scenes <id1,id2>`.

2. **Build act-aligned background music bed from cached `lyria-4` stems (or omit with `--no-music`):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/music_bed.py" \
       --workspace "<CHAPTER_DIR>"
   ```
   - Generates missing `lyria-4` mood stems (`curiosity`, `build`, `derivation`, `resolution`) once into persistent local app data and reuses them at `$0` across lectures. Pass `--no-music` for voice-only lectures or `--force-regenerate` to refresh cached stems.

---

## Stage 4 — Build-Time Local Asset Pre-Pass (`render_assets.py`)

- Load [`references/lecture_kit_api.md`](./references/lecture_kit_api.md) for exact HTML card, D2, and Matplotlib payload schemas.
- Compile all declared `scenes[].assets[]` into SHA-256 cached 3× transparent RGBA PNGs + `AssetAnchorsManifest` (`<asset_id>.anchors.json` + `asset_index.json`) under `<CHAPTER_DIR>/04_scenes/<scene_id>/assets/`:
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_assets.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --json
  ```
- Inspect JSON stdout for any `CardOverflowError` or `MissingAnchorError` and fix asset specs before writing Manim scenes.

---

## Stage 5 — ManimCE Scene Authoring, Draft Visual QA (**HITL CP-2**) & Final 1080p30 Render

- Load [`references/lecture_kit_api.md`](./references/lecture_kit_api.md) and [`references/qa_rubric.md`](./references/qa_rubric.md).
- For each scene `<scene_id>`:
  1. Read `<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json` and `<CHAPTER_DIR>/04_scenes/<scene_id>/assets/*.anchors.json`.
  2. Write `<CHAPTER_DIR>/04_scenes/<scene_id>/scene.py` subclassing `LectureScene` from `lecture_kit`.
  3. **Automatic `PostToolUse` AST Gate (`hooks.json`):** Every write/edit to `04_scenes/<scene_id>/scene.py` automatically runs `lint_scene.py --hook` (`CTL001`–`CTL012`). Fix all reported errors immediately; optionally verify standalone with explicit manifest parity:
     ```bash
     uv run --no-project python "$SCRIPTS/lint_scene.py" \
       "<CHAPTER_DIR>/04_scenes/<scene_id>/scene.py" \
       --audio-manifest "<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json" --json
     ```
- **Draft Render (`480p15`, isolated `.manim_media/draft_480p15/`) + Programmatic BBox Gate + 3×3 Contact Sheet:**
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_scene.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --quality draft --workers 3 --json
  ```
- **Gate B Visual QA Loop (Max 3 Repair Iterations / Scene):**
  - Inspect `<CHAPTER_DIR>/04_scenes/<scene_id>/geometry_report.json` (`passed == true`, `0` errors) and view `<CHAPTER_DIR>/04_scenes/<scene_id>/qa_contact_sheet.png` via `view_file` against [`references/qa_rubric.md`](./references/qa_rubric.md).
  - Use any `docstring_hint` returned by `render_scene.py` and the RITL-DOC recipes in [`references/lecture_kit_api.md`](./references/lecture_kit_api.md) to repair layout, timing, or API issues and re-render only affected scenes.
- **HITL Checkpoint CP-2 (Optional 480p15 Draft Review):**
  - Offer a fast preview assembly (`assemble.py --workspace "<CHAPTER_DIR>" --quality draft --fast-draft` -> `05_output/lecture_draft.mp4`) and contact-sheet summary before committing CPU to 1080p30.
- **Final Production Render (`1080p30`, isolated `.manim_media/final_1080p30/`, single-pass `eq=saturation=1.30`):**
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_scene.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --quality final --workers 3 --json
  ```

---

## Stage 6 — Lossless FFmpeg Assembly, Memory Commit & **HITL CP-3**

1. **Overrun-reconciled audio mastering (`-14 LUFS`, sidechain ducking) + lossless `-c:v copy` concat + captions (`.srt`/`.vtt`) + `FFMETADATA1` chapters:**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/assemble.py" \
       --workspace "<CHAPTER_DIR>" --quality final
   ```
   *(Optional flags: `--no-music`, `--no-ponder-chime`, `--strict-timing`, `--dry-run`, `--target-lufs -14.0`, `--target-tp -1.0`.)*

2. **Gate C Audit & Multi-Chapter Memory Commit:**
   - Audit `<CHAPTER_DIR>/05_output/assembly_report.json` against [`references/qa_rubric.md`](./references/qa_rubric.md) Gate C (`used_stream_copy == true`, loudness, sync delta, chapters, caption counts).
   - Update `<CHAPTER_DIR>/../book_memory.json` with newly mastered concepts, visual metaphors, `voice_config_ref`, and locked symbol colors, then validate:
     ```bash
     UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
       uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/schemas.py" validate book_memory \
         "<CHAPTER_DIR>/../book_memory.json" --json
     ```

3. **HITL Checkpoint CP-3 (Delivery, Grounded Q&A & Surgical Single-Scene Revisions):**
   - Present `05_output/lecture_final.mp4`, `05_output/captions.{srt,vtt}`, optional `05_output/companion_study_sheet.md`, chapter timestamps, and API cost summary from `project.json`.
   - For follow-up Q&A, resolve timestamps through `director_storyboard.json` + `source_grounding.source_pages`.
   - **Targeted Surgical Edits (SHA-256 Cache-Preserving):**
     - *Visual-only edit in Scene N:* edit `04_scenes/<scene_id>/scene.py` -> `render_scene.py --workspace "<CHAPTER_DIR>" --scenes <scene_id> --quality final` -> `assemble.py --workspace "<CHAPTER_DIR>" --quality final` (`0` TTS calls, `0` asset rebuilds).
     - *Asset-card edit in Scene N:* update `assets[]` in `director_storyboard.json` -> `render_assets.py --workspace "<CHAPTER_DIR>" --scenes <scene_id>` -> `render_scene.py --scenes <scene_id> --quality final` -> `assemble.py --quality final`.
     - *Narration edit in Scene N:* update beat in `director_storyboard.json` -> `lint_storyboard.py --workspace "<CHAPTER_DIR>" --json` -> `tts_align.py --workspace "<CHAPTER_DIR>" --scenes <scene_id>` (regenerates ONLY modified SHA-256 chunks; anchor-only moves cost `$0`) -> `render_scene.py --scenes <scene_id> --quality final` -> `assemble.py --quality final`.

---

## Progressive-Disclosure References (Load On Demand)

- [`references/3b1b_style_spec.md`](./references/3b1b_style_spec.md) — Empirical pacing, 7-Act Textbook Inversion, 7-domain translation matrix, spoken-math rules, canonical `_C` palette (Stage 2, Stage 5)
- [`references/storyboard_schema.md`](./references/storyboard_schema.md) — Locked Pydantic v2 `StrictModel` JSON contracts, CP-1 outline template, `L01`–`L10` lint codes, SHA-256 DAG nodes (Stage 1, Stage 2)
- [`references/lecture_kit_api.md`](./references/lecture_kit_api.md) — `lecture_kit.py` full API, HTML/D2/Matplotlib `render_assets.py` payloads, `CTL001`–`CTL012` AST rules, RITL-DOC recipes (Stage 4, Stage 5)
- [`references/qa_rubric.md`](./references/qa_rubric.md) — 3-Gate QA pass/fail rubric (Pedagogy, BBox + 3×3 VLM Contact Sheet, Audio/Mix) and repair decision tree (Stage 5, Stage 6)
