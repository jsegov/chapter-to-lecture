---
name: chapter-to-lecture
description: >-
  Convert textbook chapter photos or PDFs into standalone 18-26 minute
  3Blue1Brown-style YouTube lecture videos locally (1080p30 H.264/AAC MP4 with
  chapter markers and captions) using TeX-free ManimCE CinemaKit v2, Gemini 3.8 Flash TTS,
  BookVisualBible / gemini-nano-banana-3 editorial plates, Playwright/D2/Matplotlib cards &
  html_motion stingers, and FFmpeg. Use when the user uploads textbook pages or a PDF and asks
  to create, plan, inspect, edit, or re-render a video lecture.
license: MIT
compatibility: >-
  Requires local uv, ffmpeg/ffprobe, local Chrome (or Playwright chromium-headless-shell),
  GEMINI_API_KEY (for Stage 3 audio and optional Stage 4 gemini-nano-banana-3 editorial plates; zero GCP/MCP required),
  and cairo/pango dev libraries on macOS/Linux.
---

# Chapter-to-Lecture Execution Playbook

Convert raw textbook chapter photos or PDFs into a standalone, YouTube-ready **`1920×1080 @ 30fps` H.264/AAC `.mp4`** subject lecture (`05_output/lecture_final.mp4`) with embedded `FFMETADATA1` chapter markers and `.srt`/`.vtt` captions — 100% locally with zero TeX Live, zero Docker, zero MCP, and zero separate CLI.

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
- Multi-chapter memory, canonical voice lock & book style lock: `./lectures/<book_id>/book_memory.json` (`<CHAPTER_DIR>/../book_memory.json`), canonical `./lectures/<book_id>/voice_config.json` (+ `voice_preview.wav`, referenced by `book_memory.json.voice_config_ref` and mirrored into `<CHAPTER_DIR>/03_audio/`), and canonical `./lectures/<book_id>/visual_bible.json` + `./lectures/<book_id>/visual_bible/` (referenced by `book_memory.json.visual_bible_ref`).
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
   *(For offline Stages 0–2 verification before exporting `GEMINI_API_KEY`, pass `--allow-missing-api-key` to validate all 7 local/runtime/Playwright/Typst/D2 checks.)*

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

## Stage 2 — Pedagogical Direction (**HITL CP-1**), Book Visual Bible & Storyboard Compilation

- Load [`references/3b1b_style_spec.md`](./references/3b1b_style_spec.md), [`references/storyboard_schema.md`](./references/storyboard_schema.md), and [`references/visual_craft_and_genmedia.md`](./references/visual_craft_and_genmedia.md) (when planning `editorial_standard` visuals).
- Inspect `<CHAPTER_DIR>/../book_memory.json` (if present) for **`learner_profile`** (`background_level`, `goal`, `preferred_runtime_band_min` defaulting to `(18, 26)`, `known_concepts`, `focus_requests` — use it to calibrate depth/register, e.g., silently omit trivial Python boilerplate for `practitioner_engineer`), prior mastered concepts, `voice_config_ref`, `visual_bible_ref`, and locked `global_symbol_color_ledger` hex colors (recording any notation collisions).
- Draft `<CHAPTER_DIR>/02_pedagogy/lesson_outline.md` using the V3/V4 CP-1 template:
  - **Subject-First Framing & Prerequisite Audit:** Extract a timeless **Subject Title** (never `"Chapter N"`), a 1-sentence **Winston Empowerment Promise**, **3–4 Essential Questions**, and prerequisite treatment (`KNOWN` / `RECAP_INLINE` / `PRE_TRAINING_PRIMER`).
  - **3-Tier Closure Triage (*Explain Completely OR Omit Silently*):**
    - **Tier 1 — Core Causal Link (`2.5–5.0 min` each):** Load-bearing spine taught via the **4-Beat Causal Link Law** (*Feel Naive Failure -> Derive Fix from Exact Crack -> Stress-Test to Breaking Point -> Extend to Sibling*, plus Muller refutation).
    - **Tier 2 — Fence Extension / Structural Sibling (`45–90s` each):** Neighbor tools or boundary conditions explained completely right there by the exact broken assumption they fix (Winston's *Building a Fence*).
    - **Tier 3 — Silent Omission (`0` spoken mentions -> internal `omitted_topics[]`):** Routine code listings, operational checklists, algebraic plumbing, or redundant tables recorded silently for provenance and NEVER mentioned, teased, or signposted in narration or visuals.
  - **Standalone YouTube Runtime, Opening & Visual Hygiene:** Target **`18–26 min` (`6–9` focused scenes)** for 3–5 core pillars; open cold with a **60–120s Subject-First Stage-Setting Opening** (Empowerment Promise + subject stakes + 3–4 essential questions -> concrete human scenario introduced naturally, zero spoken `"Chapter N"` / page / figure / internal trace-ID leaks), subtle visual-only `.card-citation` (`source_citation`) on source-grounded HTML cards ONLY, **ZERO spoken book/author shoutouts and ZERO `"Further Reading"` end cards anywhere in the video** (enforced by `L11b`/`L11e` across **ALL beats including the final beat of the final scene** — credit books/authors in the **YouTube description** and end cleanly on a crisp subject-mastery synthesis/takeaway), **5-Altitude Progressive Deepening**, **anti-slide-deck visual mix** (`manim_card <= 40%` runtime, `<= 2` consecutive card scenes, `<= 75w`/card excluding `source_citation`), and canonical `_C` symbol color locks (`<= 4` active colors/frame).
  - **Mandatory V3.1 Pedagogical Craft Laws (Enforce in Every Scene):**
    - **Formula -> Plain-Intuition Double-Read:** **EVERY formula introduced in a lecture MUST be read twice** — first in crisp natural symbols, then immediately translated part-by-part (numerator, denominator, and whole ratio/relationship) into plain everyday intuition so viewers internalize *what it means* without memorizing symbols.
    - **Unhurried Concrete Operational Scale Calibration:** When introducing scoring bands, decision thresholds, or metric cutoffs, **slow down and walk through each band on a visual ruler/gauge tied to concrete real-world engineering decisions** — never rattle off cutoffs in one rushed sentence.
    - **No Unpacked Name-Drops:** **Never drop a company, paper, or real-world case study in a throwaway 1-sentence clause.** Either unpack what they actually built/did and what they discovered (`>= 2–3` concrete sentences showing the mechanism) OR omit the name and teach the engineering phenomenon directly.
- **Book Visual Bible Bootstrap (Once Per Book, `~$0.20` when `visual_tier == "editorial_standard"` & `GEMINI_API_KEY` set):**
  - If `<BOOK_DIR>/visual_bible.json` does not yet exist and `visual_tier == "editorial_standard"` (with `GEMINI_API_KEY` exported), generate the 4-plate master style pack (`obsidian_isometric_minimal`) and inspect `<BOOK_DIR>/visual_bible/style_contact_sheet.png` via `view_file` for CP-1 review:
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
        --book-dir "<BOOK_DIR>" --init-book --json
    ```
  - *(Offline / `--no-genmedia` / `deterministic_pro` runs skip this at `$0.00`.)*
- **HITL Checkpoint CP-1 (MANDATORY STOP — Highest Leverage):**
  - Present `lesson_outline.md` (Subject Title, Empowerment Promise, runtime budget, Standalone Scope & Silent-Omission Table, prerequisites, running example, scene roadmap, palette, and `<BOOK_DIR>/visual_bible/style_contact_sheet.png` if generated) and wait for explicit approval or steering before compiling `director_storyboard.json` or spending TTS/GenMedia budget. **Do NOT present a narrator voice choice menu at CP-1** — the plugin automatically uses **`Whiteboard Peer Educator`** (`whiteboard-peer`), persisted per book.
  - On CP-1 approval of the visual bible, lock it at `$0`:
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
        --book-dir "<BOOK_DIR>" --approve --json
    ```
- After CP-1 approval:
  - Write `<CHAPTER_DIR>/02_pedagogy/director_storyboard.json` (populating silent internal `omitted_topics[]`, optional muted corner `source_citation` on HTML cards, and applying **Patrick Winston's Cold-Outsider Test** aloud so a cold YouTube viewer with no book understands every noun, example, and metric completely).
  - Run deterministic pedagogical, pacing, schema, spoken-craft, anti-slide-deck, visual-cadence, math, and standalone self-containment linter (**`L01`–`L12`**, writes `02_pedagogy/storyboard_lint_report.json`) and iterate until exit `0`:
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/lint_storyboard.py" \
        --workspace "<CHAPTER_DIR>" --strict --json
    ```
    *(Enforces V3.1 standalone self-containment `L11` — including zero spoken book/author shoutouts and zero `"Further Reading"` end cards across all beats — plus V4 `L12` anti-box-spam cadence warnings, silent `omitted_topics[]` provenance `L01`, multi-beat chunks, varied pause tiers, positive spoken-craft metrics, and anti-slide-deck card caps. Omit `--strict` only if intentional non-blocking warnings are documented.)*

---

## Stage 3 — Audio-First Narration, QA, Alignment & Cached Music

Confirm `GEMINI_API_KEY` is exported in the environment before running Stage 3.

1. **Synthesize multi-beat Goldilocks TTS chunks, run 5-point Audio QA (with Check #4b & split quietness) & frame-quantized (`fps=30`) word alignment:**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/tts_align.py" \
       --workspace "<CHAPTER_DIR>" --scenes all --mode standard
   ```
   - **Automatic Narrator Resolution (Zero User Prompts):** If `<BOOK_DIR>/voice_config.json` or `book_memory.json.voice_config_ref` already exists, `tts_align.py` inherits it automatically (mirroring into `<CHAPTER_DIR>/03_audio/`). Otherwise on a live first chapter it automatically provisions **`Whiteboard Peer Educator`** (`whiteboard-peer` Gemini Voice Design preset, `~$0.01–$0.02` once per book, `$0` synthesis surcharge thereafter) and persists canonically to `<BOOK_DIR>/voice_config.json` (+ `voice_preview.wav`) and `<CHAPTER_DIR>/03_audio/voice_config.json`. In `--dry-run` or offline mode without `GEMINI_API_KEY`, it falls back cleanly to prebuilt `Sadaltager` (zero disk write during `--dry-run`).
   - Outputs `<BOOK_DIR>/voice_config.json` (when `book_memory.json` exists), `<CHAPTER_DIR>/03_audio/voice_config.json`, SHA-256 cached `03_audio/<scene_id>/<short_hash>.{wav,qa.json}`, and `03_audio/<scene_id>_audio_manifest.json`.
   - Enforces Stage 3 Audio QA bounds: `chunk_wpm [135, 225]` (`125` in `dense_math_mode`), `active_wpm [150, 255]` (`140` in `dense_math_mode`), WER `<= 8.0%`, **Check #4b** acoustic boundary-speech guard (`tail_active_speech_s <= 0.60s` & `head_active_speech_s <= 0.60s`), and internal multi-beat split quietness (`<= -36 dBFS` via adaptive RMS silence-valley search).
   - **Silent Power-User CLI Overrides & Voice Management:** `--adopt-voice-id <voice_...>` (`$0` adoption of an existing stored voice), `--voice-design-preset whiteboard-peer|crisp-seminar`, `--voice Sadaltager|Sulafat|Charon`, `--design-voice "<prompt>"`, `--remix-from <voice_id|prebuilt>`, `--voice-gender male|female|neutral`, `--list-voices` (shows `N/200` quota), `--delete-voice <voice_id>`, `--audition-text "<text>"`, `--omit-language-on-synth`, `--no-auto-recover-voice`; workflow flags: `--mode flex|batch`, `--aligner gemini-transcribe-1|faster-whisper|mms-fa`, `--bootstrap-voice`, `--dry-run`, `--scenes <id1,id2>`.

2. **Build act-aligned background music bed from cached `lyria-4` stems (or omit with `--no-music`):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/music_bed.py" \
       --workspace "<CHAPTER_DIR>"
   ```
   - Generates missing `lyria-4` mood stems (`curiosity`, `build`, `derivation`, `resolution`) once into persistent local app data and reuses them at `$0` across lectures. Pass `--no-music` for voice-only lectures or `--force-regenerate` to refresh cached stems.

---

## Stage 4 — Unified Asset Pre-Pass (`render_assets.py` & Gate B.5)

- Load [`references/lecture_kit_api.md`](./references/lecture_kit_api.md) and [`references/visual_craft_and_genmedia.md`](./references/visual_craft_and_genmedia.md) for all 6 `AssetProducer` payload schemas (`html_card`, `d2_diagram`, `mpl_chart`, plus V4 `editorial_plate`, `icon_emblem`, and `html_motion`).
- Compile all declared `scenes[].assets[]` into SHA-256 cached 3× transparent RGBA PNGs / `30fps` CFR MP4 clips + `AssetAnchorsManifest` (`<asset_id>.anchors.json` + `asset_index.json`) under `<CHAPTER_DIR>/04_scenes/<scene_id>/assets/`:
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_assets.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --json
  ```
  - **`editorial_plate` / `icon_emblem`:** Style-locked native `gemini-nano-banana-3` (`v1beta`, `GEMINI_API_KEY`-only, zero GCP/MCP, zero baked text, single RGBA or 2–3 pixel-registered layers) -> 5-stage deterministic unification baker (pre-comp `1 / saturation_boost`) -> **Gate B.5** automated QA (`0` OCR words, gamut `>= 0.82`, `mean_luma <= 0.34`, `black_floor <= 0.045`, side-by-side VLM cohesion `>= 4.0 / 5.0`, max 2 critique retries -> deterministic `GlassCard + SafeIcon` fallback). Optional flags: `--batch` (`flex` 50% discount), `--no-genmedia` / `--visual-tier deterministic_pro` (`$0` visual API), `--skip-vlm-qa`, `--visual-bible <path>`.
  - **`html_motion`:** Local Playwright Chrome/Edge CDP virtual-clock capture (`window.__ctlSetTime(t_s)`) producing `$0` `30fps` CFR H.264/bt709 MP4 clips (`act_stinger`, `animated_code_diff`) + RGBA keyframes for draft preview (zero Node/Remotion).
- Inspect JSON stdout for any `CardOverflowError`, `MissingAnchorError`, or Gate B.5 fallback notices before writing Manim scenes.

---

## Stage 5 — `CinemaKit` v2 Scene Authoring, Draft Visual QA (**HITL CP-2**) & Final 1080p30 Render

- Load [`references/lecture_kit_api.md`](./references/lecture_kit_api.md), [`references/visual_craft_and_genmedia.md`](./references/visual_craft_and_genmedia.md), and [`references/qa_rubric.md`](./references/qa_rubric.md).
- For each scene `<scene_id>`:
  1. Read `<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json` and `<CHAPTER_DIR>/04_scenes/<scene_id>/assets/*.anchors.json`.
  2. Write `<CHAPTER_DIR>/04_scenes/<scene_id>/scene.py` subclassing `LectureScene` from `lecture_kit` — using obsidian ambient mood backdrops (`self.camera.background_image`), `CinemaKit` v2 (`GlassCard`, `MetricStatCard`, `CalloutBanner`, `HeaderBar`/`swap_header`, `EditorialFrame`/`load_editorial_frame`/`overlay_layer`, `SafeIcon` [96 Lucide `VMobject`s], `StageGlow`, `Ease.*`, `enter`/`exit_mob`/`stagger_enter`, `wait_to`, `camera_push`/`camera_reset`, `mount_video_slot`, and `self.sfx(...)`).
  3. **Automatic `PostToolUse` AST Gate (`hooks.json`):** Every write/edit to `04_scenes/<scene_id>/scene.py` automatically runs `lint_scene.py --hook` (`CTL001`–`CTL016`). Fix all reported errors immediately; optionally verify standalone with explicit manifest parity:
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
- **Final Production Render (`1080p30`, isolated `.manim_media/final_1080p30/`, single-pass Step 4 post-production):**
  - Step 4 runs in one canonical FFmpeg pass: `eq=saturation` (default `1.30`) -> opt-in `final`-only planar-RGB (`gbrp`) soft optical bloom (`--enable-bloom` / `project.config.enable_bloom`) -> `video_overlays.json` compositing at untouched `1.00×` saturation -> `#030509` edge dip fades (`--edge-dip-s` / `--edge-fade-in` / `--edge-fade-out`, default `0.30s`).
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_scene.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --quality final --workers 3 --json
  ```

---

## Stage 6 — Micro-SFX Mixing, Lossless FFmpeg Assembly, Memory Commit & **HITL CP-3**

1. **Overrun-reconciled audio mastering (`-14 LUFS`, sidechain ducking, NumPy D-minor studio micro-SFX bus + D5+A5 Pause & Ponder chime) + lossless `-c:v copy` concat + captions (`.srt`/`.vtt`) + `FFMETADATA1` chapters:**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/assemble.py" \
       --workspace "<CHAPTER_DIR>" --quality final
   ```
   *(Optional flags: `--no-music`, `--no-ponder-chime`, `--no-sfx`, `--strict-timing`, `--dry-run`, `--target-lufs -14.0`, `--target-tp -1.0`.)*

2. **Gate C Audit & Multi-Chapter Memory Commit:**
   - Audit `<CHAPTER_DIR>/05_output/assembly_report.json` against [`references/qa_rubric.md`](./references/qa_rubric.md) Gate C (`used_stream_copy == true`, loudness, micro-SFX density/sync, chapters, caption counts).
   - Update `<CHAPTER_DIR>/../book_memory.json` with newly mastered concepts, visual metaphors, `voice_config_ref`, `visual_bible_ref`, and locked symbol colors, then validate:
     ```bash
     UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
       uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/schemas.py" validate book_memory \
         "<CHAPTER_DIR>/../book_memory.json" --json
     ```

3. **HITL Checkpoint CP-3 (Delivery, Grounded Q&A & Surgical Single-Scene Revisions):**
   - Present `05_output/lecture_final.mp4`, `05_output/captions.{srt,vtt}`, YouTube chapter timestamps (plus a ready-to-paste YouTube description credit for the source book/authors, since zero spoken book shoutouts or `"Further Reading"` end cards appear in the video), and API cost summary from `project.json`.
   - For follow-up Q&A, resolve timestamps through `director_storyboard.json` + `source_grounding.source_pages`.
   - **Targeted Surgical Edits (SHA-256 Cache-Preserving):**
     - *Visual-only edit in Scene N:* edit `04_scenes/<scene_id>/scene.py` -> `render_scene.py --workspace "<CHAPTER_DIR>" --scenes <scene_id> --quality final` -> `assemble.py --workspace "<CHAPTER_DIR>" --quality final` (`0` TTS calls, `0` asset rebuilds).
     - *Asset-card / plate edit in Scene N:* update `assets[]` in `director_storyboard.json` -> `render_assets.py --workspace "<CHAPTER_DIR>" --scenes <scene_id>` -> `render_scene.py --scenes <scene_id> --quality final` -> `assemble.py --quality final`.
     - *Narration edit in Scene N:* update beat in `director_storyboard.json` -> `lint_storyboard.py --workspace "<CHAPTER_DIR>" --json` -> `tts_align.py --workspace "<CHAPTER_DIR>" --scenes <scene_id>` (regenerates ONLY modified SHA-256 chunks; anchor-only moves cost `$0`) -> `render_scene.py --scenes <scene_id> --quality final` -> `assemble.py --quality final`.

---

## Progressive-Disclosure References (Load On Demand)

- [`references/3b1b_style_spec.md`](./references/3b1b_style_spec.md) — `style_spec_3b1b_v3`: Standalone YouTube Subject Contract (`18–26 min`, `6–9` scenes), Closure Principle (*Explain Completely OR Omit Silently*), 4-Beat Causal Link Law, **Mandatory Formula -> Plain-Intuition Double-Read**, **Unhurried Concrete Operational Scale Calibration**, **No Unpacked Name-Drops**, zero spoken book shoutouts / `"Further Reading"` end cards, Winston Cold-Outsider Test, Subject-First Stage-Setting, 5-Altitude Wave, 7-Act Inversion, anti-slide-deck & V4 obsidian surface/cadence rules, style maps & canonical `_C` palette (Stage 2, Stage 5)
- [`references/storyboard_schema.md`](./references/storyboard_schema.md) — Locked Pydantic v2 `StrictModel` JSON contracts (`BookVisualBible`, `VideoOverlayManifest`, `SfxEventManifest`, V4 `ProjectConfig` fields, `omitted_topics[]`, `act0_stage_setting`, `source_citation`), CP-1 outline template, `L01`–`L12` lint codes, SHA-256 DAG nodes (Stage 1, Stage 2)
- [`references/lecture_kit_api.md`](./references/lecture_kit_api.md) — `lecture_kit.py` & `CinemaKit` v2 full API (`SafeIcon`, `GlassCard`, `MetricStatCard`, `CalloutBanner`, `HeaderBar`, `EditorialFrame`, `StageGlow`, `Ease.*`, `mount_video_slot`, `sfx`, orthogonal D2 `card.trace_route(...)`), HTML/D2/Matplotlib/GenMedia/Motion `render_assets.py` payloads, `CTL001`–`CTL016` AST rules, RITL-DOC recipes (Stage 4, Stage 5)
- [`references/visual_craft_and_genmedia.md`](./references/visual_craft_and_genmedia.md) — V4 `editorial_standard` & `deterministic_pro` visual craft guide: `BookVisualBible` (`visual_bible.py`), native `gemini-nano-banana-3` single/multi-layer recipes & 5-stage unification baker, Gate B.5 QA & deterministic fallback, `CinemaKit` v2 + 96 Lucide `SafeIcon`s, Playwright `html_motion` & `video_overlays.json`, planar-RGB `gbrp` bloom, `#030509` edge dips, and D-minor studio micro-SFX bus (Stage 2, Stage 4, Stage 5)
- [`references/qa_rubric.md`](./references/qa_rubric.md) — Multi-Gate QA pass/fail rubric (Gate A `L01`–`L12` + Pedagogical Craft, Gate B.5 GenMedia telemetry/OCR/VLM cohesion `>= 4.0`, Gate B `CTL001`–`CTL016` + BBox + 3×3 VLM Contact Sheet, Gate C Stage 3 Audio QA + Stage 6 Micro-SFX & Lossless Stream Audit) and repair decision tree (Stage 4, Stage 5, Stage 6)
