---
name: chapter-to-lecture
description: >-
  Convert textbook chapter photos or PDFs into standalone 18-26 minute
  3Blue1Brown-style YouTube lecture videos locally (1080p30 H.264/AAC MP4 with
  chapter markers, sidecar captions, and youtube_publish_pack.md) using the V6
  3-Theme Engine (warm_chalkboard default, engineering_vellum,
  editorial_broadsheet), Stage 2b Computed-Truth experiments, persistent Story
  World kits (4K campus map, 6-pose cast, .cube LUT), TeX-free ManimCE
  CinemaKit v2 + ParallaxDiorama, co-equal offline WebScene, Gemini 3.8 Flash
  TTS + vertical lyria-4 stems, NB3 / omni_video / 3D normals, a tiered Critic
  Loop, and Stage 6b distribution (4-Layout High-CTR 1080p/4K Thumbnails, 9:16
  Shorts, zero-dep explorables, MLA dubs, end-screen coda, and AD). Use when
  the user uploads textbook pages or a PDF and asks to create, plan, inspect,
  edit, export, or re-render a video lecture.
license: MIT
compatibility: >-
  Requires local uv, ffmpeg/ffprobe, local Chrome (or Playwright chromium-headless-shell),
  GEMINI_API_KEY (for Stage 3 audio, optional Stage 2b LLM experiments, Stage 4
  gemini-nano-banana-3/omni_video plates, and Stage 3.5/4.5/6 critic QA; zero
  GCP/MCP/Node.js/TeX Live required), and cairo/pango dev libraries on macOS/Linux.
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
- Multi-chapter memory, canonical voice lock & book style/world lock: `./lectures/<book_id>/book_memory.json` (`<CHAPTER_DIR>/../book_memory.json`, incl. `theme_id` and optional `world_bible`), canonical `./lectures/<book_id>/voice_config.json` (+ `voice_preview.wav`, referenced by `book_memory.json.voice_config_ref` and mirrored into `<CHAPTER_DIR>/03_audio/`), and canonical `./lectures/<book_id>/visual_bible.json` + `./lectures/<book_id>/visual_bible/` (4 canonical `PLATE_ORDER` master plates + optional Story World Kit `world_map_4k.png`, `cast_poses_rgba.png` + `poses/`, and `book_unifier.cube`, referenced by `book_memory.json.visual_bible_ref`).
- Never expand bare `$PLUGIN_DATA/music` in shell commands — `music_bed.py` resolves persistent local app-data caching inside Python.

---

## Stage 0 — Environment Preflight & Capture Normalization (**HITL CP-0**)

1. **Bootstrap-safe preflight (100% stdlib, zero venv build):**
   ```bash
   uv run --no-project python "$SCRIPTS/doctor.py" --preflight --json
   ```
   - If any OS/toolchain check (`platform_python_uv`, `ffmpeg_toolchain`, `native_cairo_pango`, `browser_playwright`, `bundled_fonts` [25 static SIL OFL `.ttf`, zero `fvar` variable fonts, zero CJK `.ttf`]) reports `fail`, stop immediately and present its exact `remediation` command to the user.
   - If only `gemini_api_key` warns, inform the user that Stages 0–2 can proceed immediately (Stage 1 uses host native vision), while `GEMINI_API_KEY` must be exported before Stage 3 (and before any live-LLM Stage 2b experiment).

2. **Full runtime verification (syncs `uv.lock` into persistent venv on first run):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/doctor.py" --full --json
   ```
   *(For offline Stages 0–2 verification before exporting `GEMINI_API_KEY`, pass `--allow-missing-api-key` to validate all local/runtime/Playwright/Typst/D2 checks plus `bundled_v4_assets` [12 themed backdrops, 96 Lucide icons, 8 D-minor SFX], `bundled_v5_webscene_assets` [`ctl_tokens.json`, MIT/ISC vendor SHA-256, 10 `web_scenes/*.html` templates], and `bundled_v6_themes` [all 3 `ThemeManifest` JSONs passing WCAG+APCA+CIELAB photometry and Bloom-OFF guards].)*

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
   - If `has_critical_warnings` is `true` or pages look missing, pause and ask the user whether to retake/re-upload or proceed; if clean, briefly report page count & splits and continue to Stage 0.5 / Stage 1.

---

## Stage 0.5 — Zero-Cost 3-Theme Aesthetic Picker (**HITL CP-0.5**, `$0.00`)

Before initializing any book-level Visual Bible or spending GenMedia tokens, select one of the **3 locked V6 non-sci-fi `ThemeManifest` themes** (`skills/chapter-to-lecture/assets/themes/*.json`):
- **`warm_chalkboard`** *(Primary Default)* — Matte deep heritage green-slate university blackboard (`#19231F`), warm chalk ivory ink (`#F2EDE2`), powdery Hagoromo pastel chalk accents (`#93D2EC`, `#F2CF6D`, `#8DD4A0`, `#FAA99B`), `dark_matte` polarity, exterior-aware `chalk_key` compositing.
- **`engineering_vellum`** — Warm `5mm` architectural drafting vellum (`#F3EFE6`), iron-gall ink (`#1A222D`), recessed `dark_inset` code panels (`#1C2126`), Rotring technical pen + translucent Mildliner washes, `light_paper` polarity, `0.00`-seam `multiply` compositing.
- **`editorial_broadsheet`** — Warm archival cotton broadsheet (`#F6F3EC`), charcoal dip-pen (`#1B1917`), Source Serif 4 + flat matte mineral gouache washes, `light_paper` polarity, `0.00`-seam `multiply` compositing.

1. **Generate `$0.00` deterministic domain recommendation & 3-theme visual specimen sheet (`theme_picker_sheet.png`):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
       --workspace "<CHAPTER_DIR>" --recommend-theme --preview-sheet --json
   ```
   *(Optional overrides: `--book-title "<Title>"`, `--domain "<domain>"`. Renders `<BOOK_DIR>/visual_bible/theme_picker_sheet.png` in `< 2s` at `$0.00` via `templates/theme_picker_sheet.html` showing all 3 themes side-by-side with live palette swatches, equations, code inset, and recommended pick.)*
2. **HITL Checkpoint CP-0.5 (Visual Theme Selection):**
   - View `theme_picker_sheet.png` via `view_file`, share the `$0` domain recommendation, and let the user lock `--theme warm_chalkboard|engineering_vellum|editorial_broadsheet` (defaults to `warm_chalkboard` if unspecified; persisted across the book in `visual_bible.json`, `book_memory.json`, and `project.json.config.theme_id`).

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

## Stage 2 — Pedagogical Direction (**HITL CP-1**), Book Visual Bible & World Kit, Stage 2b Computed-Truth Lab & Storyboard Compilation

- Load [`references/3b1b_style_spec.md`](./references/3b1b_style_spec.md), [`references/storyboard_schema.md`](./references/storyboard_schema.md), [`references/computed_truth_lab.md`](./references/computed_truth_lab.md) (for Stage 2b experiments), [`references/visual_craft_and_genmedia.md`](./references/visual_craft_and_genmedia.md) & [`references/story_world_and_genmedia.md`](./references/story_world_and_genmedia.md) (for `editorial_standard` visuals & Story World Kits), and [`references/web_scene_api.md`](./references/web_scene_api.md) (for `scene_engine: "web"`).
- Inspect `<CHAPTER_DIR>/../book_memory.json` (if present) for **`theme_id`**, **`learner_profile`** (`background_level`, `goal`, `preferred_runtime_band_min` defaulting to `(18, 26)`, `known_concepts`, `focus_requests`), prior mastered concepts, `voice_config_ref`, `visual_bible_ref`, `world_bible` (districts, recurring props, motifs), and locked `global_symbol_color_ledger` hex colors matching the active theme.
- Draft `<CHAPTER_DIR>/02_pedagogy/lesson_outline.md` using the CP-1 template:
  - **Subject-First Framing & Prerequisite Audit:** Extract a timeless **Subject Title** (never `"Chapter N"`), a 1-sentence **Winston Empowerment Promise**, **3–4 Essential Questions**, and prerequisite treatment (`KNOWN` / `RECAP_INLINE` / `PRE_TRAINING_PRIMER`).
  - **3-Tier Closure Triage (*Explain Completely OR Omit Silently*):**
    - **Tier 1 — Core Causal Link (`2.5–5.0 min` each):** Load-bearing spine taught via the **4-Beat Causal Link Law** (*Feel Naive Failure -> Derive Fix from Exact Crack -> Stress-Test to Breaking Point -> Extend to Sibling*, plus Muller refutation). Score candidate Tier-1 pillars against the **5-Gate Demo-vs-Illustration Rubric** (`references/computed_truth_lab.md`, targeting **`20–30%`** empirical demo runtime; `L16b` caps at `35%`).
    - **Tier 2 — Fence Extension / Structural Sibling (`45–90s` each):** Neighbor tools or boundary conditions explained completely right there by the exact broken assumption they fix (Winston's *Building a Fence*).
    - **Tier 3 — Silent Omission (`0` spoken mentions -> internal `omitted_topics[]`):** Routine code listings, operational checklists, algebraic plumbing, or redundant tables recorded silently for provenance and NEVER mentioned, teased, or signposted in narration or visuals.
  - **Standalone YouTube Runtime, Story World Cold Open/Outro & Visual Engine Mix:** Target **`18–26 min` (`6–9` focused scenes)** for 3–5 core pillars; open cold with a **60-second *Tension -> World Zoom -> Micro-Stake* Cold Open** (`world_map_flyin.html` `zoom_in <= 2.42×`, concrete running case live by `0:45`, zero `"Chapter N"` / page / figure / internal trace-ID leaks) and optionally close Act 7 with a **Standalone Visual-Outro Skyway Tease** (`world_map_flyin.html` `zoom_out` over timeless domain districts — **ZERO spoken book/author shoutouts, `"next video"` plugs, or `"Further Reading"` end cards anywhere in the video**, enforced by `L11a–e` across all beats). Apply **V5 Cinema Motion Grammar** (`SPLIT_STAGE_COMPARE <= 20%`, `carry_morph >= 40%`, `fade_clear <= 20%`, unboxed `ParallaxDiorama`), **co-equal `scene_engine: "manim" | "web"`** selection, **anti-slide-deck caps** (`manim_card <= 40%` runtime, `<= 2` consecutive card scenes, `<= 75w`/card), and active-theme `_C` / `ctl_tokens.json` symbol locks (`<= 4` active colors/frame).
  - **Mandatory Pedagogical Craft Laws (Enforce in Every Scene):**
    - **Formula -> Plain-Intuition Double-Read:** **EVERY formula introduced in a lecture MUST be read twice** — first in crisp natural symbols, then immediately translated part-by-part into plain everyday intuition.
    - **Unhurried Concrete Operational Scale Calibration:** Walk scoring bands, decision thresholds, and metric cutoffs deliberately on a visual ruler/gauge tied to concrete real-world engineering decisions.
    - **No Unpacked Name-Drops:** Unpack every named company, paper, or real-world case study (`>= 2–3` concrete sentences showing the mechanism) OR omit the name.
- **Book Visual Bible & Story World Kit Bootstrap (Once Per Book, `editorial_standard` & `GEMINI_API_KEY` set):**
  - If `<BOOK_DIR>/visual_bible.json` does not yet exist, initialize the 4 canonical `PLATE_ORDER` master plates (`ref_world_campus`, `ref_metaphor_object`, `ref_human_cast`, `ref_backdrop_texture`; default `--theme warm_chalkboard`, `thinking_level="medium"`) and inspect `<BOOK_DIR>/visual_bible/style_contact_sheet.png` via `view_file` for CP-1 review:
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
        --book-dir "<BOOK_DIR>" --theme warm_chalkboard --init-book --json
    ```
  - Optionally bootstrap the book-wide **Story World Kit** (`~$0.22–$0.31` once/book — 4K Discipline Campus Map `<= 2.42×`, diverse expressive 6-pose human editorial cast `cast_poses_rgba.png` -> `768×768` sliced `poses/` [zero cyborgs/mannequins!], and polarity-aware `33×33×33` `book_unifier.cube` 3D LUT without invalidating 4-plate `visual_bible_sha256`; pass `--scope single_chapter` for single-chapter runs, `--world-spec <json>`, `--auto-locate-districts`, or `--regenerate-world map|silhouettes|lut`):
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
        --book-dir "<BOOK_DIR>" --theme warm_chalkboard --init-world --archetype cyclic_lifecycle_campus --scope full_book --json
    ```
  - *(Offline / `--no-genmedia` / `deterministic_pro` runs skip GenMedia plates at `$0.00`.)*
- **HITL Checkpoint CP-1 (MANDATORY STOP — Highest Leverage):**
  - Present `lesson_outline.md` (Subject Title, Empowerment Promise, runtime budget, Standalone Scope & Silent-Omission Table, planned Stage 2b experiments, prerequisites, running example, scene roadmap with `scene_engine`, locked V6 theme & palette, and `style_contact_sheet.png` / `world_map_preview_1080p.png` if generated) and wait for explicit approval before Stage 2b execution, storyboard compilation, or TTS/GenMedia spend. **Do NOT present a narrator voice choice menu at CP-1** — the plugin automatically uses **`Whiteboard Peer Educator`** (`whiteboard-peer`), persisted per book.
  - On CP-1 approval of the visual bible, lock it at `$0`:
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
        --book-dir "<BOOK_DIR>" --approve --json
    ```
- **Stage 2b — Computed-Truth Lab (Post-CP-1, Pre-Storyboard; `references/computed_truth_lab.md`):**
  - For pillars passing the 5-Gate Rubric, author `1–3` portable Python scripts (`def run_experiment(ctx):`, pure Python/NumPy/stdlib `sqlite3`/`ast`/`dis` + optional `ctx.get_genai_client()`, zero `scipy`, zero host `gcc`) under `<CHAPTER_DIR>/02_pedagogy/experiments/<exp_id>.py` and freeze immutable SHA-256 `ExperimentArtifact` JSONs before scripting narration:
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/run_experiments.py" \
        --workspace "<CHAPTER_DIR>" --experiments all --max-cost-usd 0.25 --json
    ```
    *(Supports `--timeout-s 60`, `--seed 42`, `--params`, `--dry-run`, `--force`; cache hits skip execution at `$0.00`. Never hand-edit frozen JSONs!)*
- **Storyboard Compilation & Deterministic Linting (`L01`–`L17`):**
  - Write `<CHAPTER_DIR>/02_pedagogy/director_storyboard.json` citing real Stage 2b computed numbers (`experiment_ref` / `data_ref`), V5 Cinema Motion fields, `scene_engine`, silent internal `omitted_topics[]`, and applying **Patrick Winston's Cold-Outsider Test** aloud.
  - Run deterministic pedagogical, pacing, schema, spoken-craft, anti-slide-deck, V5 Cinema Motion, Computed-Truth epistemic honesty, Omni audio hygiene, accessibility deixis, math, and standalone self-containment linter (**`L01`–`L17`**, writes `02_pedagogy/storyboard_lint_report.json`) and iterate until exit `0`:
    ```bash
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
      uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/lint_storyboard.py" \
        --workspace "<CHAPTER_DIR>" --v5 --strict --json
    ```
    *(Enforces `L11` standalone self-containment [permitting timeless domain world-map intros/outros], V5 `L12`–`L15` motion grammar, **`L16a`–`L16d`** [frozen artifact SHA-256 & `llm_simulated_raters` disclosure, `<= 35%` demo runtime cap, zero orphaned `experiment_ref`, and `omni_video` `strip_audio: false` `0.0s` narration-overlap guard], and always-on WARNING-only **`L17`** Concept-Named Deixis guard.)*

---

## Stage 3 — Audio-First Narration, QA, Alignment, Vertical Music & **Stage 3.5 Ear Check**

Confirm `GEMINI_API_KEY` is exported in the environment before running Stage 3.

1. **Synthesize multi-beat Goldilocks TTS chunks, run 5-point Audio QA (with Check #4b & split quietness) & frame-quantized (`fps=30`) word alignment:**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/tts_align.py" \
       --workspace "<CHAPTER_DIR>" --scenes all --mode standard
   ```
   - **Automatic Narrator Resolution (Zero User Prompts):** Inherits `<BOOK_DIR>/voice_config.json` automatically or provisions **`Whiteboard Peer Educator`** (`whiteboard-peer` once per book, `$0` surcharge thereafter; offline fallback `Sadaltager`).
   - Enforces Stage 3 Audio QA bounds: `chunk_wpm [135, 225]` (`125` dense math), `active_wpm [150, 255]` (`140` dense math), WER `<= 8.0%`, **Check #4b** (`<= 0.60s`), and internal multi-beat split quietness (`<= -36 dBFS` via adaptive RMS silence-valley search).
   - **Silent Power-User CLI Overrides:** `--adopt-voice-id`, `--voice-design-preset`, `--voice`, `--design-voice`, `--remix-from`, `--voice-gender`, `--list-voices`, `--delete-voice`, `--audition-text`, `--omit-language-on-synth`, `--no-auto-recover-voice`, `--mode flex|batch`, `--aligner gemini-transcribe-1|faster-whisper|mms-fa`, `--bootstrap-voice`, `--dry-run`, `--scenes <id1,id2>`.

2. **Build act- & beat-aligned background music bed from cached `lyria-4` stems (legacy or phase-locked vertical stems; or omit with `--no-music`):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/music_bed.py" \
       --workspace "<CHAPTER_DIR>" --mode vertical
   ```
   - `--mode vertical` (`--music-mode vertical_stems`, [`references/story_world_and_genmedia.md`](./references/story_world_and_genmedia.md) §7) generates a 1-stem-per-turn 4-stem D-minor @ 80 BPM vertical kit once per book (`$0.40`, `$0` reuse), verifies bar alignment via pure-NumPy FFT onset cross-correlation (`>= 0.70` phase-locked `0.5–1.5s` equal-power transitions; automatic `5.0s` `acrossfade` fallback if `< 0.70`), and drops to solo felt piano on `pause_and_ponder` beats. Omit `--mode vertical` for `--mode legacy` 4-mood crossfade, pass `--no-music` for voice-only, or `--force-regenerate` to refresh cached stems.

3. **Stage 3.5 — Audio-Only Ear Check (Pre-Render Voice Gate, `~$0.08`; [`references/critic_loop_guide.md`](./references/critic_loop_guide.md)):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/critic_audit.py" \
       --workspace "<CHAPTER_DIR>" --stage ear-check --json
   ```
   - Fuses `$0` DSP split-RMS (`<= -36 dBFS`) & Check #4b (`<= 0.60s`) with `gemini-helium` `AUDIO`-only (`thinking_level="low"`) against `spoken_text` + `pronunciation_glossary` while strictly filtering out `natural_breath`. Writes `03_audio/ear_check_report.json` so confirmed `[HIGH]` phoneme splices or phrasing slips are patched **before** committing Stage 4/5 render CPU!

---

## Stage 4 — Unified Asset Pre-Pass (`render_assets.py` & Gate B.5)

- Load [`references/lecture_kit_api.md`](./references/lecture_kit_api.md), [`references/visual_craft_and_genmedia.md`](./references/visual_craft_and_genmedia.md), [`references/story_world_and_genmedia.md`](./references/story_world_and_genmedia.md), [`references/computed_truth_lab.md`](./references/computed_truth_lab.md), and [`references/web_scene_api.md`](./references/web_scene_api.md) for all 8 `AssetProducer` payload schemas (`html_card`, `d2_diagram`, `mpl_chart`, `editorial_plate`, `icon_emblem`, `html_motion`, `omni_video`, `normal_relight`).
- Compile all declared `scenes[].assets[]` into SHA-256 cached 3× transparent RGBA PNGs / `30fps` CFR MP4 clips + `AssetAnchorsManifest` (`<asset_id>.anchors.json` + `asset_index.json`) under `<CHAPTER_DIR>/04_scenes/<scene_id>/assets/`:
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_assets.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --json
  ```
  - **`editorial_plate` / `icon_emblem`:** Native `gemini-nano-banana-3` (`1..6` layers, default `thinking_level="medium"`, stateful prop evolution via `world_prop_id` [`reference_lock` | `hard_mask` | `stateful_chain` 55-day TTL on Standard Interactions only], optional `"generate_normals": true` for `$0`/frame matte virtual spotlight relighting with `ambient >= 0.84` on `warm_chalkboard` / `>= 0.90` on light paper and hard ban `abs(depth_parallax_px) <= 6`) -> **Dual-Polarity 5-Stage Baker** (`chalk_key` exterior-aware extraction on `warm_chalkboard` vs white-point shoulder normalization + `0.00`-seam `multiply` on `engineering_vellum`/`editorial_broadsheet`) -> **Gate 1 H6 Calibrated 3-Stage Gate B.5**: (1) free NumPy telemetry, (2) `gemini-decision-2` triage (`bas_theme_palette_match`, `dsg_subject_matches_prompt >= 0.65`, other 4 flags `>= 0.75`, `cohesion >= 4.0`), and (3) `gemini-helium` escalation (`cohesion >= 3.4` accepted when 5/5 binary flags pass; max 2 retries -> deterministic `GlassCard + SafeIcon` fallback). Optional flags: `--batch` (50%-off stateless `layers == 1` `generateContent` Batch only — **NO NB3 `service_tier="flex"`**), `--no-genmedia` / `--visual-tier deterministic_pro`, `--skip-vlm-qa`, `--visual-bible <path>`.
  - **`omni_video`:** `gemini-omni-1.2-flash` (`first_last_interp` `3–10s`, `image_to_video` `3–15s`, `ambient_loop` `3–10s`; `720p` default / `1080p` cold opens; content-addressed SHA-256 cache; endpoint MAE `<= 0.05` + `run_decision_triage()` 5-check QA; max 1 retry -> `$0` theme-native `chalk_sweep` / `ink_wipe` / `paper_dissolve` fallback; `strip_audio=True` default, opt-in `strip_audio=False` strictly `L16d`-guarded into `ambient_clips[]`).
  - **`html_motion` & `normal_relight`:** Offline `https://ctl.local/**` async virtual-clock capture (up to `45s`) binding `spec.data_ref` -> `window.__ctlData` & `spec.anchor_map` -> `window.__ctlAnchors` (plus pure-NumPy 30fps `normal_relight` clips).
- Inspect JSON stdout for any `CardOverflowError`, `MissingAnchorError`, or Gate B.5 fallback notices before authoring scenes.

---

## Stage 5 — Dual-Engine Scene Authoring (ManimCE + `WebScene`), **Stage 4.5 Multimodal Draft Screening (HITL CP-2)** & Final 1080p30 Render

- Load [`references/lecture_kit_api.md`](./references/lecture_kit_api.md), [`references/web_scene_api.md`](./references/web_scene_api.md), [`references/computed_truth_lab.md`](./references/computed_truth_lab.md), [`references/story_world_and_genmedia.md`](./references/story_world_and_genmedia.md), [`references/critic_loop_guide.md`](./references/critic_loop_guide.md), and [`references/qa_rubric.md`](./references/qa_rubric.md).
- For each scene `<scene_id>`:
  1. Read `<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json` (incl. `words[]`) and `<CHAPTER_DIR>/04_scenes/<scene_id>/assets/*.anchors.json`.
  2. **Engine A — ManimCE (`scene_engine: "manim"`, `04_scenes/<scene_id>/scene.py`):** Subclass `LectureScene` — using theme-native ambient backdrops (`{warm_chalkboard,engineering_vellum,editorial_broadsheet}_{curiosity,build,derivation,resolution}.png`), dynamic `_C` / `apply_theme()` tokens, dual-polarity `chalk_key`/`multiply` image compositing, `self.load_experiment(exp_id)` (verified SHA-256 + `experiment_refs.json` DAG tracking), unboxed `ParallaxDiorama` / `load_diorama()`, HUD-pinned `HeaderBar` / `swap_header()` / `hide_header()`, `StageManager`, `CinemaKit` v2, `mount_video_slot(..., bezel=False, zone=FULL_BLEED)` (auto-setting `apply_book_lut=True` on `omni_video` and enforcing `L16d`), `AudioTimeline.word_time()`/`wait_until_word()`, and `self.sfx(..., align="apex")`. Cap diverse expressive 6-pose human editorial cast plates (`cast_poses_rgba.png` -> `poses/`) to `3–5` beats/20-min lecture (Muller Refutations & Pause & Ponder).
  3. **Engine B — Co-Equal `WebScene` (`scene_engine: "web"`):** Declare any of the **10 bundled Tier-A archetypes** (`world_3d_orbit`, `data_morph_katex`, `terminal_notebook_replay`, `trace_stream_panel`, `act_stinger_v2`, `eval_harness_replay`, `sim_playground_canvas`, `world_map_flyin`, `normal_relight_stage` over `_base_web_scene.html`) + `web_scene_spec` (`data_ref`, `scale_bands`, `route_mode`, `light_keyframes`) OR author a Tier-B `04_scenes/<scene_id>/scene.html` over `https://ctl.local/**` exporting Seam B `window.__ctlWidget` (zero GSAP/CDN/Node.js).
  4. **Automatic `PostToolUse` Hook Gate (`hooks.json`):** Every edit to `scene.py` runs `lint_scene.py --hook` (**`CTL001`–`CTL022`**, incl. `CTL021` read-only `load_experiment()` & `<= ±6px` depth guard, and `CTL022` theme polarity & legacy-void excision guard), and every edit to `scene.html` auto-delegates to `lint_web_scene.py` (polarity-aware `WCTL001`–`WCTL008`). Fix all errors immediately:
     ```bash
     uv run --no-project python "$SCRIPTS/lint_scene.py" \
       "<CHAPTER_DIR>/04_scenes/<scene_id>/scene.py" \
       --audio-manifest "<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json" --json
     uv run --no-project python "$SCRIPTS/lint_web_scene.py" \
       "<CHAPTER_DIR>/04_scenes/<scene_id>/scene.html" \
       --audio-manifest "<CHAPTER_DIR>/03_audio/<scene_id>_audio_manifest.json" --json
     ```
- **Draft Render (`480p15`) + Plane-Aware BBox / DOM Gate C + 3×3 Contact Sheet:**
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_scene.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --quality draft --workers 3 --json
  ```
- **Gate B Visual QA Loop (Max 3 Repair Iterations / Scene):**
  - Inspect `geometry_report.json` (`0` errors; plus `web_gate_c_report.json` for `WebScene`s) and view `qa_contact_sheet.png` via `view_file` against [`references/qa_rubric.md`](./references/qa_rubric.md).
- **Stage 4.5 — Automated Multimodal Draft Screening & HITL Checkpoint CP-2 (`~$0.35`; [`references/critic_loop_guide.md`](./references/critic_loop_guide.md)):**
  1. Fast-assemble the `480p15` draft (`05_output/lecture_draft.mp4`) and run the tiered multimodal critic loop:
     ```bash
     UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
       uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/assemble.py" \
         --workspace "<CHAPTER_DIR>" --quality draft --fast-draft
     UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
       uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/critic_audit.py" \
         --workspace "<CHAPTER_DIR>" --stage draft-screen --json
     ```
     *(Runs `$0.00` `check_inline_preview_0_8s_frames()` deterministic `t=0:00–0:08` opening continuity probe, uploads `lecture_draft.mp4` ONCE -> Tier 0 `gemini-decision-2` [13 parallel checks incl. `inline_preview_0_8s_clean` & Gate 1 H4 `visual_dynamism < 2.51` floor] -> Tier 1 fixed-`thinking_level` cached `STATIC LOW` Watch-Notes [with optional Slot-A thumbnail continuity check] + Closed-Book Student Quiz + 3-Persona Visual Honesty -> Tier 2 AST-triggered `STATIC HIGH 2fps` `thinking_level="low"` zooms -> optional theme-agnostic `--ab-compare A.mp4 B.mp4` dual-order `AB`+`BA` parameterized template self-play. Enforces all 4 locked Neuro-Symbolic & Anti-Goodhart guardrails: OCR grep verification, `>= 1.0s` persistence, protected Pause & Ponder / Double-Read / Scale Calibration invariants, and objective-only max-2 auto-fix.)*
  2. Fix any verified `auto_fix_objective` defects (max 2 bounded passes), then present the concise **`05_output/critic_cp2_digest.md`** (`<= 45` lines, scannable in **90 seconds**) + contact sheets at **HITL CP-2** before committing CPU to `1080p30`.
- **Final Production Render (`1080p30`, single-pass Step 4 post-production with Bloom OFF, `.cube` `lut3d` & mixed-engine stream parity):**
  - **Bloom OFF (`enable_bloom=False` hard-enforced across all 3 V6 themes):** ManimCE scenes run subtle theme-calibrated `eq=saturation` (`1.04` on `warm_chalkboard`, `1.02` on `engineering_vellum`/`editorial_broadsheet`) -> `video_overlays.json` compositing at `1.00×` (applying `<BOOK_DIR>/visual_bible/book_unifier.cube` via `lut3d` on `apply_book_lut=True` `omni_video` slots; mask-free pass-through on `bezel=False, zone=FULL_BLEED`) -> theme-matched `0.25s` edge dip fades (`#19231F` / `#F3EFE6` / `#F6F3EC`, zero black flash on light paper).
  - `WebScene` scenes use 4-worker 2D sharding (auto-clamped to 1 worker for WebGL2) -> Step-4 normalization at **`saturation=1.00`** -> theme-matched `0.25s` edge dip fades -> canonical `bt709` `yuv420p` `libx264 High@4.1` `timescale=30000`.
  ```bash
  UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
    uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/render_scene.py" \
      --workspace "<CHAPTER_DIR>" --scenes all --quality final --workers 3 --json
  ```

---

## Stage 6 — Micro-SFX Mixing, Lossless FFmpeg Assembly, Master Sanity, YouTube Publish Pack, Memory Commit & **HITL CP-3**

1. **Overrun-reconciled audio mastering (`-14 LUFS`, sidechain ducking, NumPy D-minor studio micro-SFX + `ambient_clips[]` bus + D5+A5 Pause & Ponder chime) + lossless `-c:v copy` concat across mixed Manim + `WebScene` clips + CJK-safe sidecar captions (`.srt`/`.vtt`, NEVER burned on 16:9) + `FFMETADATA1` chapters + `05_output/youtube_publish_pack.md`:**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/assemble.py" \
       --workspace "<CHAPTER_DIR>" --quality final
   ```
   *(Optional flags: `--youtube-endscreen [--endscreen-duration-s 15.0]` [opt-in lossless `-c:v copy` 15s ambient visual coda with zero spoken audio and unobstructed `640×360` + `296×296` Studio docks], `--caption-locale <bcp47>` [e.g. `ja-JP`, `zh-CN`, `ko-KR` for CJK-safe sidecar wrapping], `--no-music`, `--no-ponder-chime`, `--no-sfx`, `--strict-timing`, `--dry-run`, `--target-lufs -14.0`, `--target-tp -1.0`.)*

2. **Lightweight Stage 6 Master Sanity (`~$0.015`, ~`10s`; optional regression check on `lecture_final.mp4`):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/critic_audit.py" \
       --workspace "<CHAPTER_DIR>" --stage final-sanity --json
   ```
   *(Runs `$0.00` `check_inline_preview_0_8s_frames()` + Tier-0 `gemini-decision-2` 13-check pass including `inline_preview_0_8s_clean`, writing `05_output/final_sanity_report.json` confirming zero regressions between approved draft and `1080p30` final master.)*

3. **Gate C Audit & Multi-Chapter Memory Commit:**
   - Audit `<CHAPTER_DIR>/05_output/assembly_report.json` against [`references/qa_rubric.md`](./references/qa_rubric.md) Gate C (`used_stream_copy == true`, loudness, micro-SFX density/sync, chapters, caption counts, and `"youtube_publish_pack": "05_output/youtube_publish_pack.md"`).
   - Update `<CHAPTER_DIR>/../book_memory.json` with newly mastered concepts, visual metaphors, `theme_id`, `voice_config_ref`, `visual_bible_ref`, `world_bible` district status/prop states, and locked symbol colors, then validate:
     ```bash
     UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
       uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/schemas.py" validate book_memory \
         "<CHAPTER_DIR>/../book_memory.json" --json
     ```

4. **HITL Checkpoint CP-3 (Delivery, Grounded Q&A & Surgical Single-Scene Revisions):**
   - Present `05_output/lecture_final.mp4`, `05_output/captions.{srt,vtt}`, `05_output/youtube_publish_pack.md`, and real modality-split API cost summary from `project.json`.
   - For follow-up Q&A, resolve timestamps through `director_storyboard.json` + `source_grounding.source_pages`.
   - **Targeted Surgical Edits (SHA-256 Cache-Preserving):**
     - *Visual-only edit in Scene N:* edit `04_scenes/<scene_id>/scene.py` (or `scene.html`) -> `render_scene.py --workspace "<CHAPTER_DIR>" --scenes <scene_id> --quality final` -> `assemble.py --workspace "<CHAPTER_DIR>" --quality final` (`0` TTS calls, `0` asset rebuilds).
     - *Experiment edit:* update `02_pedagogy/experiments/<exp_id>.py` -> `run_experiments.py --workspace "<CHAPTER_DIR>" --experiments <exp_id>` -> rebuild only scenes consuming that `exp_id` (`experiment_refs.json` / `data_ref`).
     - *Asset-card / plate edit in Scene N:* update `assets[]` in `director_storyboard.json` -> `render_assets.py --workspace "<CHAPTER_DIR>" --scenes <scene_id>` -> `render_scene.py --scenes <scene_id> --quality final` -> `assemble.py --quality final`.
     - *Narration edit in Scene N:* update beat in `director_storyboard.json` -> `lint_storyboard.py --workspace "<CHAPTER_DIR>" --v5 --json` -> `tts_align.py --workspace "<CHAPTER_DIR>" --scenes <scene_id>` -> `render_scene.py --scenes <scene_id> --quality final` -> `assemble.py --quality final`.

---

## Stage 6b — Optional Multi-Format Distribution & Accessibility

Load [`references/multiformat_distribution.md`](./references/multiformat_distribution.md) before running any optional Stage 6b export. Primary 16:9 narration remains 100% standalone (zero spoken plugs), 16:9 captions stay sidecar-only, and Reveal.js decks / Anki / study sheets / raw RSS podcasts remain explicitly rejected (use the `$0` YouTube Podcasts playlist tip instead).

1. **V6 4-Layout High-CTR Thumbnail Studio (`thumbnails.py` — fast-trackable after Stage 2; `~$0.11` Standard / `~$0.06` `--batch` + `$0.00`/locale):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/thumbnails.py" \
       --workspace "<CHAPTER_DIR>" \
       [--theme warm_chalkboard|engineering_vellum|editorial_broadsheet] \
       [--dpr 1.5] [--uhd] [--legacy-2mb] [--batch] \
       [--locales es-419,ja-JP] [--video-uri "<URI>"] [--video-path "<MP4>"] --json
   ```
   *(Builds 3 orthogonal beat-cited **`1920×1080` (`dpr=1.5` default) or `3840×2160` (`--uhd` `dpr=3.0` 4K)** `< 10 MB` (`--legacy-2mb` optional) thumbnails across 4 theme-native archetypes [`big_number_poster`, `full_bleed_paradox` (`0w` unlocked!), `magnified_anomaly` (vendored `rough.js` dry-chalk/red-pencil overlays, zero black stroke!), `split_reality`], enforcing `0–3w` zero-jargon copy + refined complementarity + `$0` feed-pop photometry + dual-mode `#0F0F0F`/`#FFFFFF` `youtube_feed_sheet.html` (`youtube_feed_mockup.png` `380×214` + `168×94`) + **Dual Curiosity (`>= 0.70`) × Prestige (`>= 0.65`) + Math-Consistency VLM Gate** (`factual_math_check == "FAIL"` hard block) + `t=0:00–0:08` `inline_preview_0_8s_clean` & `0s..35s` `--video-uri` check + OS CJK glyph-tofu guard; updates `youtube_publish_pack.md`.)*

2. **Code-Native 9:16 YouTube Shorts (`compile_shorts.py` — `$0.00` base / `~$0.002` `--hook-tts` or `--use-vlm-shortlist`):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/compile_shorts.py" \
       --workspace "<CHAPTER_DIR>" [--select s03_b05:s03_b06] [--max-shorts 3] [--hook-tts] [--use-vlm-shortlist] --json
   ```
   *(Responsive `1080×1920 @ 30fps CFR bt709` full-bleed re-layouts [NOT crops] with theme-native `chalk_key`/`multiply` compositing, `64px` feathered opaque fallback, verbatim `book_unifier.cube`, strict `840×960` safe box [`x: 48..888, y: 288..1248`], burned karaoke + sidecar `.vtt`, `SHORT_SAFE_BOX` / `4×4` box-blur polarity-aware `SHORT_ART_COVERAGE` + `short_0<k>_safezone_qa.png`, clean stem mastering with `vertical_manifest.json["phase_locked"]` `2.5s` `acrossfade` fallback, Related Video funnel banning `#shorts` spam, and `<!-- CTL_SPEC3_SHORTS_LINKS -->` update.)*

3. **Zero-Dependency Interactive Web Explorable (`export_explorable.py` — `$0.00` deterministic compile):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/export_explorable.py" \
       --workspace "<CHAPTER_DIR>" [--theme warm_chalkboard|engineering_vellum|editorial_broadsheet] [--youtube-id "<11_CHAR_ID>"] [--static-dir "<DIR>"] --json
   # Post-upload 1-second deep-link patch:
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/export_explorable.py" \
       --workspace "<CHAPTER_DIR>" --patch-youtube-id "<11_CHAR_ID>" [--explorable-url "<URL>"] --json
   ```
   *(Compiles `05_output/explorable.html` `<= 2.5 MB` with active V6 theme tokens & switcher presets, activating `window.__ctlMode = "interactive"` + SHA-256 `ExperimentArtifact` JSON + `youtu.be/<ID>?t=<sec>` deep-links + dual-viewport Playwright QA [`1280×900` & `390×844`, `0` external requests, `0` overlaps, `EXPLORABLE_PRESET_MATH`] -> `explorable_preview.png`; vendor-neutral hosting on GitHub Pages / Cloudflare Pages / Netlify Drop.)*

4. **Same-Voice Cross-Lingual MLA Dubbing & YouTube Studio Descriptive Audio (`dub_lecture.py`):**
   ```bash
   # Same-Voice Cross-Lingual MLA (~$0.52/lang Batch default; ~$0.47/lang --tts-model gemini-3.8-flash-lite-tts):
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/dub_lecture.py" \
       --workspace "<CHAPTER_DIR>" --lang es-419 --lang ja-JP [--tier A|B] [--tts-mode batch] --json
   # Opt-in YouTube Studio Descriptive Audio (~$0.05-$0.12; Charon/Iapetus in >= 1.4s gaps, -10 dB music duck):
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/dub_lecture.py" \
       --workspace "<CHAPTER_DIR>" --descriptive-audio [--ad-voice Charon|Iapetus] --json
   ```
   *(Reuses locked Book Voice ID [zero `bootstrap_voice()`], isochronic beat budgets with `<= 1.12×` `atempo` cap, clean stem remix -> `05_output/dubs/<lang>/dub_<lang>.m4a` + CJK-safe sidecar captions + `$0` localized thumbnails; AD writes `05_output/accessibility/audio_description_en.m4a` + `ad_script_en.json`.)*

---

## Progressive-Disclosure References (Load On Demand)

- [`references/3b1b_style_spec.md`](./references/3b1b_style_spec.md) — `style_spec_3b1b_v3` + V5 Cinema Motion Grammar + V6 3-Theme Token Matrix: Standalone YouTube Subject Contract (`18–26 min`, `6–9` scenes), Closure Principle, 4-Beat Causal Link Law, Formula Double-Read, Operational Scale Calibration, No Unpacked Name-Drops, zero spoken book credits / `"Further Reading"` end cards, 8 `ShotType`s / 7 `TransitionIn`s / 7 `CameraMove`s (`L12`–`L15`), style maps, APCA/WCAG-verified 3-theme tokens (`warm_chalkboard`, `engineering_vellum`, `editorial_broadsheet`), Bloom OFF, `DARK_INK #010101`, and `ctl_{theme_id}_seq` colormaps (Stage 0.5, Stage 2, Stage 5)
- [`references/storyboard_schema.md`](./references/storyboard_schema.md) — Locked Pydantic v2 `StrictModel` JSON contracts + V6 `ThemeManifest` & Seam A extensions (`ThemeId`, `PLATE_ORDER`, `ShotType`, `TransitionIn`, `CameraMove`, `SceneEngine`, `WebSceneArchetype`, `WordCueSpec`, `ExperimentArtifact`, `CriticAuditReport`, `WorldKitRecord`, `WorldBibleRegistry`, `TelemetrySummary` 2027 fields), CP-1 outline template, `L01`–`L17` lint codes, SHA-256 DAG nodes & theme-reactive hashes (Stage 1, Stage 2)
- [`references/computed_truth_lab.md`](./references/computed_truth_lab.md) — Stage 2b Computed-Truth Lab: post-CP-1 / pre-storyboard placement, 5-Gate Demo-vs-Illustration Rubric (`20–30%` runtime target, `L16b <= 35%`), `run_experiments.py` CLI & `ExperimentContext` API, frozen `ExperimentArtifact` SHA-256 cache invariant, portable 9-domain local catalog (zero `scipy`, zero host `gcc`), Manim `load_experiment()` (`experiment_refs.json`) + `WebScene` `data_ref` (`eval_harness_replay.html`, `sim_playground_canvas.html`, `window.__ctlWidget`), and `L16a–d` / `CTL021` guardrails (Stage 2, Stage 2b, Stage 4, Stage 5)
- [`references/story_world_and_genmedia.md`](./references/story_world_and_genmedia.md) — Persistent Story World & State-Locked GenMedia: `visual_bible.py --init-world` (4K Campus Map `<= 2.42×`, diverse expressive 6-pose human cast `cast_poses_rgba.png` -> `768×768` `poses/` w/ `3–5` beats/20-min restraint, polarity-aware `33×33×33` `book_unifier.cube` Step-4 `lut3d`), 60s Cold Open & Standalone Visual-Outro Skyway Tease (`world_map_flyin.html`, `L11` purity), stateful prop evolution (`world_prop_id`, `reference_lock`/`hard_mask`/`stateful_chain` 55-day TTL), `omni_video` (`chalk_sweep`/`ink_wipe`/`paper_dissolve` fallbacks, `strip_audio=True` & `L16d`), matte 3D surface normals (`normal_relight_stage.html`, `ambient >= 0.84/0.90`, hard ban `abs(depth_parallax_px) > 6`), and 1-stem-per-turn vertical `lyria-4` scoring (`music_bed.py --mode vertical` pure-NumPy FFT onset sync) (Stage 2, Stage 3b, Stage 4, Stage 5)
- [`references/critic_loop_guide.md`](./references/critic_loop_guide.md) — Automated Multimodal Critic Loop (`critic_audit.py`): Stage 3.5 Audio-Only Ear Check (DSP + `gemini-helium` `AUDIO` + `natural_breath` filter), Stage 4.5 tiered `480p15` Draft Screening (`$0` `check_inline_preview_0_8s_frames()` + Tier 0 `gemini-decision-2` 13 checks incl. `inline_preview_0_8s_clean` & `visual_dynamism < 2.51` floor, Tier 1 fixed-`thinking_level` cached `STATIC LOW` Watch-Notes w/ optional Slot-A thumbnail continuity + Closed-Book Student Quiz + 3-Persona Visual Honesty, Tier 2 AST `STATIC HIGH 2fps` `thinking_level="low"` zooms, theme-agnostic dual-order `AB`+`BA` `--ab-compare`), Stage 6 `--stage final-sanity`, and all 4 locked Neuro-Symbolic & Anti-Goodhart Guardrails feeding the `<= 45`-line 90-second `critic_cp2_digest.md` (Stage 3.5, Stage 4.5, Stage 6)
- [`references/multiformat_distribution.md`](./references/multiformat_distribution.md) — Optional Stage 6b Multi-Format Distribution & Accessibility (V6 Creator Studio): 4-Layout High-CTR Thumbnails (`thumbnails.py`: `big_number_poster`, `full_bleed_paradox` [`0w` unlocked], `magnified_anomaly` w/ vendored `rough.js`, `split_reality`; `1920×1080`/`--uhd` `3840×2160` `< 10 MB`, `0–3w` zero-jargon, dual-mode `#0F0F0F`/`#FFFFFF` `youtube_feed_sheet.html`, feed-pop photometry, Dual Curiosity `>= 0.70` × Prestige `>= 0.65` + Math VLM Gate, `t=0:00–0:08` inline preview + `0s..35s` `--video-uri`, `$0` `--locales` + OS CJK glyph-tofu guard), Code-Native 9:16 Shorts (`compile_shorts.py`: full-bleed `1080×1920`, theme-native `chalk_key`/`multiply`, `840×960` safe box, `SHORT_SAFE_BOX`/`4×4` box-blur `SHORT_ART_COVERAGE`, burned karaoke + `.vtt`, `phase_locked` `2.5s` `acrossfade` fallback, Related Video funnel), Zero-Dep Explorable (`export_explorable.py`: `explorable.html <= 2.5 MB`, theme tokens & presets, `window.__ctlMode = "interactive"`, SHA-256 `ExperimentArtifact`, `youtu.be` deep-links, dual-viewport QA + `EXPLORABLE_PRESET_MATH`), and Milestone 3D (`dub_lecture.py` locked-voice MLA Batch default + `<= 1.12×` `atempo` + `--descriptive-audio` `Charon`/`Iapetus`, `assemble.py` CJK-safe sidecar captions & opt-in `-c:v copy` `--youtube-endscreen`, Rule `L17` Concept-Named Deixis) (Stage 2, Stage 6, Stage 6b)
- [`references/lecture_kit_api.md`](./references/lecture_kit_api.md) — `lecture_kit.py`, `CinemaKit` v2 & V6 Theme-Native Manim API (dynamic `_C` / `apply_theme()` / `theme_tokens()`, `Formula` polarity & `canvas_bg` backstroke, NumPy `multiply`/`chalk_key` compositing in `_fast_display_image_mobject()`, 12 themed backdrops, `ParallaxDiorama`/`load_diorama`, `load_experiment()`, plane-aware `verify_frame()` / `CTL_PLANES`, HUD-pinned `HeaderBar`/`pin_to_hud`/`hide_header`, `StageManager.dock/rack_focus/handoff`, `FULL_BLEED` `bezel=False`, `AudioTimeline.word_time`/`wait_until_word`, apex `sfx`, `SafeIcon`, orthogonal D2 `card.trace_route`), `render_assets.py` payloads (`build_d2_preamble`, `build_mpl_rcparams`, `ctl_{theme_id}_seq`), full 21-item hidden-TeX ban list, `CTL001`–`CTL022` AST rules & RITL-DOC recipes (Stage 4, Stage 5)
- [`references/web_scene_api.md`](./references/web_scene_api.md) — Co-equal `WebScene` engine reference: `assets/themes/*.json`, `ctl_tokens.json` v2.0 & `ctl_tokens.py`, offline `https://ctl.local/**` virtual origin (25 static OFL fonts, 12 themed backdrops), pure-MIT/ISC vendor pack (`<= 3 MiB`, zero GSAP/CDN/Node.js), `web_lecture_kit.js` & Seam B (`__ctlMode`/`__ctlTokens`/`__ctlData`/`__ctlAnchors`/`__ctlWidget`), 10 Tier-A `templates/web_scenes/*.html` archetypes (incl. `world_3d_orbit.html` `uIsLight` & light-paper `mix-blend-mode: multiply`) + Tier-B `scene.html`, 4-worker 2D sharding vs 1-worker WebGL2 SwiftShader guard, polarity-aware `WCTL001`–`WCTL008` static lint & runtime DOM Gate C (Stage 2, Stage 4, Stage 5)
- [`references/visual_craft_and_genmedia.md`](./references/visual_craft_and_genmedia.md) — V6 3-Theme Visual Craft & GenMedia guide: CP-0.5 `$0` theme picker (`--recommend-theme --preview-sheet`), 3-Theme `BookVisualBible` (`visual_bible.py`, `PLATE_ORDER`, `warm_chalkboard` / `engineering_vellum` / `editorial_broadsheet`), native `gemini-nano-banana-3` (`1..6` layers, `medium` thinking, stateless `generateContent` JSONL Batch, NO NB3 Flex, real modality-split billing via `gemini_qa.py`), Dual-Polarity 5-Stage Baker (`chalk_key` vs `multiply`), Gate 1 H6–calibrated 3-stage Gate B.5 (`NumPy` -> `gemini-decision-2` `bas_theme_palette_match` -> `gemini-helium`), `ParallaxDiorama` & `CinemaKit` v2, Playwright `html_motion` (`45s` cap), Step-4 Bloom-OFF pass-through, and D-minor micro-SFX bus (Stage 0.5, Stage 2, Stage 4, Stage 5)
- [`references/qa_rubric.md`](./references/qa_rubric.md) — Multi-Gate QA pass/fail rubric (Gate A `L01`–`L17` + active-theme `L09` + Pedagogical Craft, Gate B.5 dual-polarity `NumPy` + `gemini-decision-2` [`bas_theme_palette_match`, `dsg >= 0.65`] + `gemini-helium` [`>= 3.4` on 5/5 flags] + Omni Video QA, Gate B `CTL001`–`CTL022` + plane-aware BBox + polarity-aware `WCTL001`–`WCTL008` + DOM Gate C + 3×3 Contact Sheet + Stage 4.5 Multimodal Critic Loop w/ `t=0:00–0:08` inline preview, Gate C Stage 3 Audio QA + Stage 3.5 Ear Check + Stage 6 mixed-engine lossless `-c:v copy`, `.cube` LUT, `final-sanity`, Dual Thumbnail VLM Gate & `youtube_publish_pack.md` audit) and repair decision tree (Stage 3.5, Stage 4, Stage 4.5, Stage 5, Stage 6, Stage 6b)
