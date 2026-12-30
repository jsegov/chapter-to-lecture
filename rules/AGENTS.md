# Chapter-to-Lecture Plugin Guardrails

These always-on invariants govern all work inside the `chapter-to-lecture` plugin and any lecture workspace it creates. Detailed procedures, JSON schemas, and `lecture_kit` APIs live in `skills/chapter-to-lecture/SKILL.md` and `references/`.

---

## 1. Plugin-Native Scope & Runtime Contract

- **Zero user-facing CLI:** `[tool.uv] package = false` with zero `[project.scripts]`. Do not invent or call a `ctl` CLI binary.
- **100% local, zero Docker, zero cloud compute, zero TeX Live:** Math renders via `manim[typst]==0.22.1` + `tex2typst`. Never require `latex`/`pdflatex` unless the user explicitly opts into `math_engine="latex"`.
- **Standardized `uv run` invocation:** Keep `$PLUGIN_ROOT` immutable. Always bind `UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv"` (Windows: `%LOCALAPPDATA%\chapter-to-lecture\venv`) when running `uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/<script>.py" ...`.
- **Stdlib-only fast paths:** Run `doctor.py --preflight` and `lint_scene.py` via `uv run --no-project` so they never trigger `pyproject.toml` dependency resolution or `.venv` creation.
- **Workspace boundary:** Store all user lecture workspaces strictly under gitignored `./lectures/<book_id>/<chapter_id>/`, with shared multi-chapter state at `./lectures/<book_id>/book_memory.json` (`../book_memory.json`). Never write generated artifacts inside `$PLUGIN_ROOT`.
- **Host native vision for Stage 1:** Read `inputs/normalized/*.png` directly using the host agent's native `view_file` tool (zero extra OCR API spend). `GEMINI_API_KEY` is used strictly for Stage 3 audio (`gemini-3.8-flash-tts`, optional `gemini-transcribe-1`, one-time cached `lyria-4`).
- **Final deliverable:** Standard YouTube-ready `05_output/lecture_final.mp4` (`1920×1080 @ 30fps` CFR H.264/AAC) with embedded `FFMETADATA1` chapter markers and `.srt`/`.vtt` captions.

---

## 2. 3Blue1Brown Pedagogy & Visual Design Guardrails

- **7-Act Textbook Inversion:** Never open with textbook definitions or symbols. Start with a concrete hook/puzzle (`>= 150` jargon-free opening words), build intuition visually, reveal formalism only at `>= 30%` runtime (never Act 1), and thread **one persistent running example** across the chapter.
- **Single warm narrator (viewer = student):** Target **165–185 overall WPM**, **185–200 active WPM**, and **10–15% silence** across 4 pause tiers (`0.4s` comma, `0.8s` beat, `1.5s` reveal, `2.5–3.5s` `pause_and_ponder`). Budget `>= 150` spoken words per newly introduced term. Address misconceptions explicitly and never regress to them (Grover rule).
- **Triple-track beat text (`spoken_text` / `caption_text` / `display_latex`):**
  - `spoken_text` must be pure natural speech: zero raw LaTeX (`\frac`, `$x$`), zero SSML, zero `[stage directions]`, and zero `<long pause>` tags (use `visual_hold_s`).
  - Ban condescending phrases: `"obviously"`, `"clearly"`, `"trivially"`, `"as is easily seen"`, `"simply memorize"`.
- **Canonical `_C` palette (`<= 4` active semantic colors/frame, locked via `book_memory.json`):**
  - Hues: `BLUE #58C4DD`, `YELLOW #FFFF00`, `TEAL #5CD0B3`, `GREEN #83C167`, `RED #FC6255`, `ORANGE #FF862F`, `PURPLE #9A72AC`, `WHITE #FFFFFF`, `GREY_B #BBBBBB`, `GREY_D #444444`.
  - Surfaces & ink: canvas `#000000`, `CARD_BG #0D1117`, `CARD_BG_ELEVATED #161B22`, `CARD_BORDER #30363D`, `DARK_INK #010101`.
- **Frame geometry & IDs:** Keep all visual elements inside `SafeZone` (`x ∈ [-6.6, 6.6], y ∈ [-2.85, 3.5]`); reserve the bottom 14% (`y ∈ [-4.0, -2.90]`) exclusively for captions. Enforce `>= 26pt` legibility at 1080p and `<= 25` display words per frame. Every `scene_id` must match `^scene_[0-9]{2}_[a-z0-9_]+$`.

---

## 3. ManimCE `v0.22.1` & Architecture B Hard Technical Bans

- **Ban ManimGL APIs:** Never use `ShowCreation`, `TexMobject`, `TextMobject`, `GraphScene`, `get_graph`, `CONFIG`, `FadeInFrom`, `FadeInFromDown`, `FadeInFromLarge`, or `OldTex`.
- **Ban ALL 10 hidden TeX classes in TeX-free `math_engine="typst"` mode:** Never call raw `MathTex`, `Tex`, `DecimalNumber`, `Integer`, `NumberLine`, `Axes`, `Variable`, `Matrix`, `DecimalMatrix`, `IntegerMatrix`, `Brace.get_text`, `Brace.get_tex`, `BarChart`, unwrapped `SampleSpace`, `Title`, `BulletedList`, `Label`, `LabeledDot`, `TransformMatchingTex`, `Graph(..., labels=True)`, or `DiGraph(..., labels=True)`.
- **Always use `lecture_kit` wrappers:** `LectureScene`, `Formula`, `morph_formula`, `SafeAxes`, `SafeNumberLine`, `SafeBarChart`, `SafeDecimal`, `SafeInteger`, `SafeVariable`, `SafeMatrix`, `SafeBraceLabel`, `SafeTitle`, `SafeBullets`, `SafeLabeledDot`, `SafeGraph`, `SafeSampleSpace`, `AnchorOverlayCard`, `card_group`, `swap_cards`, `AudioTimeline`, `SafeZone`, `fit_in_zone`, `_C`.
- **`Typst.init_colors()` dark-ink trap:** Never pass `#000000` for dark text inside bright `Typst(...)` elements (ManimCE flips pure black to white). Always use `DARK_INK` (`#010101`).
- **Ban external `SVGMobject` loading:** Never load external SVGs (D2, Mermaid, Graphviz, Matplotlib, HTML) into `SVGMobject`. Compile all cards, swimlanes, and plots via `render_assets.py` (Playwright Chrome / `d2lang` TALA / Matplotlib) to 3× transparent RGBA PNG + `anchors.json` and mount with `AnchorOverlayCard`.
- **`ImageMobject` / `AnchorOverlayCard` rules:** Ban `LANCZOS`/`ANTIALIAS` resampling (causes Pillow `PERSPECTIVE` crashes; keep `BICUBIC`). Limit to `<= 5` composite cards per scene. Always group with `Group` / `card_group` (never `VGroup`) and morph with `FadeTransform` / `swap_cards` (never `Transform`).
- **Isolation & sandbox safety:** Always isolate render caches under `04_scenes/<scene_id>/.manim_media/{draft_480p15,final_1080p30}/` to prevent `Text` wrap cache poisoning. Inside `scene.py`, ban `mob.points += ...`, `manim.camera.*` internals, Cairo `ThreeDScene`, and unsafe imports/calls (`subprocess`, `shutil`, `urllib`, `requests`, `http`, `socket`, `os.system`, `eval`, `exec`).

---

## 4. Audio-First TTS, Music, Sync & IP/License Guardrails

- **Never use `manim-voiceover`.** Synthesize and align narration FIRST into frame-quantized (`fps=30`) `03_audio/<scene_id>_audio_manifest.json`; silent Manim scenes consume it read-only via `AudioTimeline` and emit `actual_beat_offsets.json` for sample-exact FFmpeg assembly (`adelay=<frame*1600>S:all=1`).
- **Gemini 3.8 Flash TTS rules:** Pin `HttpOptions(api_version="v1beta")`, chunk into Goldilocks `75–150` word windows (`<= 90` RPD), write raw RIFF WAV directly (verify magic bytes, no double-WAV wrap), and share narrator config across chapters via `book_memory.json.voice_config_ref`.
- **Music strictly via cached `lyria-4` or `--no-music`:** `music_bed.py` resolves persistent local app-data cache inside Python (`$PLUGIN_DATA/music` -> `${XDG_DATA_HOME:-$HOME/.local/share}/chapter-to-lecture/music` or `%LOCALAPPDATA%\chapter-to-lecture\music`), generating 4 mood stems once and reusing permanently. Never shell-expand unguarded `$PLUGIN_DATA/music`.
- **IP & license hygiene:** Never clone 3Blue1Brown Pi creatures; never bundle Vincent Rubinetti's music; never depend on `manim-dsa`, `ManimML`, or AGPL `PyMuPDF` (use `pypdfium2`); default `figure_policy: "redraw_first"`; never commit raw textbook photos, PDFs, `lectures/`, or `.env` to Git.

---

## 5. Workflow, Hook & Resumability Discipline

- **Mandatory HITL checkpoints:** Stop at **CP-0** (capture sanity) and **CP-1** (pedagogical outline, runtime budget, triage & palette approval) before spending TTS or render compute; offer **CP-2** (480p15 draft + 3×3 contact sheets) before 1080p30 master.
- **Zero-tolerance AST hook:** Fix every error reported by the `PostToolUse` hook on `04_scenes/<scene_id>/scene.py` before running `render_scene.py`.
- **SHA-256 surgical rebuilds:** Respect `project.json` hashes — on targeted edits, rebuild only invalidated chunks, assets, or scenes and re-stitch via lossless `-c:v copy` `assemble.py`.
