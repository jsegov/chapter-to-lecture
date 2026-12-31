# Chapter-to-Lecture Plugin Guardrails

Always-on invariants for `chapter-to-lecture` and its workspaces. Procedures, schemas, and `lecture_kit` APIs live in `skills/chapter-to-lecture/SKILL.md` and `references/` (incl. `visual_craft_and_genmedia.md`).

---

## 1. Plugin-Native Scope & Runtime Contract

- **Zero user-facing CLI:** `[tool.uv] package = false` with zero `[project.scripts]`. Do not invent or call a `ctl` CLI binary.
- **100% local, zero Docker, zero cloud compute, zero TeX Live:** Math renders via `manim[typst]==0.22.1` + `tex2typst`. Never require `latex`/`pdflatex` unless explicitly opted into `math_engine="latex"`.
- **Standardized `uv run`:** Keep `$PLUGIN_ROOT` immutable; always bind `UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv"` (Win: `%LOCALAPPDATA%\chapter-to-lecture\venv`) for `uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/<script>.py"`.
- **Stdlib fast paths:** Run `doctor.py --preflight` and `lint_scene.py` via `uv run --no-project` (never triggers `pyproject.toml` resolution or `.venv`).
- **Workspace boundary:** Store workspaces strictly under gitignored `./lectures/<book_id>/<chapter_id>/` (shared state: `../book_memory.json`). Never write artifacts inside `$PLUGIN_ROOT`.
- **Host native vision (Stage 1):** Read `inputs/normalized/*.png` via native `view_file` (`$0` OCR). `GEMINI_API_KEY` powers Stage 3 audio (`gemini-3.8-flash-tts`, `gemini-transcribe-1`, cached `lyria-4`) + optional Stage 4 `editorial_standard` GenMedia (`gemini-nano-banana-3`; zero GCP/MCP).
- **Final deliverable:** Standalone YouTube-ready `05_output/lecture_final.mp4` (`1920×1080 @ 30fps` CFR H.264/AAC) with embedded `FFMETADATA1` chapters and `.srt`/`.vtt` captions.

---

## 2. 3Blue1Brown Pedagogy & Visual Design Guardrails

- **Subject-First Opening, 4-Beat Causal Chain & Closure:** Teach standalone (`18–26 min`, `6–9` scenes, 3–5 pillars). Open cold (`act0_stage_setting`/`act1_hook`, 60–120s): Empowerment Promise, stakes, 3–4 questions, concrete running example (`<= 2` framing terms/first 150w, `0` equations; formalism `>= 30%`). Enforce **4-Beat Causal Link** (*Naive Failure -> Derived Fix -> Breaking Point -> Sibling*) & **Closure Principle** (explain `>= 45s` OR omit silently in `omitted_topics[]`).
- **Zero Book Credits / "Further Reading" (`L11`):** Zero chapter/page/figure/handout/ID leaks, **zero spoken book/author shoutouts**, and **zero `"Further Reading"` end cards** across **ALL beats (incl. final beat)** via `L11b`/`L11e`. Credit books only in YouTube description and muted `.card-citation` HTML footers; end on subject-mastery synthesis.
- **Formula Double-Read, Scale Calibration & No Unpacked Name-Drops:** Read **EVERY formula twice** (crisp symbols -> immediate part-by-part plain intuition). Walk scoring bands/cutoffs unhurriedly on a visual ruler tied to concrete decisions. Never drop a company/paper/case in one throwaway clause: unpack what they built & found (`>= 2–3` sentences) OR omit the name.
- **Narrator, Pacing & Craft:** Auto-bootstrap **`Whiteboard Peer Educator`** (`whiteboard-peer` in `<BOOK_DIR>/voice_config.json` & `book_memory.json`; **zero CP-1 voice menu**; offline fallback `Sadaltager`). Target **165–185 overall WPM**, **175–205 active speech WPM**, **8–14% silence** (`<= 2.0s` holds, `>= 50%` `<= 1.2s`, `>= 3.0s` `pause_and_ponder`), dyadic voice (`"you and I"`, contractions `>= 0.5/100w`, `<short pause>`/`<breath>`, avg `<= 19w`/sentence, `>= 1` `?`/4 min), `>= 150` w/term, Grover anti-misconception.
- **Triple-track beat text (`spoken_text` / `caption_text` / `display_latex`):**
  - `spoken_text` must be pure natural speech: zero raw LaTeX (`\frac`, `$x$`), SSML, `[stage directions]`, or `<long pause>` (use `visual_hold_s`).
  - Ban condescending phrases: `"obviously"`, `"clearly"`, `"trivially"`, `"as is easily seen"`, `"simply memorize"`.
- **Canonical `_C` palette (`<= 4` active semantic colors/frame, locked via `book_memory.json`):**
  - Hues: `BLUE #58C4DD`, `YELLOW #FFFF00`, `TEAL #5CD0B3`, `GREEN #83C167`, `RED #FC6255`, `ORANGE #FF862F`, `PURPLE #9A72AC`, `WHITE #FFFFFF`, `GREY_B #BBBBBB`, `GREY_D #444444`.
  - Surfaces & ink: `#000000` / obsidian mood canvas, `CARD_BG #0D1117`, `CARD_BG_ELEVATED #161B22`, `CARD_BORDER #30363D`, `DARK_INK #010101`.
- **Frame geometry, Anti-Slide-Deck & IDs:** Keep visuals inside `SafeZone` (`x ∈ [-6.6, 6.6], y ∈ [-2.85, 3.5]`); reserve bottom 14% (`y ∈ [-4.0, -2.90]`) exclusively for captions. Enforce `>= 26pt` at 1080p, `<= 25` non-card words/frame, HTML cards `<= 75` rendered words (`<= 100` error), speech-vs-card overlap `<= 45%` dense (`> 65w`) / `<= 65%` slim (`<= 65w`), `manim_card <= 40%` runtime (`<= 55%` error), `<= 2` consecutive card scenes. Every `scene_id` must match `^scene_[0-9]{2}_[a-z0-9_]+$`.

---

## 3. ManimCE `v0.22.1` & Architecture B Hard Technical Bans

- **Ban ManimGL APIs:** Never use `ShowCreation`, `TexMobject`, `TextMobject`, `GraphScene`, `get_graph`, `CONFIG`, `FadeInFrom`, `FadeInFromDown`, `FadeInFromLarge`, or `OldTex`.
- **Ban ALL 10 hidden TeX classes in TeX-free `math_engine="typst"` mode:** Never call raw `MathTex`, `Tex`, `DecimalNumber`, `Integer`, `NumberLine`, `Axes`, `Variable`, `Matrix`, `DecimalMatrix`, `IntegerMatrix`, `Brace.get_text`, `Brace.get_tex`, `BarChart`, unwrapped `SampleSpace`, `Title`, `BulletedList`, `Label`, `LabeledDot`, `TransformMatchingTex`, `Graph(..., labels=True)`, or `DiGraph(..., labels=True)`.
- **Always use `lecture_kit` / `CinemaKit` v2 wrappers:** `LectureScene`, `Formula`, `morph_formula`, `SafeAxes`, `SafeNumberLine`, `SafeBarChart`, `SafeDecimal`, `SafeInteger`, `SafeVariable`, `SafeMatrix`, `SafeBraceLabel`, `SafeTitle`, `SafeBullets`, `SafeLabeledDot`, `SafeGraph`, `SafeSampleSpace`, `AnchorOverlayCard` (`trace_route`), `GlassCard`, `MetricStatCard`, `HeaderBar`, `EditorialFrame`, `SafeIcon`, `card_group`, `swap_cards`, `AudioTimeline`, `SafeZone`, `fit_in_zone`, `_C`.
- **`Typst.init_colors()` dark-ink trap:** Never pass `#000000` for dark text inside bright `Typst(...)` elements (ManimCE flips pure black to white). Always use `DARK_INK` (`#010101`).
- **Ban external `SVGMobject` loading:** Never load external SVGs into `SVGMobject` (use `SafeIcon` Lucide `VMobject`s). Compile cards/D2/plots/NB3 plates/`html_motion` via `render_assets.py` (zero AI text; Gate B.5) to RGBA PNG/MP4 + `anchors.json` (`AnchorOverlayCard`/`EditorialFrame`).
- **`ImageMobject` / `AnchorOverlayCard` rules:** Ban `LANCZOS`/`ANTIALIAS` resampling (Pillow `PERSPECTIVE` crash; keep `BICUBIC`). Limit `<= 5` composite cards/scene. Group with `Group`/`card_group` (never `VGroup`); morph with `FadeTransform`/`swap_cards` (never `Transform`).
- **Scene AST traps (`CTL013`–`CTL016`):** Trace orthogonal D2 routes via `route, dot, anim = card.trace_route(edge_id, ...)` (ban `TracedPath` and naive `Create+MoveAlongPath`, which chamfer/desync corners); no Greek Unicode in CMU Serif/`SafeTitle` (use `Formula` or `font="Inter"`); no `Indicate` on filled cards/pills (use `Circumscribe`); zero textbook/chapter/page/`"Further Reading"` text in `scene.py`.
- **Isolation & sandbox safety:** Isolate render caches under `04_scenes/<scene_id>/.manim_media/{draft_480p15,final_1080p30}/`. Inside `scene.py`, ban `mob.points += ...`, `manim.camera.*` internals, Cairo `ThreeDScene`, and unsafe calls (`subprocess`, `shutil`, `urllib`, `requests`, `http`, `socket`, `os.system`, `eval`, `exec`).

---

## 4. Audio-First TTS, Music, Sync & IP/License Guardrails

- **Never use `manim-voiceover`.** Synthesize and align narration FIRST into frame-quantized (`fps=30`) `03_audio/<scene_id>_audio_manifest.json`; silent Manim scenes consume it read-only via `AudioTimeline` and emit `actual_beat_offsets.json` for sample-exact FFmpeg assembly (`adelay=<frame*1600>S:all=1`).
- **Gemini 3.8 Flash TTS rules:** Pin `HttpOptions(api_version="v1beta")`, chunk into multi-beat Goldilocks `75–150`w windows (2–4 beats/chunk; warn single-beat `> 95w`; `<= 90` RPD), write raw RIFF WAV directly (verify magic bytes, no double-WAV), share narrator via `<BOOK_DIR>/voice_config.json` & `book_memory.json.voice_config_ref`, and enforce Stage 3 Audio QA (`chunk_wpm [135, 225]` / `125` dense, `active_wpm [150, 255]` / `140` dense, Check #4b `tail/head_active_speech_s <= 0.60s`, internal beat splits `<= -36 dBFS`).
- **Music strictly via cached `lyria-4` or `--no-music`:** `music_bed.py` resolves persistent local app-data cache inside Python (`${XDG_DATA_HOME:-$HOME/.local/share}/chapter-to-lecture/music` or `%LOCALAPPDATA%\chapter-to-lecture\music`), generating 4 mood stems once and reusing permanently. Never shell-expand `$PLUGIN_DATA/music`.
- **IP & license hygiene:** Never clone 3Blue1Brown Pi creatures; never bundle Vincent Rubinetti's music; never depend on `manim-dsa`, `ManimML`, or AGPL `PyMuPDF` (use `pypdfium2`); default `figure_policy: "redraw_first"`; never commit raw scans, PDFs, `lectures/`, or `.env`.

---

## 5. Workflow, Hook & Resumability Discipline

- **Mandatory HITL checkpoints:** Stop at **CP-0** (capture sanity) and **CP-1** (Subject-First outline, Standalone Scope & Silent-Omission Table, runtime, palette & `visual_bible.py` `BookVisualBible` — **never** a voice menu) before TTS/GenMedia spend; offer **CP-2** (480p15 draft + 3×3 contact sheets) before 1080p30 master.
- **Zero-tolerance AST hook:** Fix every `PostToolUse` hook error (`CTL001`–`CTL016`) on `04_scenes/<scene_id>/scene.py` before running `render_scene.py`.
- **SHA-256 surgical rebuilds:** Respect `project.json` hashes — rebuild only invalidated chunks, assets, or scenes and re-stitch via lossless `-c:v copy` `assemble.py`.
