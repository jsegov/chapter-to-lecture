# Multi-Format Distribution, Localization & Accessibility Guide (V5 Phase 3)

Load this reference during **Stage 6b (Optional Multi-Format Distribution & Accessibility)** — or right after Phase 1 when fast-tracking Milestone 3A (`thumbnails.py`). Every CLI flag, threshold, geometry box, schema contract, and output path below is locked 1:1 to `scripts/thumbnails.py`, `scripts/compile_shorts.py`, `scripts/export_explorable.py`, `scripts/dub_lecture.py`, `scripts/assemble.py`, `scripts/lint_storyboard.py`, `scripts/doctor.py`, and `templates/{thumbnails,shorts,explorable,motion}/`.

---

## 1. Architecture, Standing Contracts & Scope Discipline

Phase 3 compiles the lecture's **single semantic source** (`02_pedagogy/director_storyboard.json`, word-aligned `03_audio/*_audio_manifest.json`, clean `03_audio/music_bed_48k.wav` + `03_audio/sfx_bus_48k.wav` + `lyria-4` vertical stems, zero-text NB3 plates, dual-mode `WebScene` widgets, and frozen SHA-256 `02_pedagogy/experiments/<exp_id>.json`) into four optional YouTube-and-web deliverables:

| Milestone | Script & Templates | Output Pack (`05_output/`) | Typical 2027 Spend |
|---|---|---|---|
| **3A — Dynamic Thumbnails** *(Fast-trackable after Phase 1)* | `thumbnails.py` + `templates/thumbnails/{thumb_dynamic_16x9,youtube_feed_sheet}.html` | `thumbnails/thumb_{A,B,C}_<slug>.png`, `youtube_feed_mockup.png`, `thumbnail_plan.json`, `packaging_qa_report.json`, `localized/<lang>/` | **`~$0.11`** Standard / **`~$0.06`** `--batch` + **`$0.00`**/locale |
| **3B — Native 9:16 Shorts** | `compile_shorts.py` + `templates/shorts/{_base_short_9x16,short_plate_story,short_math_widget,short_workbench_clip}.html` | `shorts/short_0{1..3}_<slug>.{mp4,vtt}`, `short_0<k>_safezone_qa.png`, `shorts_manifest.json`, `shorts_upload_notes.md` | **`$0.00`** (`~$0.002` optional `--hook-tts` / `--use-vlm-shortlist`) |
| **3C — Dual-Mode Explorable** | `export_explorable.py` + `templates/explorable/_base_explorable.html` | `explorable.html` (`<= 2.5 MB`, ~500–680 KB typical; or `--static-dir`), `explorable_preview.png` | **`$0.00`** deterministic local compile |
| **3D — MLA Dubs, CJK, End-Screen & AD** | `dub_lecture.py` + `assemble.py` + `lint_storyboard.py` + `templates/motion/youtube_endscreen_coda.html` | `dubs/<lang>/{dub_<lang>.m4a,captions_<lang>.{vtt,srt},youtube_metadata_<lang>.json,dub_report_<lang>.json}`, `accessibility/{audio_description_en.m4a,ad_script_en.json}` | **`~$0.52`**/lang Batch (`flash-tts`) · **`~$0.47`**/lang (`flash-lite-tts` opt-in) · **`~$0.05–$0.12`** AD · **`$0.00`** CJK/end-screen/`L17` |

**Locked Standing Invariants:**
- **100% Local Open-Source MIT Plugin:** Zero new PyPI deps (`pyproject.toml` locked at `12`, zero `scipy`), zero GSAP, zero bundled CJK `.ttf` fonts, zero Docker/GCP/Vertex/MCP, `GEMINI_API_KEY` only.
- **Standalone Spoken Audio Purity:** Primary lecture narration NEVER says `"Chapter 4"`, `"subscribe"`, `"click here"`, or `"open the interactive lab in the description"`. All external links and book attributions live exclusively in `05_output/youtube_publish_pack.md`.
- **Hard Sidecar Caption Law on 16:9:** `assemble.py` **NEVER** burns captions into 16:9 video frames (burned English captions collide with YouTube Multi-Language Audio tracks). 16:9 ships clean sidecar `.vtt`/`.srt`; burned kinetic karaoke captions live strictly on 9:16 Shorts.
- **Explicitly Rejected Derivatives (Scope Discipline):** Do **NOT** emit static Reveal.js/PDF slide decks, Anki flashcards, study sheets, `"Further Reading"` end cards, or raw unedited Spotify/Apple RSS podcast feeds (lectures are inherently visual-deictic). Instead, use the **`$0.00` YouTube Podcasts playlist tip** in `youtube_publish_pack.md` (marking the book's YouTube playlist as a Podcast in Studio unlocks YouTube Music audio/video switching automatically).

---

## 2. Milestone 3A — Visual-Bible Dynamic Thumbnail Studio (`thumbnails.py`)

Generates **3 genuinely distinct, concept-legible `1280×720` (`< 2 MB`)** thumbnail + title pairs built for YouTube's **Dynamic Thumbnails** & A/B Test & Compare (**Watch-Time Share** optimization, never color swaps of a single plate).

### 2.1 CLI Invocation & Flags
```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/thumbnails.py" \
    --workspace "<CHAPTER_DIR>" \
    [--plan "<CHAPTER_DIR>/05_output/thumbnails/thumbnail_plan.json"] \
    [--batch] \
    [--locales es-419,ja-JP] \
    [--video-uri "<GEMINI_FILES_URI>"] \
    [--skip-vlm-qa] \
    [--dry-run] \
    [--force] \
    [--json]
```
- `--batch`: Routes NB3 `16:9` `1K` hero synthesis through 50%-off stateless `generateContent` JSONL Batch (`$0.0168`/plate vs `$0.0336` Standard; **NEVER** NB3 `service_tier="flex"`).
- `--locales`: Composites `$0.00` localized PNGs over the **exact same cached zero-text NB3 16:9 PNG** (`05_output/thumbnails/localized/<lang>/thumb_{A,B,C}_<slug>_<lang>.png`).
- `--video-uri`: Optional Gemini Files API URI (e.g. reused from Stage 4.5/6 `critic_audit.py` to skip re-upload latency) sliced strictly to **`0s..35s`** (`VideoMetadata(start_offset="0s", end_offset="35s")`, Gate 2 Hook 7.8, `~$0.0055` uncached) to verify first-30s packaging-to-promise alignment without relying on cross-schema implicit prefix caching.
- `--dry-run`: Synthesizes deterministic `$0.00` hero placeholders and skips all Gemini API calls.

### 2.2 Schema Contract, Hero Art & Anti-Regression Craft Laws
1. **Mandatory Beat-Cited Ground Truth (`ThumbnailConceptSpec`):** Every candidate (`concept_id: "A" | "B" | "C"`, `hook_archetype: "paradox_metric" | "human_conflict" | "mechanism_visual"`) MUST bind `cited_beat_id` (`^s[0-9]{2}_b[0-9]{2}$`) to an existing beat in `director_storyboard.json`. Before generation or QA, `thumbnails.py` extracts that beat's `spoken_text`, `caption_text`, `display_latex`, and optional Stage 2b `experiment_ref` metrics into a verified `GroundTruthClaim`.
2. **Right-Weighted Zero-Text `16:9` `1K` NB3 Hero Art:** Synthesizes `1344×756` (`thinking_level="medium"`, `STRICT_ZERO_TEXT_CLAUSE`, conditioned on `BookVisualBible` + optional Story World props/silhouettes) and resizes via `PIL.Image.Resampling.BICUBIC` to exact `1280×720` (`< 2,097,152` bytes; quality-95 JPEG fallback only if PNG exceeds `2 MB`).
   - **Left Negative-Space Lock:** Holds `x: 0..46%` as clean `#06090F` obsidian atmospheric void; anchors domain-legible concrete hero objects in `x: 48..96%` (banning generic abstract crystals/monoliths).
   - **Strict RGBA Reuse Guard:** `reuse_transparent_plate` is **rejected with `ValueError`** unless the image is `mode == "RGBA"`, `>= 64×64`, non-empty, and has **`alpha == 0` on all 4 corners** (opaque 4:3 video plates are NEVER pasted onto 16:9 thumbnails).
3. **Typography & Mobile Squint Laws (`thumb_dynamic_16x9.html` via `PlaywrightCardRenderer.render_static_viewport`):**
   - **Upright `Inter-Bold` ONLY:** Strictly bans `CMU Serif`, italic serif fonts (italic `κ` reads as cursive `x` at mobile scale), and sub-`36px` kicker/episode pills.
   - **Layout Bounds:** Max `2` text elements, `<= 5` total displayed words, `headline_primary >= 72px`, `headline_secondary >= 56px`, placed strictly inside `x: 56..600, y: 120..600` — **100% clear of YouTube's bottom-right duration badge (`x: 1120..1264, y: 652..706`)**.
   - **OS CJK Font Fallback & Glyph-Tofu Check (Gate 2 Hook 7.5):** Zero CJK `.ttf` fonts are bundled in git; CJK locales use OS fallback chain `"Inter", "Noto Sans CJK JP", "Noto Sans CJK SC", "Hiragino Sans", "Yu Gothic", sans-serif` verified via Playwright canvas glyph-tofu check (`missing_glyph_ratio == 0`), emitting `sudo apt-get install fonts-noto-cjk` on Linux if tofu boxes appear.
4. **Multi-Scale Feed Mockup & 2-Stage Math-Consistency VLM Gate (`gemini_qa.py`):**
   - Renders `05_output/thumbnails/youtube_feed_mockup.png` (`youtube_feed_sheet.html`) showing all 3 candidates at **`380×214px`** (with exact lecture duration badge + paired title) AND **`168×94px`** mobile squint previews beside `style_contact_sheet.png`.
   - **Stage 1 (`gemini_qa.run_decision_triage`, `gemini-decision-2`):** Scores 7 atomic gates per candidate (`mobile_168px_legible`, `visual_bible_cohesive`, `concept_metaphor_clear`, `title_thumb_non_redundant`, `math_consistent_with_beat`, `duration_badge_unobstructed`, `no_clickbait_tropes`).
   - **Stage 2 (`gemini_qa.run_helium_structured_audit`, `gemini-helium`, `thinking_level="low"`):** Grades `youtube_feed_mockup.png` + `style_contact_sheet.png` + paired titles + `GroundTruthClaim` JSON (+ optional `0s..35s` `--video-uri` slice):
     - **Hard Block:** `factual_math_check == "FAIL"` ALWAYS fails the candidate regardless of visual cohesion score (e.g., blocking positive `κ = 0.48` paired with *"Worse Than a Coin Flip"*).
     - **Cohesion Calibration:** Accepts `>= 3.4` when all binary flags pass (`>= 4.0` strict); flags lexical title/thumbnail redundancy when `>= 50%` of thumbnail content tokens duplicate `paired_title`.
     - **Bounded Repair:** Max **1 free Playwright copy-only retry (`$0.00` NB3 spend)** when visual art passes but copy/math/legibility needs adjustment; writes `packaging_qa_report.json` and updates the Dynamic Thumbnails block (`<!-- CTL_SPEC3_DYNAMIC_THUMBNAILS_START -->`..`_END`) in `05_output/youtube_publish_pack.md`.

---

## 3. Milestone 3B — Code-Native 9:16 YouTube Shorts Compiler (`compile_shorts.py`)

Compiles **2–3 self-contained `35–60s` vertical `1080×1920 @ 30fps CFR bt709`** responsive re-layouts (**NOT** horizontal 16:9 crops) straight from the semantic beat graph, word-aligned audio, RGBA/NB3 plates, and dual-mode `WebScene` widgets.

### 3.1 CLI Invocation & Flags
```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/compile_shorts.py" \
    --workspace "<CHAPTER_DIR>" \
    [--select s03_b05:s03_b06] \
    [--max-shorts 3] \
    [--min-duration-s 35.0] \
    [--max-duration-s 60.0] \
    [--template auto|short_plate_story|short_math_widget|short_workbench_clip] \
    [--hook-tts] \
    [--use-vlm-shortlist] \
    [--workers 4] \
    [--dry-run] \
    [--json]
```
- **Cluster Selection & 3-Beat Grammar:** Auto-discovers contiguous `35–60s` spans prioritizing `short_clip_eligible: true`, concrete hooks, paradox reveals, and `pause_and_ponder` puzzles (or honors explicit `--select`). When `> 3` candidates exist, `--use-vlm-shortlist` ranks them via `gemini_qa.run_decision_triage()` with Gate 2 Hook 7.4 cutoff **`standalone_hook_strength >= 0.70`** (`2.80/4.0`). Optional `--hook-tts` synthesizes a `2.5–3.5s` cold-open hook strictly on the **locked Book Voice ID** (`~$0.002`, zero new voice creation, `15ms` `qsin` splice).
- **Worker RAM Guard:** Playwright frame-sharding workers auto-cap at **`2` on `<= 8 GiB` RAM hosts** (Gate 1/2 RSS measurement).

### 3.2 Full-Bleed 9:16 Geometry, Locked `840×960` Safe Box & Automated QA Gates
```text
y = 0     | TOP DEAD ZONE (288px): Search/Shorts chrome    |  FULL-BLEED ART & VIGNETTE ONLY
y = 288   | [48px L]  UI-CLEAR TEACHING SAFE BOX  [192px R]|  x: 48..888 (840px), y: 288..1248 (960px)
          |           • Top Band (y: 296..410): Hook Title |  100% of [data-safe-ui] elements stay inside!
          |           • Core Stage (y: 420..1015): Visuals |
          |           • Lower Band (y: 1030..1236): Karaoke|
y = 1248  | BOTTOM DEAD ZONE (672px): Handle/Title/Related |  FULL-BLEED ART + DARK SCRIM (y: 1200..1920)
y = 1920  (width = 1080)
```
- **Templates (`templates/shorts/`):** `_base_short_9x16.html` (shared `1080×1920` viewport, `ctl_tokens.json`, `https://ctl.local/**`, karaoke renderer, `[data-safe-ui]` container), `short_plate_story.html`, `short_math_widget.html`, `short_workbench_clip.html`.
- **Full-Bleed Layer Stack (Zero Void, Zero 4:3 Seams):**
  - **Layer 0–1:** Edge-to-edge obsidian canvas + full-bleed RGBA NB3 plates / `visual_bible/poses/pose_{1..6}_*.png` / dual-mode `WebScene` graphics. Legacy opaque plates automatically receive a **`64px` elliptical radial-alpha feather** (`feather_opaque_plate_elliptical`) so hard rectangular box seams never appear. Omni clip slices apply **`book_unifier.cube` verbatim** via FFmpeg `lut3d` (Gate 2 Hook 7.4).
  - **Layer 2:** Top dark vignette (`y: 0..288`) + bottom contrast scrim (`y: 1200..1920`) keeping YouTube's white UI chrome crisp.
- **Burned Word-Synced Karaoke + Sidecar `.vtt`:** Driven by `BeatAudioTiming.caption_words[]` (fallback `words[]`), grouping `2–4` words (`<= 18` Latin or `<= 10` CJK chars/line, max 2 lines) in upright `Inter-Bold` (`46–52px`) inside `x: 64..872, y: 1030..1236` at `30fps` frame accuracy (`await window.__ctlSetTime(t)`), paired with sidecar `short_0<k>_<slug>.vtt`.
- **Automated QA Gates & Guide Sheet:**
  - **`SHORT_SAFE_BOX`:** Verifies every `[data-safe-ui]` element across every `1.0s` sample and word-cue timestamp stays strictly within `x ∈ [48, 888], y ∈ [288, 1248]` with zero overflow or overlap.
  - **`SHORT_ART_COVERAGE`:** Samples pre-scrim luminance/chroma variance outside the `840×960` box to reject flat dead-void regressions.
  - Emits **`05_output/shorts/short_0<k>_safezone_qa.png`** with translucent red dead-zone overlays for 2-second visual confirmation.
- **Clean Stem Audio Mastering & Related Video Funnel:**
  - Slices exact voice (`voice_master_48k.wav`) + SFX (`sfx_bus_48k.wav`) + book `lyria-4` vertical stem (`full_arrangement.wav` / `stem_tension.wav`), **inspecting `vertical_manifest.json["phase_locked"]`** (Gate 2 Hook 7.7) and applying a **`2.5s` equal-power `acrossfade` loop fallback** whenever `phase_locked == false`. Mixes via `assemble.mix_pre_master()` + `assemble.run_two_pass_loudnorm()` (`-14.0 LUFS`, `<= -1.0 dBTP`, `LRA=11.0`) and encodes `1080×1920 @ 30fps CFR bt709` (`libx264 high@4.1 yuv420p`, AAC `48 kHz` `192k`, `-movflags +faststart`).
  - Emits `05_output/shorts/shorts_manifest.json` & `shorts_upload_notes.md` (math-verified titles `<= 60` chars, **strictly banning `#shorts` tag spam**, and a **Related Video** Studio funnel checklist pointing to the 16:9 lecture + exact chapter timestamp) and replaces **`<!-- CTL_SPEC3_SHORTS_LINKS -->`** inside `05_output/youtube_publish_pack.md`.

---

## 4. Milestone 3C — Dual-Mode Interactive Web Explorable (`export_explorable.py`)

Compiles a **zero-dependency, zero-CDN single-file `05_output/explorable.html`** (`<= 2.5 MB` budget, ~`500–680 KB` typical) directly reusing Seam B dual-mode `WebScene` widgets and Stage 2b frozen `ExperimentArtifact` JSON — giving HN/Reddit/LinkedIn/blog readers an interactive lab with exact `youtu.be/<ID>?t=<sec>` chapter deep-links.

### 4.1 CLI Invocation & Post-Upload Patch Flow
```bash
# 1. Compile local zero-dependency explorable + run Dual-Viewport Playwright QA
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/export_explorable.py" \
    --workspace "<CHAPTER_DIR>" \
    [--youtube-id "<11_CHAR_ID>"] \
    [--explorable-url "https://example.com/explorable.html"] \
    [--embed-fonts] \
    [--static-dir "<CHAPTER_DIR>/05_output/explorable_site"] \
    [--out "<CHAPTER_DIR>/05_output/explorable.html"] \
    [--skip-qa] \
    [--json]

# 2. Fast 1-second post-upload deep-link patch (after uploading 16:9 lecture to YouTube)
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/export_explorable.py" \
    --workspace "<CHAPTER_DIR>" \
    --patch-youtube-id "<11_CHAR_ID>" \
    [--explorable-url "https://example.com/explorable.html"] \
    --json
```

### 4.2 Dual-Mode Contract, Payload Discipline & Dual-Viewport QA Gate
1. **Seam B Dual-Mode Activation (`templates/explorable/_base_explorable.html`):** Sets `window.__ctlMode = "interactive"` and mounts `window.__ctlWidget.mountInteractive(containerEl, payload)` sharing pure `renderState()` across 16:9 video, 9:16 Shorts, and browser exploration (`kappa_chance_explorer`, `eval_harness_replay`, `sim_playground_canvas`, `data_morph_katex`).
2. **SHA-256 Ground-Truth Hydration:** Loads `director_storyboard.json`, verifies frozen `02_pedagogy/experiments/<exp_id>.json` via `run_experiments.load_and_verify_experiment()` (mirroring its Epistemic Honesty disclosure whenever simulated runs appear), reads `assembly_report.json` `chapters[]` for `youtu.be/<ID>?t=<sec>` deep-links, and embeds data safely inside `<script type="application/json" id="ctl-explorable-data">`.
3. **Selective Minimal Vendor Inlining & File Budget:** Inlines `ctl_tokens.json` CSS tokens and **ONLY** the MIT/ISC vendor libs from `assets/vendor/` actually required by mounted widgets (never dumping unused `three.module.js` or `@xterm/xterm`), downscales optional before/after scrubber plates to `<= 960px` (`BICUBIC`), and defaults to lean system sans/mono fallbacks (`--embed-fonts` opt-in). If a heavy multi-widget chapter exceeds `2.5 MB`, pass `--static-dir <DIR>` for a clean multi-file `<DIR>/index.html` + `assets/` bundle.
4. **Dual-Viewport Playwright QA Gate (`1280×900` Desktop + `390×844` Mobile):**
   - Blocks every non-`file://`/non-`data:` network request via `page.route("**/*", abort_external)` (**`0` external requests** hard gate).
   - Asserts **`0` uncaught JS / `console.error` errors**, **`0` horizontal overflow** (`scrollWidth <= clientWidth`), and **`0` pairwise overlaps** among `[data-no-overlap]` labels, axis ticks, and controls.
   - **`EXPLORABLE_PRESET_MATH` Functional Self-Test:** Programmatically clicks 1-click chapter presets (`85%/80% Email Case` -> `P_e = 71.0%, κ = 0.48`; `98/2 Skew Trap` -> `P_e = 87.3%, κ = 0.25`) and asserts rendered DOM values match Python ground truth within `0.005`. Saves `05_output/explorable_preview.png`.
5. **Vendor-Neutral Hosting & YouTube Publish Pack Update:** `export_explorable.py` compiles strictly locally (zero cloud SDKs or automatic deploys). Creators drop `explorable.html` onto **GitHub Pages**, **Cloudflare Pages**, **Netlify Drop**, or any static site, and `--patch-youtube-id` populates **`<!-- CTL_SPEC3_EXPLORABLE_LINK -->`** in `05_output/youtube_publish_pack.md` (alongside the `$0` YouTube Podcasts playlist tip).

---

## 5. Milestone 3D — Same-Voice MLA Dubbing, CJK Captions, Opt-In End-Screen & Accessibility

### 5.1 Same-Voice Cross-Lingual Multi-Language Audio (`dub_lecture.py`)
```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/dub_lecture.py" \
    --workspace "<CHAPTER_DIR>" \
    --lang es-419 [--lang ja-JP] \
    [--tier A|B] \
    [--tts-mode batch|flex|standard] \
    [--tts-model gemini-3.8-flash-tts|gemini-3.8-flash-lite-tts] \
    [--emit-wav] \
    [--skip-transcribe] \
    [--skip-thumbnails] \
    [--dry-run] \
    [--json]
```
- **Locked Same-Voice Timbre Invariant:** Resolves the book's locked Voice Design ID (`voice_config.json`) via `tts_align.resolve_voice_config()` and **HARD-ASSERTS `bootstrap_voice()` is NEVER invoked** (zero new stored voices against Gemini's 200-voice quota).
- **Gate 2 Hook 7.1 Model Default:** Defaults to **`gemini-3.8-flash-tts` Batch** (`~$0.52`/lang, live Audio QA `3.5/5.0 >= 3.3` on locked designed voice), with **`--tts-model gemini-3.8-flash-lite-tts`** exposed as a verified HTTP-200 budget opt-in (`~$0.47`/lang, `3.0/5.0` timbre).
- **Tier-A Default vs. Opt-In Tier-B (`--tier`):**
  - **`--tier A` (Default — Single-URL YouTube MLA):** Reuses the 16:9 video untouched (`$0` video re-render) and consolidates all global watch time onto one YouTube URL (`dub_<lang>.m4a` + CJK-safe `captions_<lang>.{vtt,srt}` + `$0` localized thumbnails + `youtube_metadata_<lang>.json`).
  - **`--tier B` (Opt-In):** Emits `05_output/dubs/<lang>/strings_<lang>.json` for localized `WebScene` label/header re-rendering while still reusing 100% of zero-text NB3 plates at `$0.00`.
- **Isochronic Beat-Budget & `<= 1.12×` `atempo` Safety Valve:**
  - Computes per-beat budget `window_s = speech_s + 0.60 * hold_s` (target `<= 1.05×` source speech) using Gate 2 Hook 7.6 calibrated `LOCALE_CHARS_PER_SEC` (`es: 16.5`, `ja: 6.8`, `pt: 15.5`, `fr: 15.0`, `de: 14.0`, `it: 15.5`, `ko: 9.0`, `zh: 6.5`, default `14.5`).
  - After synthesis: `ratio <= 1.00` -> direct placement (`atempo = 1.00`); `1.00 < ratio <= 1.12` -> gentle pitch-safe FFmpeg `atempo`; `ratio > 1.12` -> **1 automatic `0.82×` tightened translation retry** + re-synthesis, hard-capped at **`<= 1.12×`** (borrowing up to `0.85 * hold_s` with an explicit warning in `dub_report_<lang>.json` rather than chipmunking narration).
- **Sample-Exact Stem Mastering & Studio Handoff:** Places every beat at exact English `effective_timeline_start_s` (`adelay=<frame*1600>S:all=1` @ 48 kHz matching `timeline.total_samples`) into `voice_master_48k_<lang>.wav`, mixes over untouched `03_audio/music_bed_48k.wav` + `03_audio/sfx_bus_48k.wav` via `assemble.mix_pre_master()` + `run_two_pass_loudnorm()` (`-14.0 LUFS`, `-1.0 dBTP`) -> `05_output/dubs/<lang>/dub_<lang>.m4a` (+ optional lossless `dub_<lang>.wav` with `--emit-wav`). Runs `transcribe_with_gemini(language=<lang>)` for locale-aware captions, triggers `thumbnails.py --locales <lang>` (`$0.00`), and records the YouTube Studio reminder to **delete any auto-generated YouTube Auto-Dub track** before uploading custom MLA.

### 5.2 CJK-Safe Sidecar Captions (`assemble.py --caption-locale`, `tts_align.py`)
`CaptionLocaleProfile` + `resolve_caption_locale_profile(locale, sample_tokens)` preserve bit-identical English wrapping while fixing character-tokenized CJK streams (`今`, `度`, `は`):
- **Latin (`None`, `en-*`, `es-*`, `fr-*`, `pt-*`, `de-*`):** `join_mode="space"`, `<= 42` chars × 2 lines, ASCII clause punctuation `".?!;:,—"`.
- **No-Space CJK (`ja-*`, `zh-*`, `yue-*`, or auto-detected `>= 35%` CJK chars):** `join_mode="cjk_smart"` (joins with `""` — zero phantom spaces — inserting a single ASCII space ONLY between adjacent ASCII alphanumeric tokens like `"Cohen's κ"`), **`<= 20` full-width display units** (`1.0` CJK / `0.5` ASCII) × 2 lines, CJK punctuation bonus (`。？！、；：…—`), and **kinsoku line-start guard** forbidding Line 2 from starting with `。、？！）」』】・`.
- **Korean (`ko-*`):** `join_mode="space"`, `<= 24` full-width display units preserving *eojeol* spaces.
- Pass `--caption-locale <bcp47>` to `assemble.py` when assembling localized runs; **NEVER** burn captions into 16:9 video frames.

### 5.3 Opt-In Stream-Parity `--youtube-endscreen` Coda (`assemble.py`)
```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/assemble.py" \
    --workspace "<CHAPTER_DIR>" --quality final \
    --youtube-endscreen [--endscreen-duration-s 15.0]
```
- **Default OFF (Zero Legacy Impact):** Omitting `--youtube-endscreen` keeps `compute_assembly_input_hash()` and default `lecture_final.mp4` bit-identical to V1–V4. Duration clamps to `[10.0, 20.0]` seconds (default `15.0s`).
- **Lossless `-c:v copy` Parity:** Renders `templates/motion/youtube_endscreen_coda.html` (lazy Playwright import inside `--youtube-endscreen` branch only, with pure-FFmpeg obsidian fallback) matching exact `QUALITY_PROFILES[quality]` (`final` 1080p30 High@4.1 gop 60 timescale 30000; `draft` 480p15 level 3.1 gop 30 timescale 15000) so `mux_final_mp4()` appends via `concat_list.txt` with **`used_stream_copy == True`**.
- **Standalone Audio & Safe Docks (`1920×1080`):** Spoken narration finishes completely inside the final lecture scene (`0` spoken plugs during the coda); ambient `lyria-4` music continues with a `+2 dB` swell and `2.5s` exponential fade-out (respecting `vertical_manifest.json["phase_locked"]` with `2.5s` `acrossfade` fallback). Quiet domain title sits strictly inside `x: 96..820, y: 96..250`, leaving unobstructed YouTube Studio docks for the **`640×360` Video/Playlist Card (`x: 112..752, y: 390..750`, clear to `862×485`)** and **`296×296` circular Subscribe button (center `(1460, 570)`, `x: 1312..1608, y: 422..718`, `>= 120px` above player bar)**.

### 5.4 Accessibility Suite — Rule `L17` & Opt-In Descriptive Audio (`--descriptive-audio`)
1. **Always-On `$0.00` Rule `L17` — Concept-Named Deixis Guard (`lint_storyboard.py`):**
   - WARNING-only check (tracked in `LintMetrics.deixis_warning_count`) scanning every beat's `spoken_text` for bare color/spatial shape pointers (`"look at the red box on the left"`, `"that green bar"`).
   - **Self-Describing Exemption:** Passes cleanly when a concrete semantic domain noun from `symbol_palette`, `new_technical_terms`, `chapter_knowledge.json`, or a compound concept modifier appears within `±6` words (e.g., `"that blue Pass-Pass corner"`, `"the coral false-positive tail"`).
2. **Opt-In YouTube Studio Descriptive Audio (`dub_lecture.py --descriptive-audio`, `~$0.05–$0.12`):**
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/dub_lecture.py" \
       --workspace "<CHAPTER_DIR>" \
       --descriptive-audio \
       [--ad-voice Charon|Iapetus] \
       [--dry-run] \
       [--json]
   ```
   - **Distinct Secondary Voice Lock:** Uses prebuilt `Charon` (default) or `Iapetus` (`CURATED_PREBUILT_VOICES`; zero new Voice Design creation) so blind viewers cleanly distinguish the visual describer from the single primary narrator (`Whiteboard Peer Educator`).
   - **Gap-Aligned Zero-Collision Mix:** Scans natural silent gaps **`>= 1.4s`** across `ReconciledTimeline` enforcing a **`0.35s` safety margin** before and after every narrator utterance; scripts terse neutral visual descriptions capped at `floor((gap_s - 0.30) * 2.8)` words via `gemini-helium`; ducks `music_bed_48k.wav` by **`-10.0 dB`** under AD cues; loudnorms to `-14.0 LUFS` / `-1.0 dBTP` -> emits **`05_output/accessibility/audio_description_en.m4a`** + **`ad_script_en.json`** for **YouTube Studio -> Languages -> Descriptive audio**.

---

## 6. Diagnostics & Phase 3 Output Map

- **Advisory `doctor.py` Check:** `doctor.py --full` validates `OPTIONAL_V5_FFMPEG_FILTERS = ("lut3d", "atempo")` non-blockingly (leaving `REQUIRED_FFMPEG_FILTERS` untouched) so users get an early warning if FFmpeg lacks `atempo` for isochronic MLA dubbing.
- **Generated Artifacts (Strictly Gitignored under `<CHAPTER_DIR>/05_output/`):**
  ```text
  05_output/
  ├── thumbnails/
  │   ├── thumb_{A,B,C}_<slug>.png        # 1280x720 (< 2 MB) Dynamic Thumbnails
  │   ├── youtube_feed_mockup.png         # 380x214 + 168x94 dark-mode feed sheet
  │   ├── thumbnail_plan.json             # Cited-beat plan + localized copy
  │   ├── packaging_qa_report.json        # 2-stage Math-Consistency + VLM QA report
  │   └── localized/<lang>/               # $0.00 localized thumbnails
  ├── shorts/
  │   ├── short_0{1..3}_<slug>.mp4        # 1080x1920 @ 30fps CFR bt709 (-14 LUFS)
  │   ├── short_0{1..3}_<slug>.vtt        # Clean sidecar captions
  │   ├── short_0{1..3}_safezone_qa.png   # 840x960 UI-clear safe-zone QA overlay
  │   ├── shorts_manifest.json            # Automated SHORT_SAFE_BOX & SHORT_ART_COVERAGE audit
  │   └── shorts_upload_notes.md          # Related Video Studio funnel guide (zero #shorts spam)
  ├── explorable.html                     # Zero-CDN single-file interactive lab (<= 2.5 MB)
  ├── explorable_preview.png              # Dual-viewport Playwright QA confirmation shot
  ├── dubs/<lang>/
  │   ├── dub_<lang>.m4a                  # Same-voice isochronic MLA track (-14 LUFS)
  │   ├── captions_<lang>.{vtt,srt}       # CJK-safe localized sidecar captions
  │   ├── youtube_metadata_<lang>.json    # Translated title, description, chapters & Auto-Dub note
  │   ├── dub_report_<lang>.json          # Per-beat atempo & duration parity telemetry
  │   └── strings_<lang>.json             # Optional --tier B localized WebScene strings
  └── accessibility/
      ├── audio_description_en.m4a        # Gap-aligned Charon/Iapetus AD track (-14 LUFS)
      └── ad_script_en.json               # Timestamped AD cues & gap audit
  ```
