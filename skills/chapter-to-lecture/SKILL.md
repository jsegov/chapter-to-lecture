---
name: chapter-to-lecture
description: >-
  Convert textbook chapter photos or PDFs into standalone 18-26 minute
  3Blue1Brown-style YouTube lecture videos locally (1080p30 H.264/AAC MP4 with
  chapter markers, captions, and youtube_publish_pack.md) using TeX-free ManimCE
  CinemaKit v2 + ParallaxDiorama, co-equal offline Playwright WebScene (pure-MIT/ISC
  vendor pack), Gemini 3.8 Flash TTS, BookVisualBible / gemini-nano-banana-3 plates
  (gemini-decision-2 + gemini-helium Gate B.5), D2/Matplotlib/HTML assets, and FFmpeg.
  Use when the user uploads textbook pages or a PDF and asks to create, plan, inspect,
  edit, or re-render a video lecture.
license: MIT
compatibility: >-
  Requires local uv, ffmpeg/ffprobe, local Chrome (or Playwright chromium-headless-shell),
  GEMINI_API_KEY (for Stage 3 audio and optional Stage 4 gemini-nano-banana-3 plates +
  gemini-decision-2/gemini-helium QA; zero GCP/MCP/Node.js required), and cairo/pango dev
  libraries on macOS/Linux.
---

# Chapter-to-Lecture Execution Playbook

Convert raw textbook chapter photos or PDFs into a standalone, YouTube-ready **`1920×1080 @ 30fps` H.264/AAC `.mp4`** subject lecture (`05_output/lecture_final.mp4`) with embedded `FFMETADATA1` chapter markers, `.srt`/`.vtt` captions, and `05_output/youtube_publish_pack.md` — 100% locally with zero TeX Live, zero Node.js, zero Docker, zero MCP, and zero separate CLI.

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
   *(For offline Stages 0–2 verification before exporting `GEMINI_API_KEY`, pass `--allow-missing-api-key` to validate all local/runtime/Playwright/Typst/D2 checks plus `bundled_v4_assets` and `bundled_v5_webscene_assets` [`ctl_tokens.json`, MIT/ISC vendor SHA-256, and 6 `web_scenes/*.html` templates].)*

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

- Load [`references/3b1b_style_spec.md`](./references/3b1b_style_spec.md), [`references/storyboard_schema.md`](./references/storyboard_schema.md), [`references/visual_craft_and_genmedia.md`](./references/visual_craft_and_genmedia.md) (for `editorial_standard` visuals), and [`references/web_scene_api.md`](./references/web_scene_api.md) (when planning `scene_engine: "web"` scenes).
- Inspect `<CHAPTER_DIR>/../book_memory.json` (if present) for **`learner_profile`** (`background_level`, `goal`, `preferred_runtime_band_min` defaulting to `(18, 26)`, `known_concepts`, `focus_requests` — use it to calibrate depth/register, e.g., silently omit trivial Python boilerplate for `practitioner_engineer`), prior mastered concepts, `voice_config_ref`, `visual_bible_ref`, and locked `global_symbol_color_ledger` hex colors (recording any notation collisions).
- Draft `<CHAPTER_DIR>/02_pedagogy/lesson_outline.md` using the CP-1 template:
  - **Subject-First Framing & Prerequisite Audit:** Extract a timeless **Subject Title** (never `"Chapter N"`), a 1-sentence **Winston Empowerment Promise**, **3–4 Essential Questions**, and prerequisite treatment (`KNOWN` / `RECAP_INLINE` / `PRE_TRAINING_PRIMER`).
  - **3-Tier Closure Triage (*Explain Completely OR Omit Silently*):**
    - **Tier 1 — Core Causal Link (`2.5–5.0 min` each):** Load-bearing spine taught via the **4-Beat Causal Link Law** (*Feel Naive Failure -> Derive Fix from Exact Crack -> Stress-Test to Breaking Point -> Extend to Sibling*, plus Muller refutation).
    - **Tier 2 — Fence Extension / Structural Sibling (`45–90s` each):** Neighbor tools or boundary conditions explained completely right there by the exact broken assumption they fix (Winston's *Building a Fence*).
    - **Tier 3 — Silent Omission (`0` spoken mentions -> internal `omitted_topics[]`):** Routine code listings, operational checklists, algebraic plumbing, or redundant tables recorded silently for provenance and NEVER mentioned, teased, or signposted in narration or visuals.
  - **Standalone YouTube Runtime, Cinema Motion & Visual Engine Mix:** Target **`18–26 min` (`6–9` focused scenes)** for 3–5 core pillars; open cold with a **60–120s Subject-First Stage-Setting Opening** (Empowerment Promise + subject stakes + 3–4 essential questions -> concrete human scenario introduced naturally, zero spoken `"Chapter N"` / page / figure / internal trace-ID leaks), subtle visual-only `.card-citation` (`source_citation`) on source-grounded HTML cards ONLY, **ZERO spoken book/author shoutouts and ZERO `"Further Reading"` end cards anywhere in the video** (enforced by `L11b`/`L11e` across **ALL beats including the final beat** — credit books/authors in `05_output/youtube_publish_pack.md` / YouTube description and end cleanly on subject-mastery synthesis), **5-Altitude Progressive Deepening**, **V5 Cinema Motion Grammar** (`shot_type`, `transition_in`, `camera_move`, `carry_objects`, `word_cues`, `SPLIT_STAGE_COMPARE <= 20%`, `carry_morph >= 40%`, `fade_clear <= 20%`, unboxed `ParallaxDiorama`), **co-equal `scene_engine: "manim" | "web"`** selection (`web_scene_template` for 3D orbits, KaTeX/Flubber morphs, `@xterm/xterm` replays, trace streams, or `act_stinger_v2`), **anti-slide-deck caps** (`manim_card <= 40%` runtime, `<= 2` consecutive card scenes, `<= 75w`/card excluding `source_citation`), and canonical `_C` / `ctl_tokens.json` symbol color locks (`<= 4` active colors/frame).
  - **Mandatory Pedagogical Craft Laws (Enforce in Every Scene):**
    - **Formula -> Plain-Intuition Double-Read:** **EVERY formula introduced in a lecture MUST be read twice** — first in crisp natural symbols, then immediately translated part-by-part (numerator, denominator, and whole ratio/relationship) into plain everyday intuition so viewers internalize *what it means* without memorizing symbols.
    - **Unhurried Concrete Operational Scale Calibration:** When introducing scoring bands, decision thresholds, or metric cutoffs, **slow down and walk through each band on a visual ruler/gauge tied to concrete real-world engineering decisions** — never rattle off cutoffs in one rushed sentence.
    - **No Unpacked Name-Drops:** **Never drop a company, paper, or real-world case study in a throwaway 1-sentence clause.** Either unpack what they actually built/did and what they discovered (`>= 2–3` concrete sentences showing the mechanism) OR omit the name and teach the engineering phenomenon directly.
- **Book Visual Bible Bootstrap (Once Per Book, `~$0.20` when `visual_tier == "editorial_standard"` & `GEMINI_API_KEY` set):**
  - If `<BOOK_DIR>/visual_bible.json` does not yet exist and `visual_tier == "editorial_standard"` (with `GEMINI_API_KEY` exported), generate the 4-plate master style pack (`obsidian_isometric_minimal`, defaulting to `thinking_level="medium"`; pass `--thinking-level high` for hero books) and inspect `<BOOK_DIR>/visual_bible/style_contact_sheet.png` via `view_file` for CP-1 review:
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
        --book-dir "<BOOK_DIR>" --init-book --json
    ```
  - *(Offline / `--no-genmedia` / `deterministic_pro` runs skip this at `$0.00`.)*
- **HITL Checkpoint CP-1 (MANDATORY STOP — Highest Leverage):**
  - Present `lesson_outline.md` (Subject Title, Empowerment Promise, runtime budget, Standalone Scope & Silent-Omission Table, prerequisites, running example, scene roadmap with `scene_engine`, palette, and `<BOOK_DIR>/visual_bible/style_contact_sheet.png` if generated) and wait for explicit approval or steering before compiling `director_storyboard.json` or spending TTS/GenMedia budget. **Do NOT present a narrator voice choice menu at CP-1** — the plugin automatically uses **`Whiteboard Peer Educator`** (`whiteboard-peer`), persisted per book.
  - On CP-1 approval of the visual bible, lock it at `$0`:
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
        --book-dir "<BOOK_DIR>" --approve --json
    ```
- After CP-1 approval:
  - Write `<CHAPTER_DIR>/02_pedagogy/director_storyboard.json` (populating V5 Cinema Motion fields, `scene_engine`, silent internal `omitted_topics[]`, optional muted corner `source_citation` on HTML cards, and applying **Patrick Winston's Cold-Outsider Test** aloud so a cold YouTube viewer with no book understands every noun, example, and metric completely).
  - Run deterministic pedagogical, pacing, schema, spoken-craft, anti-slide-deck, V5 Cinema Motion, math, and standalone self-containment linter (**`L01`–`L15`**, writes `02_pedagogy/storyboard_lint_report.json`) and iterate until exit `0`:
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/lint_storyboard.py" \
        --workspace "<CHAPTER_DIR>" --v5 --strict --json
    ```
    *(Enforces standalone self-containment `L11`, tightened V5 `L12` [`<= 20.0s` static freeze, `>= 3` shot types, `>= 2` camera moves, editorial-plate parallax/rack], `L13` transition continuity [`>= 40%` `carry_morph`, `<= 20%` `fade_clear`], `L14` anti-slide-deck composition cap [`<= 20%` `SPLIT_STAGE_COMPARE`, `<= 2` boxes/beat], and `L15` first-`eq_id` Concrete-Before-Abstraction. V5 mode also auto-activates when any beat declares V5 motion fields or any scene sets `scene_engine: "web"`. Omit `--strict` only if intentional non-blocking warnings are documented.)*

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

- Load [`references/lecture_kit_api.md`](./references/lecture_kit_api.md), [`references/visual_craft_and_genmedia.md`](./references/visual_craft_and_genmedia.md), and [`references/web_scene_api.md`](./references/web_scene_api.md) for all 6 `AssetProducer` payload schemas (`html_card`, `d2_diagram`, `mpl_chart`, `editorial_plate`, `icon_emblem`, and `html_motion`).
- Compile all declared `scenes[].assets[]` into SHA-256 cached 3× transparent RGBA PNGs / `30fps` CFR MP4 clips + `AssetAnchorsManifest` (`<asset_id>.anchors.json` + `asset_index.json`) under `<CHAPTER_DIR>/04_scenes/<scene_id>/assets/`:
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_assets.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --json
  ```
  - **`editorial_plate` / `icon_emblem`:** Style-locked native `gemini-nano-banana-3` (`v1beta`, `GEMINI_API_KEY`-only, zero GCP/MCP, zero baked text, **`1..6` pixel-registered layers**, default **`thinking_level="medium"`**, real modality-split token billing via `gemini_qa.py`) -> 5-stage deterministic unification baker (pre-comp `1 / saturation_boost`) -> **3-Stage Gate B.5** QA: (1) free NumPy telemetry (`black_floor <= 0.045`, gamut `>= 0.82`, `mean_luma <= 0.34`, `peak <= 0.86`), (2) **`gemini-decision-2`** zero-output 7-question triage (`~$0.0003`/plate auto-pass fast path), and (3) **`gemini-helium`** (`thinking_level="low"`, 95% cache) critique & OCR erase-token extraction on escalation only (max 2 retries -> deterministic `GlassCard + SafeIcon` fallback). Optional flags: `--batch` (routes stateless `layers == 1` plates to **50%-off `generateContent` JSONL Batch**; multi-layer & chained edits stay Standard — **NO NB3 `service_tier="flex"`**), `--no-genmedia` / `--visual-tier deterministic_pro` (`$0` visual API), `--skip-vlm-qa`, `--visual-bible <path>`.
  - **`html_motion`:** Local Playwright Chrome/Edge offline `https://ctl.local/**` async virtual-clock capture (`await Promise.resolve(window.__ctlSetTime(t_s))`) producing `$0` `30fps` CFR H.264/bt709 MP4 clips up to **`45s`** (`act_stinger`, `act_stinger_v2`, `animated_code_diff`, plus WebScene archetypes) + RGBA keyframes for draft preview (zero Node.js/CDN).
- Inspect JSON stdout for any `CardOverflowError`, `MissingAnchorError`, or Gate B.5 fallback notices before authoring scenes.

---

## Stage 5 — Dual-Engine Scene Authoring (ManimCE + Co-Equal `WebScene`), Draft Visual QA (**HITL CP-2**) & Final 1080p30 Render

- Load [`references/lecture_kit_api.md`](./references/lecture_kit_api.md), [`references/web_scene_api.md`](./references/web_scene_api.md), [`references/visual_craft_and_genmedia.md`](./references/visual_craft_and_genmedia.md), and [`references/qa_rubric.md`](./references/qa_rubric.md).
- For each scene `<scene_id>`:
  1. Read `<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json` (incl. `words[]`) and `<CHAPTER_DIR>/04_scenes/<scene_id>/assets/*.anchors.json`.
  2. **Engine A — ManimCE (`scene_engine: "manim"`, `04_scenes/<scene_id>/scene.py`):** Subclass `LectureScene` from `lecture_kit` — using obsidian ambient mood backdrops, **unboxed `ParallaxDiorama` / `load_diorama()`** (calibrated parallax, rack-focus scrim, floating HUD callouts, diorama-only `start_micro_drift()`), **HUD-pinned `HeaderBar` / `swap_header()` / `hide_header()`**, `StageManager.dock()`/`rack_focus()`/`handoff()`, `CinemaKit` v2 (`GlassCard`, `MetricStatCard`, `CalloutBanner`, `EditorialFrame`, `SafeIcon` [96 Lucide `VMobject`s], `StageGlow`, `Ease.*`, `enter`/`exit_mob`/`stagger_enter`), `mount_video_slot(..., bezel=False, zone=FULL_BLEED)` mask-free pass-through, **`AudioTimeline.word_time()`/`wait_until_word()`** syllable sync, and `self.sfx(..., align="apex")` impact cues.
  3. **Engine B — Co-Equal `WebScene` (`scene_engine: "web"`):** Either declare a **Tier-A archetype** (`world_3d_orbit`, `data_morph_katex`, `terminal_notebook_replay`, `trace_stream_panel`, `act_stinger_v2`) + `web_scene_spec` in `director_storyboard.json` (auto-compiled to `.web_build/index.html`) OR author a **Tier-B bespoke `04_scenes/<scene_id>/scene.html`** extending `_base_web_scene.html` over offline `https://ctl.local/**` (consuming Seam B `window.__ctlMode`/`__ctlTokens`/`__ctlData`/`__ctlAnchors`/`__ctlWidget`, `ctl_tokens.json`, and pure-MIT/ISC `assets/vendor/` — zero GSAP/CDN/Node.js).
  4. **Automatic `PostToolUse` Hook Gate (`hooks.json`):** Every write/edit to `04_scenes/<scene_id>/scene.py` runs `lint_scene.py --hook` (`CTL001`–`CTL020`), and every write/edit to `04_scenes/<scene_id>/scene.html` auto-delegates via the same 100%-stdlib hook to `lint_web_scene.py` (`WCTL001`–`WCTL008`). Fix all errors immediately; standalone verification:
     ```bash
     uv run --no-project python "$SCRIPTS/lint_scene.py" \
       "<CHAPTER_DIR>/04_scenes/<scene_id>/scene.py" \
       --audio-manifest "<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json" --json
     uv run --no-project python "$SCRIPTS/lint_web_scene.py" \
       "<CHAPTER_DIR>/04_scenes/<scene_id>/scene.html" \
       --audio-manifest "<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json" --json
     ```
- **Draft Render (`480p15`, isolated `.manim_media/draft_480p15/` or Playwright `854×480 @ 15fps`) + Plane-Aware BBox / DOM Gate C + 3×3 Contact Sheet:**
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_scene.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --quality draft --workers 3 --json
  ```
- **Gate B Visual QA Loop (Max 3 Repair Iterations / Scene):**
  - Inspect `<CHAPTER_DIR>/04_scenes/<scene_id>/geometry_report.json` (`passed == true`, `0` errors; plus `web_gate_c_report.json` for `WebScene`s: scroll overflow, `<= 925px` caption safe zone, `[data-no-overlap]` `IoU <= 0.02`, `>= 24px`/`17px` typography floors, 2-pass seek `p99.9 diff <= 2`) and view `<CHAPTER_DIR>/04_scenes/<scene_id>/qa_contact_sheet.png` via `view_file` against [`references/qa_rubric.md`](./references/qa_rubric.md).
  - Use any `docstring_hint` returned by `render_scene.py` and the RITL-DOC recipes in [`references/lecture_kit_api.md`](./references/lecture_kit_api.md) / [`references/web_scene_api.md`](./references/web_scene_api.md) to repair layout, timing, or API issues and re-render only affected scenes.
- **HITL Checkpoint CP-2 (Optional 480p15 Draft Review):**
  - Offer a fast preview assembly (`assemble.py --workspace "<CHAPTER_DIR>" --quality draft --fast-draft` -> `05_output/lecture_draft.mp4`) and contact-sheet summary before committing CPU to 1080p30.
- **Final Production Render (`1080p30`, single-pass Step 4 post-production with mixed-engine stream parity):**
  - ManimCE scenes run `eq=saturation` (default `1.30`) -> opt-in `final`-only `gbrp` bloom -> `video_overlays.json` compositing at `1.00×` (mask-free full-bleed pass-through when `bezel=False, zone=FULL_BLEED`) -> `#030509` edge dip fades.
  - `WebScene` scenes use 4-worker 2D sharding (or forced 1-worker opaque 720p AA canvas + 1080p DOM HUD for WebGL2 SwiftShader) -> Step-4 normalization at **`saturation=1.00`** (exact `ctl_tokens.json` hex parity) -> `#030509` edge dip fades -> canonical `bt709` `yuv420p` `libx264 High@4.1` `timescale=30000`.
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_scene.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --quality final --workers 3 --json
  ```

---

## Stage 6 — Micro-SFX Mixing, Lossless FFmpeg Assembly, YouTube Publish Pack, Memory Commit & **HITL CP-3**

1. **Overrun-reconciled audio mastering (`-14 LUFS`, sidechain ducking, NumPy D-minor studio micro-SFX bus + D5+A5 Pause & Ponder chime) + lossless `-c:v copy` concat across mixed Manim + `WebScene` clips + captions (`.srt`/`.vtt`) + `FFMETADATA1` chapters + `05_output/youtube_publish_pack.md`:**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/assemble.py" \
       --workspace "<CHAPTER_DIR>" --quality final
   ```
   *(Optional flags: `--no-music`, `--no-ponder-chime`, `--no-sfx`, `--strict-timing`, `--dry-run`, `--target-lufs -14.0`, `--target-tp -1.0`.)*

2. **Gate C Audit & Multi-Chapter Memory Commit:**
   - Audit `<CHAPTER_DIR>/05_output/assembly_report.json` against [`references/qa_rubric.md`](./references/qa_rubric.md) Gate C (`used_stream_copy == true`, loudness, micro-SFX density/sync, chapters, caption counts, and `"youtube_publish_pack": "05_output/youtube_publish_pack.md"`).
   - Update `<CHAPTER_DIR>/../book_memory.json` with newly mastered concepts, visual metaphors, `voice_config_ref`, `visual_bible_ref`, and locked symbol colors, then validate:
     ```bash
     UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
       uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/schemas.py" validate book_memory \
         "<CHAPTER_DIR>/../book_memory.json" --json
     ```

3. **HITL Checkpoint CP-3 (Delivery, Grounded Q&A & Surgical Single-Scene Revisions):**
   - Present `05_output/lecture_final.mp4`, `05_output/captions.{srt,vtt}`, `05_output/youtube_publish_pack.md` (3 standalone YouTube title candidates, copy-paste description with verified `00:00` chapters, source book/author attribution, pinned Pause-&-Ponder comment draft, and upload checklist), and real modality-split API cost summary from `project.json`.
   - For follow-up Q&A, resolve timestamps through `director_storyboard.json` + `source_grounding.source_pages`.
   - **Targeted Surgical Edits (SHA-256 Cache-Preserving):**
     - *Visual-only edit in Scene N:* edit `04_scenes/<scene_id>/scene.py` (or `scene.html`) -> `render_scene.py --workspace "<CHAPTER_DIR>" --scenes <scene_id> --quality final` -> `assemble.py --workspace "<CHAPTER_DIR>" --quality final` (`0` TTS calls, `0` asset rebuilds).
     - *Asset-card / plate edit in Scene N:* update `assets[]` in `director_storyboard.json` -> `render_assets.py --workspace "<CHAPTER_DIR>" --scenes <scene_id>` -> `render_scene.py --scenes <scene_id> --quality final` -> `assemble.py --quality final`.
     - *Narration edit in Scene N:* update beat in `director_storyboard.json` -> `lint_storyboard.py --workspace "<CHAPTER_DIR>" --v5 --json` -> `tts_align.py --workspace "<CHAPTER_DIR>" --scenes <scene_id>` (regenerates ONLY modified SHA-256 chunks; anchor-only moves cost `$0`) -> `render_scene.py --scenes <scene_id> --quality final` -> `assemble.py --quality final`.

---

## Progressive-Disclosure References (Load On Demand)

- [`references/3b1b_style_spec.md`](./references/3b1b_style_spec.md) — `style_spec_3b1b_v3` + V5 Cinema Motion Grammar: Standalone YouTube Subject Contract (`18–26 min`, `6–9` scenes), Closure Principle, 4-Beat Causal Link Law, Formula Double-Read, Operational Scale Calibration, No Unpacked Name-Drops, zero spoken book credits / `"Further Reading"` end cards, 8 `ShotType`s / 7 `TransitionIn`s / 7 `CameraMove`s (`L12`–`L15` anti-slide-deck caps), style maps & canonical `_C` / `ctl_tokens.json` palette (Stage 2, Stage 5)
- [`references/storyboard_schema.md`](./references/storyboard_schema.md) — Locked Pydantic v2 `StrictModel` JSON contracts + Seam A V5 extensions (`ShotType`, `TransitionIn`, `CameraMove`, `SceneEngine`, `WebSceneArchetype`, `WordCueSpec`, Spec 2/3 optional forward slots, `TelemetrySummary` 2027 fields), CP-1 outline template, `L01`–`L15` lint codes, SHA-256 DAG nodes & legacy hash preservation (Stage 1, Stage 2)
- [`references/lecture_kit_api.md`](./references/lecture_kit_api.md) — `lecture_kit.py`, `CinemaKit` v2 & V5 Motion full API (`ParallaxDiorama`/`load_diorama`, plane-aware `verify_frame()` / `CTL_PLANES`, HUD-pinned `HeaderBar`/`pin_to_hud`/`hide_header`, `StageManager.dock/rack_focus/handoff`, `FULL_BLEED` `bezel=False`, `AudioTimeline.word_time`/`wait_until_word`, apex `sfx`, `SafeIcon`, orthogonal D2 `card.trace_route`), `render_assets.py` payloads, full 21-item hidden-TeX ban list, `CTL001`–`CTL020` AST rules & RITL-DOC recipes (Stage 4, Stage 5)
- [`references/web_scene_api.md`](./references/web_scene_api.md) — Co-equal `WebScene` engine reference: `ctl_tokens.json` & `ctl_tokens.py`, offline `https://ctl.local/**` virtual origin, pure-MIT/ISC vendor pack (`<= 3 MiB`, zero GSAP/CDN/Node.js), `web_lecture_kit.js` & Seam B (`__ctlMode`/`__ctlTokens`/`__ctlData`/`__ctlAnchors`/`__ctlWidget`), 6 Tier-A `templates/web_scenes/*.html` archetypes + Tier-B `scene.html`, 4-worker 2D sharding vs 1-worker WebGL2 SwiftShader guard, `WCTL001`–`WCTL008` static lint & runtime DOM Gate C (Stage 2, Stage 4, Stage 5)
- [`references/visual_craft_and_genmedia.md`](./references/visual_craft_and_genmedia.md) — `editorial_standard` & `deterministic_pro` visual craft guide: `BookVisualBible` (`visual_bible.py`), native `gemini-nano-banana-3` (`1..6` layers, `medium` thinking, stateless `generateContent` JSONL Batch, NO NB3 Flex, real modality-split billing via `gemini_qa.py`), 3-stage Gate B.5 (`NumPy` -> `gemini-decision-2` -> `gemini-helium`), `ParallaxDiorama` & `CinemaKit` v2, Playwright `html_motion` (`45s` cap), Step-4 full-bleed pass-through, and D-minor micro-SFX bus (Stage 2, Stage 4, Stage 5)
- [`references/qa_rubric.md`](./references/qa_rubric.md) — Multi-Gate QA pass/fail rubric (Gate A `L01`–`L15` + Pedagogical Craft, Gate B.5 `NumPy` + `gemini-decision-2` + `gemini-helium` cohesion `>= 4.0`, Gate B `CTL001`–`CTL020` + plane-aware BBox + `WCTL001`–`WCTL008` + DOM Gate C + 3×3 VLM Contact Sheet, Gate C Stage 3 Audio QA + Stage 6 mixed-engine lossless `-c:v copy` & `youtube_publish_pack.md` audit) and repair decision tree (Stage 4, Stage 5, Stage 6)
