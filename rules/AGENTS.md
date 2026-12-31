# Chapter-to-Lecture Plugin Guardrails

Always-on invariants for `chapter-to-lecture` and its workspaces. Procedures, schemas, and `lecture_kit` APIs live in `skills/chapter-to-lecture/SKILL.md` and `references/`.

---

## 1. Plugin-Native Scope & Runtime Contract

- **Zero user-facing CLI:** `[tool.uv] package = false` with zero `[project.scripts]`. Do not invent or call a `ctl` CLI binary.
- **100% local, zero Docker, zero cloud compute, zero TeX Live:** Math renders via `manim[typst]==0.22.1` + `tex2typst`. Never require `latex`/`pdflatex` unless explicitly opted into `math_engine="latex"`.
- **Standardized `uv run`:** Keep `$PLUGIN_ROOT` immutable; always bind `UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv"` (Win: `%LOCALAPPDATA%\chapter-to-lecture\venv`) for `uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/<script>.py"`.
- **Stdlib fast paths:** Run `doctor.py --preflight` and `lint_scene.py` via `uv run --no-project` (never triggers `pyproject.toml` resolution or `.venv`).
- **Workspace boundary:** Store workspaces strictly under gitignored `./lectures/<book_id>/<chapter_id>/` (shared state: `../book_memory.json`). Never write artifacts inside `$PLUGIN_ROOT`.
- **Host native vision (Stage 1):** Read `inputs/normalized/*.png` via native `view_file` (`$0` OCR). `GEMINI_API_KEY` is strictly Stage 3 audio (`gemini-3.8-flash-tts` / Voice Design, optional `gemini-transcribe-1`, cached `lyria-4`).
- **Final deliverable:** Standalone YouTube-ready `05_output/lecture_final.mp4` (`1920×1080 @ 30fps` CFR H.264/AAC) with embedded `FFMETADATA1` chapters and `.srt`/`.vtt` captions.

---

## 2. 3Blue1Brown Pedagogy & Visual Design Guardrails

- **Standalone Subject-First Opening, 4-Beat Causal Chaining & Closure Principle:** Teach the **subject** standalone (`18–26 min`, `6–9` scenes for 3–5 pillars). Open cold (`act0_stage_setting`/`act1_hook`, 60–120s): Empowerment Promise, stakes, 3–4 essential questions, concrete running example (`<= 2` framing terms in first 150w, `0` equations; formalism `>= 30%`). Enforce the **4-Beat Causal Link Law** (*Naive Failure -> Derived Fix -> Breaking Point -> Sibling*) and **Closure Principle**: explain every named concept completely (`>= 45s`) OR omit silently in `omitted_topics[]`.
- **Zero Book Credits / "Further Reading" Cards (`L11`):** Zero chapter/page/figure/handout/ID leaks, **zero spoken book/author shoutouts**, and **zero `"Further Reading"` end cards** anywhere in the video — enforced by `L11b`/`L11e` across **ALL beats including the final beat**. Credit books/authors in the **YouTube description** (and muted `.card-citation` HTML card footers ONLY); end cleanly on subject-mastery synthesis.
- **Mandatory Formula -> Plain-Intuition Double-Read, Scale Calibration & No Unpacked Name-Drops:** Read **EVERY formula twice** — first in crisp symbols, then immediately translate it part-by-part (numerator, denominator, whole ratio/relationship) into plain everyday intuition. Walk scoring bands/cutoffs slowly on a visual ruler tied to concrete decisions. Never drop a company, paper, or case study in a throwaway 1-sentence clause: either unpack what they built/did and discovered (`>= 2–3` concrete sentences) OR omit the name and teach the mechanism directly.
- **Narrator, Pacing & Conversational Craft:** Default narrator is **`Whiteboard Peer Educator`** (`whiteboard-peer` Voice Design, persisted in `<BOOK_DIR>/voice_config.json` & `book_memory.json`; auto-bootstrapped, **zero CP-1 voice menu**; offline fallback `Sadaltager`). Target **165–185 overall WPM**, **175–205 planned speech WPM**, **8–14% silence** (`<= 2.0s` non-ponder holds, `>= 50%` beats `<= 1.2s`, `>= 3.0s` `pause_and_ponder` at cognitive joints), dyadic peer voice (`"you and I"`, contractions `>= 0.5/100w`, `<short pause>`/`<breath>`, avg sentence `<= 19w`, `>= 1` `?`/4 min), `>= 150` w/term, Grover anti-misconception rule.
- **Triple-track beat text (`spoken_text` / `caption_text` / `display_latex`):**
  - `spoken_text` must be pure natural speech: zero raw LaTeX (`\frac`, `$x$`), SSML, `[stage directions]`, or `<long pause>` (use `visual_hold_s`).
  - Ban condescending phrases: `"obviously"`, `"clearly"`, `"trivially"`, `"as is easily seen"`, `"simply memorize"`.
- **Canonical `_C` palette (`<= 4` active semantic colors/frame, locked via `book_memory.json`):**
  - Hues: `BLUE #58C4DD`, `YELLOW #FFFF00`, `TEAL #5CD0B3`, `GREEN #83C167`, `RED #FC6255`, `ORANGE #FF862F`, `PURPLE #9A72AC`, `WHITE #FFFFFF`, `GREY_B #BBBBBB`, `GREY_D #444444`.
  - Surfaces & ink: canvas `#000000`, `CARD_BG #0D1117`, `CARD_BG_ELEVATED #161B22`, `CARD_BORDER #30363D`, `DARK_INK #010101`.
- **Frame geometry, Anti-Slide-Deck & IDs:** Keep visuals inside `SafeZone` (`x ∈ [-6.6, 6.6], y ∈ [-2.85, 3.5]`); reserve bottom 14% (`y ∈ [-4.0, -2.90]`) exclusively for captions. Enforce `>= 26pt` at 1080p, `<= 25` non-card words/frame, HTML cards `<= 75` rendered words (`<= 100` error), speech-vs-card overlap `<= 45%` dense (`> 65w`) / `<= 65%` slim (`<= 65w`), `manim_card <= 40%` runtime (`<= 55%` error), `<= 2` consecutive card scenes. Every `scene_id` must match `^scene_[0-9]{2}_[a-z0-9_]+$`.

---

## 3. ManimCE `v0.22.1` & Architecture B Hard Technical Bans

- **Ban ManimGL APIs:** Never use `ShowCreation`, `TexMobject`, `TextMobject`, `GraphScene`, `get_graph`, `CONFIG`, `FadeInFrom`, `FadeInFromDown`, `FadeInFromLarge`, or `OldTex`.
- **Ban ALL 10 hidden TeX classes in TeX-free `math_engine="typst"` mode:** Never call raw `MathTex`, `Tex`, `DecimalNumber`, `Integer`, `NumberLine`, `Axes`, `Variable`, `Matrix`, `DecimalMatrix`, `IntegerMatrix`, `Brace.get_text`, `Brace.get_tex`, `BarChart`, unwrapped `SampleSpace`, `Title`, `BulletedList`, `Label`, `LabeledDot`, `TransformMatchingTex`, `Graph(..., labels=True)`, or `DiGraph(..., labels=True)`.
- **Always use `lecture_kit` wrappers:** `LectureScene`, `Formula`, `morph_formula`, `SafeAxes`, `SafeNumberLine`, `SafeBarChart`, `SafeDecimal`, `SafeInteger`, `SafeVariable`, `SafeMatrix`, `SafeBraceLabel`, `SafeTitle`, `SafeBullets`, `SafeLabeledDot`, `SafeGraph`, `SafeSampleSpace`, `AnchorOverlayCard`, `card_group`, `swap_cards`, `AudioTimeline`, `SafeZone`, `fit_in_zone`, `_C`.
- **`Typst.init_colors()` dark-ink trap:** Never pass `#000000` for dark text inside bright `Typst(...)` elements (ManimCE flips pure black to white). Always use `DARK_INK` (`#010101`).
- **Ban external `SVGMobject` loading:** Never load external SVGs (D2, Mermaid, Graphviz, Matplotlib, HTML) into `SVGMobject`. Compile cards/swimlanes/plots via `render_assets.py` (Playwright Chrome / `d2lang` TALA / Matplotlib) to 3× RGBA PNG + `anchors.json` and mount with `AnchorOverlayCard`.
- **`ImageMobject` / `AnchorOverlayCard` rules:** Ban `LANCZOS`/`ANTIALIAS` resampling (Pillow `PERSPECTIVE` crash; keep `BICUBIC`). Limit `<= 5` composite cards/scene. Group with `Group`/`card_group` (never `VGroup`); morph with `FadeTransform`/`swap_cards` (never `Transform`).
- **Isolation & sandbox safety:** Isolate render caches under `04_scenes/<scene_id>/.manim_media/{draft_480p15,final_1080p30}/`. Inside `scene.py`, ban `mob.points += ...`, `manim.camera.*` internals, Cairo `ThreeDScene`, and unsafe calls (`subprocess`, `shutil`, `urllib`, `requests`, `http`, `socket`, `os.system`, `eval`, `exec`).

---

## 4. Audio-First TTS, Music, Sync & IP/License Guardrails

- **Never use `manim-voiceover`.** Synthesize and align narration FIRST into frame-quantized (`fps=30`) `03_audio/<scene_id>_audio_manifest.json`; silent Manim scenes consume it read-only via `AudioTimeline` and emit `actual_beat_offsets.json` for sample-exact FFmpeg assembly (`adelay=<frame*1600>S:all=1`).
- **Gemini 3.8 Flash TTS rules:** Pin `HttpOptions(api_version="v1beta")`, chunk into multi-beat Goldilocks `75–150`w windows (2–4 beats/chunk; warn single-beat `> 95w`; `<= 90` RPD), write raw RIFF WAV directly (verify magic bytes, no double-WAV), share narrator via `<BOOK_DIR>/voice_config.json` & `book_memory.json.voice_config_ref`, and enforce Stage 3 Audio QA (`chunk_wpm [135, 225]` / `125` dense, `active_wpm [150, 255]` / `140` dense, Check #4b `tail/head_active_speech_s <= 0.60s`, internal beat splits `<= -36 dBFS`).
- **Music strictly via cached `lyria-4` or `--no-music`:** `music_bed.py` resolves persistent local app-data cache inside Python (`${XDG_DATA_HOME:-$HOME/.local/share}/chapter-to-lecture/music` or `%LOCALAPPDATA%\chapter-to-lecture\music`), generating 4 mood stems once and reusing permanently. Never shell-expand `$PLUGIN_DATA/music`.
- **IP & license hygiene:** Never clone 3Blue1Brown Pi creatures; never bundle Vincent Rubinetti's music; never depend on `manim-dsa`, `ManimML`, or AGPL `PyMuPDF` (use `pypdfium2`); default `figure_policy: "redraw_first"`; never commit raw scans, PDFs, `lectures/`, or `.env`.

---

## 5. Workflow, Hook & Resumability Discipline

- **Mandatory HITL checkpoints:** Stop at **CP-0** (capture sanity) and **CP-1** (Subject-First outline, Standalone Scope & Silent-Omission Table, runtime budget & palette — **never** show a narrator voice menu at CP-1) before spending TTS/render compute; offer **CP-2** (480p15 draft + 3×3 contact sheets) before 1080p30 master.
- **Zero-tolerance AST hook:** Fix every `PostToolUse` hook error on `04_scenes/<scene_id>/scene.py` before running `render_scene.py`.
- **SHA-256 surgical rebuilds:** Respect `project.json` hashes — rebuild only invalidated chunks, assets, or scenes and re-stitch via lossless `-c:v copy` `assemble.py`.
