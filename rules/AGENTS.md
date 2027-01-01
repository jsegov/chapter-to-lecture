# Chapter-to-Lecture Plugin Guardrails

Always-on invariants for `chapter-to-lecture`. Full specs live in `skills/chapter-to-lecture/SKILL.md` & `references/`.

---

## 1. Plugin-Native Scope & Runtime Contract

- **Zero CLI:** `[tool.uv] package = false`, zero `[project.scripts]`, `12` locked deps. Never invoke a `ctl` binary.
- **100% local (zero Docker/cloud/TeX Live/Node.js):** Math uses `manim[typst]==0.22.1` + `tex2typst` (no `latex` unless `math_engine="latex"`). `WebScene` runs offline in Playwright Chrome/Edge + vendored MIT/ISC JS.
- **`uv run` & stdlib fast paths:** Keep `$PLUGIN_ROOT` immutable; bind `UV_PROJECT_ENVIRONMENT` outside repo (`SKILL.md` §0). Run `doctor.py --preflight` & `lint_scene.py` (incl. `scene.html` hook) via `uv run --no-project` (stdlib-only top-level; zero `.venv`).
- **Workspace boundary:** Store chapters strictly under gitignored `./lectures/<book_id>/<chapter_id>/` (book state: `../{book_memory,voice_config,visual_bible}.json`). Never write inside `$PLUGIN_ROOT`.
- **Vision & Gemini:** Stage 1 reads `inputs/normalized/*.png` via native `view_file` (`$0` OCR). `GEMINI_API_KEY` powers Stage 3 audio (`gemini-3.8-flash-tts`, `gemini-transcribe-1`, cached `lyria-4`) and optional Stage 4 GenMedia/QA (`gemini-nano-banana-3`, `gemini-decision-2`, `gemini-helium`; zero GCP/MCP).
- **Deliverables:** `05_output/lecture_final.mp4` (`1080p30` CFR H.264/AAC), `FFMETADATA1` chapters, `.srt`/`.vtt` captions, and `05_output/youtube_publish_pack.md` (`00:00` YouTube chapters, attribution, pinned comment).

---

## 2. 3Blue1Brown Pedagogy, Cinema Motion & Design Tokens

- **Standalone Arc & Closure:** Teach standalone (`18–26 min`, `6–9` scenes, 3–5 pillars). Open cold (`act0_stage_setting`/`act1_hook`, 60–120s): Empowerment Promise, stakes, 3–4 questions, concrete running example (`<= 2` framing terms/first 150w, `0` equations; formalism `>= 30%`). Enforce **4-Beat Causal Link** (*Failure -> Fix -> Breaking Point -> Sibling*) & **Closure** (explain `>= 45s` OR omit silently in `omitted_topics[]`).
- **Zero Book Credits / `"Further Reading"` (`L11`):** Zero chapter/page/figure/handout/ID leaks, spoken book/author shoutouts, or `"Further Reading"` end cards across **ALL beats (incl. final)**. Credit books only in `youtube_publish_pack.md` / YouTube description & muted HTML `.card-citation` footers; end on subject mastery.
- **Craft Laws:** Read **EVERY formula twice** (symbols -> plain intuition). Walk scoring bands on a visual ruler tied to decisions. Unpack any named company/paper (`>= 2–3` sentences) OR omit the name.
- **Narrator & Pacing:** Auto-bootstrap **`Whiteboard Peer Educator`** (`whiteboard-peer`; **zero CP-1 voice menu**; offline fallback `Sadaltager`). Target `165–185` overall / `175–205` active WPM, `8–14%` silence (`<= 2.0s` holds, `>= 50%` `<= 1.2s`, `>= 3.0s` `pause_and_ponder`), dyadic voice, `>= 150` w/term, Grover anti-misconception (`3b1b_style_spec.md`).
- **Triple-track text:** `spoken_text` must be pure speech — zero raw LaTeX, Unicode math, SSML, `[stage directions]`, or `<long pause>` (use `visual_hold_s`). Ban `"obviously"`, `"clearly"`, `"trivially"`, `"as is easily seen"`, `"simply memorize"`.
- **V5 Cinema Motion (`L12`–`L15`):** Cap `SPLIT_STAGE_COMPARE <= 20%`/scene (no consecutive splits, `<= 2` boxes/beat; `L14`); `>= 40%` `carry_morph` & `<= 20%` `fade_clear` (no consecutive; `L13`); single-asset static freeze `<= 20.0s` (`>= 3` shot types, `>= 2` camera moves; `L12`); Concrete-Before-Abstraction on first `eq_id` (`L15`); prefer unboxed `ParallaxDiorama`.
- **3-Theme `ThemeManifest` (`assets/themes/*.json`, `ctl_tokens.json`, `<= 4` hues/frame):** `warm_chalkboard` (default: `#19231F` slate, `#202D28` card, `#F2EDE2` chalk, `#93D2EC`/`#F2CF6D`/`#8DD4A0`/`#FAA99B`), `engineering_vellum` (`#F3EFE6`, `dark_inset` `#1C2126`), `editorial_broadsheet` (`#F6F3EC`); `DARK_INK #010101`, Bloom OFF (`enable_bloom=False`), `sat 1.04/1.02`.
- **Geometry & IDs:** Keep content/HUD in `SAFE_FRAME` (`x ∈ [-6.6, 6.6], y ∈ [-2.85, 3.55]`; WebScene `<= 925px` @ 1080p); bottom 14% caption-safe empty. Cards `<= 75w` (`> 100w` err), `manim_card <= 40%` (`<= 2` consecutive). Match `^scene_[0-9]{2}_[a-z0-9_]+$`.

---

## 3. ManimCE `v0.22.1`, Co-Equal `WebScene` & AST/DOM Guardrails

- **ManimCE Bans (`CTL001`–`CTL008`):** Ban ManimGL (`ShowCreation`, `TexMobject`, `GraphScene`, `get_graph`, `CONFIG`) and hidden TeX classes in `typst` mode (`MathTex`, `Tex`, `Axes`, `DecimalNumber`, `NumberLine`, `Matrix`, `Brace.get_text`, `BarChart`, `Title`; full 21-item ban list & `Safe*`/`CinemaKit` v2 wrappers in `lecture_kit_api.md`).
- **Dark-Ink, SVG & Images:** Use `DARK_INK` (`#010101`)—never `#000000`—in bright `Typst`/`Formula`. Ban external `SVGMobject` (use Lucide `SafeIcon`). Ban `LANCZOS`/`ANTIALIAS` (`BICUBIC` only). Group images via `Group`/`card_group`, morph via `FadeTransform`/`swap_cards`, cap `<= 5` distinct assets (`<= 8` raw `ImageMobject`s).
- **AST & Motion Traps (`CTL013`–`CTL022`):** Trace D2 routes via `card.trace_route(...)` (ban `TracedPath`, `CTL013`); no Greek Unicode in CMU Serif (`CTL014`); no `Indicate` on filled containers (`CTL015`); zero visual textbook/`"Further Reading"` leaks (`CTL016`); unboxed `ParallaxDiorama` (multi-layer), `bezel=False` on `FULL_BLEED`/stingers & box/header caps (`CTL017`); `start_micro_drift()` on dioramas only, NEVER math (`CTL018`); HUD-pinned `HeaderBar` (`pin_to_hud`/`hide_header`) on zooms (`CTL019`); no raw ASCII `<=`/`>=`/`!=`/`->`/`<-`/`=>` in display text (`CTL020`); polarity/legacy-void guard (`CTL022`).
- **Plane-Aware QA & Sandbox:** `verify_frame()` scopes checks by `CTL_PLANES` (`backdrop`/`diorama`/`scrim`/`content`/`hud`). Isolate `.manim_media/{draft_480p15,final_1080p30}/`. Ban `mob.points += ...`, `manim.camera.*`, Cairo `ThreeDScene`, and unsafe calls (`subprocess`, `requests`, `shutil`, `os.system`, `eval`, `exec`).
- **Co-Equal `WebScene` (`scene_engine: "web"`, `web_scene_api.md`):** 3D WebGL2 orbits, KaTeX/Flubber morphs, `@xterm/xterm` replays, trace streams, full-bleed `act_stinger_v2` (10 Tier-A templates or Tier-B `scene.html`). Serve offline over `https://ctl.local/**` from active theme + pure-MIT/ISC `assets/vendor/` (`<= 3 MiB`, SHA-256, **NO GSAP**, zero CDN). Enforce polarity-aware `WCTL001`–`WCTL008`, 4w 2D vs 1w WebGL2 guard, Seam B (`__ctlMode`/`__ctlTokens`/`__ctlData`/`__ctlAnchors`/`__ctlWidget`), DOM Gate C (`<= 925px`, `>= 24px`/`17px`, `p99.9 diff <= 2`).

---

## 4. Audio-First TTS, GenMedia 2027, Music & IP Hygiene

- **Never use `manim-voiceover`.** Synthesize & align narration FIRST into `30fps` `03_audio/<scene_id>_audio_manifest.json` (`words[]` drives `word_time()`/`wait_until_word()` & `ctl.wordTime()`); silent Manim & `WebScene` emit `actual_beat_offsets.json` + `sfx_events.json` for sample-exact assembly (`adelay=<frame*1600>S:all=1`).
- **Gemini `v1beta` TTS & 2027 GenMedia/QA (`gemini_qa.py`, `visual_craft_and_genmedia.md`):**
  - TTS (`gemini-3.8-flash-tts`): `75–150w` chunks (`<= 90` RPD), raw RIFF WAV, `<BOOK_DIR>/voice_config.json`, 5-point Audio QA + Check #4b (`<= 0.60s`) + `<= -36 dBFS` splits.
  - NB3 (`gemini-nano-banana-3`): `1..6` layers, `thinking_level="medium"`, **NO `service_tier="flex"` on Interactions** (`ValueError`); `--batch` routes stateless `layers==1` to 50%-off `generateContent` Batch, real modality-split billing.
  - Gate B.5: NumPy telemetry -> **`gemini-decision-2`** triage (`~$0.0003`) -> escalate failures/low-conf to **`gemini-helium`** (`thinking_level="low"`, 95% cache) for critique & OCR erase tokens.
- **Music & IP Hygiene:** Cached `lyria-4` (`music_bed.py`, never shell-expand `$PLUGIN_DATA/music`) or `--no-music`. Zero Pi creatures, Rubinetti music, `manim-dsa`, `ManimML`, AGPL `PyMuPDF` (`pypdfium2`), or GSAP; `figure_policy: "redraw_first"`; never commit scans, PDFs, `lectures/`, `youtube_publish_pack.md`, `web_gate_c_report.json`, or `.env`.
- **Stage 2b & World (`computed_truth_lab.md`, `story_world_and_genmedia.md`):** `run_experiments.py` (`L16`/`CTL021`, pure NumPy, `<=6px` depth); `PLATE_ORDER` (`ref_world_campus`, `ref_metaphor_object`, `ref_human_cast`, `ref_backdrop_texture`), `--init-world` (`cast_poses_rgba.png`, `.cube` LUT), `omni_video`, vertical stems.
- **Critic (`critic_loop_guide.md`):** `critic_audit.py` 3.5/4.5/6 (OCR grep, `>=1s`, `t=0:00–0:08` inline preview continuity, 90s CP-2).
- **Stage 6b (`multiformat_distribution.md`):** `{thumbnails,compile_shorts,export_explorable,dub_lecture}.py` (4-layout `big_number_poster`/`full_bleed_paradox`/`magnified_anomaly`/`split_reality`, `0–3w` zero-jargon `1080p`/`--uhd 4K` `10 MB` cap, Dual Curiosity×Prestige VLM gate), `--youtube-endscreen`, `L17`; 16:9 sidecar only, standalone audio.

---

## 5. Workflow, Hook & Resumability

- **Mandatory HITL:** Stop at **CP-0** (capture), **CP-0.5** (`$0` `--recommend-theme --preview-sheet` -> `theme_picker_sheet.png`), and **CP-1** (outline, Closure/Omission table, runtime, theme & `visual_bible.py` — zero voice menu) before TTS/GenMedia spend; offer **CP-2** (`480p15` draft + contact sheets) before `1080p30`.
- **Zero-Tolerance `PostToolUse` Hook (`hooks.json`):** Fix every `CTL001`–`CTL022` (`scene.py`) and auto-delegated `WCTL001`–`WCTL008` (`scene.html`) error before `render_scene.py`.
- **SHA-256 Rebuilds:** Respect `project.json` hashes — rebuild only invalidated nodes and re-stitch mixed Manim + `WebScene` via lossless `-c:v copy` `assemble.py`.
