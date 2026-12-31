# Multi-Gate Quality Assurance Rubric & Repair Decision Tree

Load this reference during **Stage 4 (Gate B.5 GenMedia QA)**, **Stage 5 (Draft Visual QA)**, and **Stage 6 (Final Master Audit)**. A lecture ships only when **Gate A**, **Gate B.5** (when `editorial_standard` plates are used), **Gate B**, and **Gate C** all pass.

---

## Gate A — Pedagogy, Pacing & Schema Audit (Stage 2)

**Command:**
```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/lint_storyboard.py" \
    --workspace "<CHAPTER_DIR>" --strict --json
```
**Report:** `02_pedagogy/storyboard_lint_report.json`

| Criterion | Pass Condition |
|---|---|
| Schema & provenance (`L01`) | `DirectorStoryboard` valid (`extra="forbid"`), 100% `source_grounding` & silent internal `omitted_topics[]` block/page IDs valid against `chapter_knowledge.json` (zero forced deferral penalty; `block_coverage_ratio` & `omitted_topic_count` logged as informational telemetry) |
| Empirical pacing (`L02`) | Overall WPM `165–185` warn / `150–200` error (`150–180` / `135–200` dense math); planned speech-span active WPM `175–205` warn / `160–225` error (`160–200` / `145–225` dense math); per-beat `estimated_speech_sec` WPM `[130, 210]` warn / `[110, 240]` error (`>= 15w` beats); silence ratio `8–14%` (`8–16%` dense math) warn / `6–20%` error; `pause_and_ponder=true` requires `visual_hold_s >= 3.0` (`ERROR`); non-ponder `visual_hold_s <= 2.0s` warn / `> 3.0s` error; full-lecture pause-tier variety `>= 50%` beats `<= 1.2s` warn |
| Spoken craft & hygiene (`L03`, `L04`) | `0` raw LaTeX/Unicode math/SSML/`<long pause>`/`[brackets]`/literal syntax prose in `spoken_text`; `0` leaked tags in `caption_text`; `0` condescending phrases (`ERROR`); full lectures (`>= 1,000w`): contractions `>= 0.5/100w` (possessives excluded), `>= 1` allowlisted vocal tag (`<short pause>`/`<breath>`/`<chuckle>`, warn `> 6.0/100w`), avg sentence `<= 19.0w`, direct `?` cadence `>= 1.0` per 4 min |
| Cognitive load & acts (`L05`, `L06`) | `>= 150` spoken words/new term (`>= 130` error); opening acts (`act0_stage_setting`, `act1_hook`) allow `<= 2` plain-English framing terms in first `150w` (`> 2` error) and enforce `introduces_formalism=false` + `0` equations; formalism arrival `>= 30%` (slice: `>= scene_index 2`); monotonic `ACT_ORDER` (`act0_stage_setting` optional; full lecture requires `act0|act1` + `act2`, `act3`, `act4`, `act7`) |
| Goldilocks chunks (`L07`) | Every `tts_chunk_id` contiguous, uniform `style_cue`, `75–150` words (`[45, 175]` error), warn on monolithic single-beat chunks `> 95w` (encourage 2–4 snappy beats/chunk), total chunks `<= 90` (`<= 65` warn), trailing `?` hold `>= 1.5s` warn |
| Parity, anti-slide-deck & math (`L08`–`L10`) | 100% `<anchor/>` <-> `anchor:` parity, valid `asset_refs`/`target_anchor`, `<= 4` colors, `RESERVED_EMPTY` caption zone, `redraw_first`, HTML card rendered words `<= 75w` warn / `> 100w` error (muted `spec.source_citation` excluded), **two-tier speech-vs-card content overlap warn (`<= 45%` dense `> 65w` / `<= 65%` slim `<= 65w`, `>= 12` content tokens; `source_citation` excluded)**, `manim_card` runtime share `<= 40%` warn / `> 55%` error, consecutive `manim_card` scenes `<= 2` error, 100% `tex2typst` + `typst.compile()` dry-run pass |
| Standalone self-containment (`L11`) | `0` `L11a`–`L11e` errors across **ALL beats including the final beat of the final scene** (including `html_motion` titles/diff text & `editorial_plate`/`icon_emblem` `fallback_card` text): bans companion handouts/cheat-sheets everywhere (including `source_citation`), bans page-number homework outside muted HTML `spec.source_citation`, bans **ALL** spoken book/author shoutouts/plugs and `"Further Reading"` callouts (`L11b`), bans chapter-index framing everywhere (`L11c`), bans book-internal figure/table/section numbering (`L11d`), and bans book-pointer/page/chapter and `"Further Reading"` visual banners/end cards (`L11e`); credit books/authors in the YouTube description & muted HTML `.card-citation` footers ONLY, ending cleanly on subject-mastery synthesis; `0` `L11f` unexplained internal trace/exercise ID warnings outside `source_citation`; `0` `L11g` unclosed sibling crowding warnings (`>= 100w` & `>= 40s` per term when a scene introduces `>= 3` new technical terms) |
| Visual cadence & anti-box-spam (`L12`) | `WARNING`-only cadence rubric: **`L12a`** warns on consecutive multi-box/multi-column slide layouts (`> 1` consecutive beat) or repeated box-grid beats in one scene; **`L12b`** warns on static single-asset freezes (`>= 3` consecutive beats, `> 45s`, `< 2` distinct target anchors); **`L12c`** warns on monotone text-wall runs (`>= 4` consecutive text-heavy non-dynamic beats) |

**Mandatory Pedagogical Craft Checks (Gate A Qualitative Audit — all 3 required before Stage 3):**
1. **Formula -> Plain-Intuition Double-Read:** **EVERY formula introduced in the lecture is read twice** — first in crisp natural symbols, then immediately translated part-by-part (numerator, denominator, and whole ratio/relationship) into plain everyday intuition so viewers internalize *what it means* without memorizing symbols.
2. **Unhurried Concrete Operational Scale Calibration:** Scoring bands, decision thresholds, and metric cutoffs are walked through deliberately on a visual ruler/gauge tied to concrete real-world engineering decisions (never rattled off in one rushed sentence).
3. **No Unpacked Name-Drops:** Zero throwaway 1-sentence mentions of companies, papers, or real-world case studies — every named example unpacks what they actually built/did and what they discovered (`>= 2–3` concrete sentences showing the mechanism), or omits the name to teach the engineering phenomenon directly.

---

## Gate B.5 — GenMedia Editorial Plate Cohesion Audit (Stage 4)

Runs automatically inside `genmedia_assets.py` (via `render_assets.py`) for every `editorial_plate` and `icon_emblem` compiled in `editorial_standard` mode (`AssetAnchorsManifest.cohesion_score`, `gate_b5_metrics`, `fallback_used`):

| Check | Pass Condition |
|---|---|
| **1. Zero-Baked-Text OCR Audit** | **`0` readable words or numbers** baked inside generated pixels (hard fail on any AI typography; all labels must be rendered deterministically in Manim or HTML) |
| **2. Deterministic NumPy Telemetry** | Post-bake canonical `_C` / obsidian gamut share **`>= 0.82`** (pre-bake `>= 0.65`), mean luminance **`<= 0.34`** (pre-bake `<= 0.62`), peak luminance **`<= 0.86`**, black-floor median **`<= 0.045`**, and RGBA opaque coverage in **`[0.02, 0.92]`** for transparent cutouts (runs even under `--skip-vlm-qa`) |
| **3. Side-by-Side VLM Style Cohesion (`gemini-3.8-flash`)** | Candidate inspected side-by-side against `<BOOK_DIR>/visual_bible/style_contact_sheet.png` across 5 binary rubric flags (`bas_obsidian_palette_match`, `bas_accent_restraint`, `bas_no_uncanny_faces`, `dsg_subject_matches_prompt`, `gqm_clean_edges_no_artifacts`) with overall cohesion score **`>= 4.0 / 5.0`** |
| **Retry & Clean Fallback Contract** | Up to **2 critique-guided retries** appending failure feedback to the NB3 prompt; if still failing (or under `--no-genmedia` / `deterministic_pro`), emits `fallback_used: true` so `LectureScene.load_editorial_frame()` renders a deterministic `GlassCard + SafeIcon` cleanly |

---

## Gate B — Visual, Geometry & VLM Contact-Sheet Audit (Stage 5)

### Layer 1: Static AST Gate (`lint_scene.py`)
- `error_count == 0` across `CTL001`–`CTL016` (enforced automatically by `hooks.json` `PostToolUse` hook and again as pre-flight inside `render_scene.py`).

### Layer 2: Programmatic Bounding-Box Gate (`04_scenes/<scene_id>/geometry_report.json`)
Emitted automatically on every `LectureScene` render (`verify_frame` at beat starts, beat ends, and `scene_end`):
- `passed == true` and `error_count == 0`:
  - **`0` `EDGE_OVERFLOW`:** All visible mobjects inside `SAFE_FRAME` (`x ∈ [-6.60, 6.60]`, `y ∈ [-2.85, 3.55]`).
  - **`0` `CAPTION_ZONE_INTRUSION`:** Zero mobjects with bottom `y < -2.90` (`BOTTOM_CAPTION_SAFE`).
  - **`0` `MOBJECT_OVERLAP`:** Zero unintended pairwise collisions (`IoU > 0.08` or `IoMin > 0.15`; dim masks, spotlights, `StageGlow`, `_ctl_is_backdrop`, `EditorialFrame.overlay_layer(...)`, and parent-card callouts auto-excluded).
  - **`0` `IMAGE_BUDGET_EXCEEDED`:** `<= 5` simultaneous `ImageMobject`s in frame (excluding `_ctl_is_backdrop`).
- Review any `LEGIBILITY_FLOOR_WARNING` (glyph height `< 0.22` Manim units) and split dense layouts across beats.

### Layer 3: Host Agent VLM Inspection of `qa_contact_sheet.png`
Inspect `04_scenes/<scene_id>/qa_contact_sheet.png` (plus `qa_contact_sheet_2.png` if >9 beats) via `view_file`. Each `1920×1080` sheet renders up to 9 beat-climax tiles (`640×360`) overlaid with:
- A subtle `2.0`-unit **Code2Video coordinate ruler grid** (`x = -6..+6`, `y = -2..+2`) for exact coordinate fixes.
- A dashed cyan **`SAFE_FRAME`** box and a red hatched **`CAPTION SAFE`** bottom strip.
- A top tile status bar: `[#k] <beat_id> | t=<sec> | GEO: OK` (or red error count).

**Visual Pass Checklist (all 7 must pass per scene):**
1. **Legibility & Hierarchy:** All prose, card text, axis ticks, and formula subscripts cleanly readable (`>= 26pt` equivalent at 1080p); `<= 25` display words outside HTML cards; HTML cards `<= 75` rendered words of scannable visual shorthand (never dense slide paragraphs; muted `source_citation` excluded).
2. **Safe-Zone & Caption Hygiene:** Nothing clips cyan `SAFE_FRAME` or dips into the red `CAPTION SAFE` strip.
3. **Zero Unintended Overlap:** Arrows, braces, labels, and formulas never collide with card text or each other.
4. **Palette, Obsidian Surface & Container Discipline:** Clean obsidian mood backdrop (or `#000000`; zero YUV purple bloom shift — opt-in bloom must be planar-RGB `gbrp` only!), `<= 4` active semantic `_C` hues consistent with `symbol_palette`, crisp dark-glass `GlassCard`/`EditorialFrame` borders, crisp `SafeIcon` Lucide strokes, `ctl_dark_viridis` + hatched masked cells on heatmaps, zero pure-black invisible text on dark cards or flipped white text on bright pills, zero `Indicate` fill washout on dark-glass containers (`CTL015`), and zero malformed CMU Serif Greek glyphs (`CTL014`).
5. **Anchor, Spotlight, Multi-Layer, Overlay & Orthogonal D2 Route Precision:** Every `anchor_rect`, `spotlight`, `arrow_to`, `route_mobject`, `trace_route`, `EditorialFrame.overlay_layer(...)`, and `video_overlays.json` motion slot aligns flush with its target box/path without clipping or color shift. For animated orthogonal D2 routes, verify the glowing trace hugs every 90° corner pixel-for-pixel with the leading dot locked to the tip (must use `route, dot, anim = card.trace_route(edge_id, ...)` — **NEVER `TracedPath(dot.get_center)`** [`CTL013`, chamfers 90° corners] **or naive `Create(route)` + `MoveAlongPath(dot, route)`** [desyncs the dot across unequal L-segments in ManimCE `v0.22.1`]!).
6. **Pedagogical Clarity:** Each tile visually reinforces the beat's narration (no blank/stale frames lingering past their cue).
7. **Standalone Visual Hygiene & Spoiler Check:** Zero `"Further Reading"` end cards / book-credit end slates, `"Book Signpost"`, `"Chapter N"`, `"Figure N-M"`, companion-handout, or unexplained internal trace-ID banners/headers/badges anywhere (`CTL016`, including the final beat — end cleanly on crisp subject-mastery synthesis/takeaway); muted corner `.card-citation` (`source_citation`) on source-grounded HTML cards stays cleanly inside `SAFE_FRAME` above `BOTTOM_CAPTION_SAFE`; zero premature formula/symbol spoilers in early diagrams before formalism arrives.

### Repair Decision Tree (Max **3 Iterations** Per Scene)
1. **Traceback (`AttributeError` / `TypeError` / `NameError`):** Read `docstring_hint` from `render_scene.py --json` + RITL-DOC recipes in `references/lecture_kit_api.md` -> patch `scene.py` -> re-render draft.
2. **Geometry / VLM coordinate bug:** Use the `2.0`-unit contact-sheet ruler grid to compute exact `.shift()` / zone move / `stage.clear_except()` -> patch `scene.py` -> re-render draft.
3. **Card text overflow, missing anchor, or GenMedia fallback (`CardOverflowError` / `MissingAnchorError` / Gate B.5):** Tighten text, adjust `width_px`, or refine `editorial_plate` prompt in `director_storyboard.json` `assets[]` -> re-run `render_assets.py --scenes <scene_id>` -> re-render draft.
4. **Beat timing overrun (`actual_beat_offsets.json` `overrun_s > 0.15s`):** Bind animation `run_time` to `self.timeline.span()` / `self.timeline.remaining_until()` -> re-render draft.
5. **Still failing after 3 iterations:** Stop looping and present the contact sheet + `geometry_report.json` to the user at HITL CP-2 for simplification guidance.

---

## Gate C — Audio QA, Micro-SFX, Stream Parity & Final Master Audit (Stages 3 & 6)

### Stage 3 Per-Chunk 5-Point Audio QA & Internal Split Quietness (`03_audio/<scene_id>/<short_hash>.qa.json`)
Automatic in `tts_align.py` (retries bad takes up to 3× — escalating sluggish Attempt 1 takes with a brisk cadence hint and midpoint-splitting trailing repeats — before flagging):
1. **Acoustics & Clipping:** Speech RMS `>= -45.0 dBFS`, no severe digital clipping, clean silence trim *(auto-generated `voices.create()` / `voices.get()` preview clips are exempt from synthesis clipping QA)*.
2. **WPM Anomaly Bound:** `chunk_wpm` within **`[135, 225]`** (`[125, 225]` in `dense_math_mode`) and `active_wpm` within **`[150, 255]`** (`[140, 255]` in `dense_math_mode`).
3. **Transcript Fidelity:** Normalized Levenshtein WER `<= 8.0%` via `gemini-transcribe-1`.
4. **Hallucination / Trailing Repeat + Check #4b Acoustic Boundary Speech Guard:** Zero looped trailing phrases or hallucinated suffixes, plus **Check #4b**: `tail_active_speech_s <= 0.60s` and `head_active_speech_s <= 0.60s` (20ms active frames `> -40 dBFS` outside ASR span `±0.35s`; logs `"trailing_repeat"` + `"untranscribed_tail"` / `"untranscribed_head"`) to catch ASR-missed trailing repeats.
5. **Spoken-Tag Leak Guard:** Zero vocal/anchor tags read aloud (`"short pause"`, `"anchor id"`).
6. **Internal Multi-Beat Split Quietness (`<= -36 dBFS`):** When slicing a multi-beat Goldilocks chunk at internal beat boundaries, adaptive RMS silence-valley search (`find_rms_valley_s`) snaps each cut into a genuine inter-sentence silence valley (`measure_split_rms_dbfs <= -36.0 dBFS`, targeting `<= -42 dBFS`) so zero consonant/word attack bleed crosses consecutive beats (any split `> -36.0 dBFS` logs a warning for inspection).

> **Dual `active_wpm` Metric Note:** Do not conflate Stage 3 `QaReport.active_wpm` with storyboard/manifest `active_wpm`:
> - **`QaReport.active_wpm`** (Gate C Check #2, `[150, 255]` / `[140, 255]` dense math) excludes internal `>160ms` inter-word pauses inside a WAV (e.g., a brisk ~`184` chunk WPM `Whiteboard Peer Educator` clip measures ~`215–225` QA `active_wpm`).
> - **`SceneAudioManifest.pacing_summary.active_wpm` & `lint_storyboard.py` planned `active_wpm`** (Gate A `L02`, `[175, 205]` / `[160, 200]` dense math) divide spoken words by full speech span `speech_end_s - speech_start_s` (excluding inter-beat `visual_hold_s`, e.g., ~`184` WPM).

### Stage 6 Master Verification (`05_output/assembly_report.json` & `ffprobe`)
Audit every field of `05_output/assembly_report.json` after `assemble.py --workspace "<CHAPTER_DIR>" --quality final`:

| Metric | Pass Threshold |
|---|---|
| Lossless concat (`used_stream_copy`) | `true` (`fallback_reasons == []`; all scene `final_1080p30.mp4` clips match `h264 High@4.1`, `1920×1080`, `30.000 fps` CFR, `yuv420p`, `bt709`, `timescale 30000`, `has_audio: false` — preserved even with Step 4 bloom, `video_overlays.json`, and `#030509` edge dip fades) |
| Loudness (`loudness`) | Integrated `-14.0 ± 1.0 LUFS` (`±0.5` target), True Peak `<= -1.0 dBTP` (`<= -0.9` tolerance), two-pass linear `loudnorm` |
| Audio format (`probe`) | `48 kHz` stereo AAC (`192k` final), sample-exact `adelay=<start_frame * 1600>S:all=1` |
| Micro-SFX Bus (`sfx_events.json`) | D-minor tonal match with `lyria-4` (+ D5+A5 Pause & Ponder chime deduped within `1.0s`), `<= 12 cues/min` non-ponder density cap, `>= 450 ms` refractory spacing, pre-mixed in NumPy before mastering with `0.000 ms` A/V drift (`--no-sfx` override supported) |
| A/V Sync & Overruns (`probe`, `overrun_audit`) | `|video_dur - audio_dur| <= 0.10 s`; zero severe unresolved overruns (`> 1.5s/beat` or `> 2.0s` total) |
| Chapters & Captions | `chapters_count == len(scenes)`, embedded `FFMETADATA1` chapters (`-map_chapters 2`), `-movflags +faststart`; `.srt` & `.vtt` clean (`<= 42` chars/line, `<= 2` lines, zero scene-cut straddling, zero raw tags) |
| Cost & Repo Hygiene | Total API spend logged in `project.json` (`< $1.00` `deterministic_pro` / `~$1.10–$1.50` `editorial_standard` full chapter; `$0.00` music after first cached generation; `$0.20` one-time Book Visual Bible); `git status` clean with zero private scans or `lectures/` tracked |
