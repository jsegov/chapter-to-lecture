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
| Visual cadence & V5 Cinema Motion (`L12`–`L15`) | V5 mode (`--v5` or any V5 motion field / `scene_engine="web"`): **`L12`** (`ERROR`; legacy V4: `WARNING`) tightens static single-asset freeze to `<= 20.0s` (`< 2` anchors/layers), requires `>= 3` shot types & `>= 2` non-static camera moves on `>= 4`-beat scenes, and requires every `editorial_plate` in `PARALLAX_PUSH`/`RACK_FOCUS_DETAIL`; **`L13`** (`ERROR`) requires `>= 40%` `carry_morph`, `<= 20%` `fade_clear`, `0` consecutive `fade_clear`, and valid `carry_objects[]`; **`L14`** (`ERROR`) caps `SPLIT_STAGE_COMPARE <= 20%`, bans consecutive splits, and caps `<= 2` boxed containers/beat (Act 7 synthesis-grid exception); **`L15`** (`WARNING`, `ERROR` under `--strict`) requires first-seen `eq_id` formulas to use `CONCRETE_TO_SYMBOL_MORPH`/`LIVE_PARAM_EXPLORER` or follow a concrete beat sharing `carry_objects[]` (rewrites & Act 7 recaps exempt) |

**Mandatory Pedagogical Craft Checks (Gate A Qualitative Audit — all 3 required before Stage 3):**
1. **Formula -> Plain-Intuition Double-Read:** **EVERY formula introduced in the lecture is read twice** — first in crisp natural symbols, then immediately translated part-by-part (numerator, denominator, and whole ratio/relationship) into plain everyday intuition so viewers internalize *what it means* without memorizing symbols.
2. **Unhurried Concrete Operational Scale Calibration:** Scoring bands, decision thresholds, and metric cutoffs are walked through deliberately on a visual ruler/gauge tied to concrete real-world engineering decisions (never rattled off in one rushed sentence).
3. **No Unpacked Name-Drops:** Zero throwaway 1-sentence mentions of companies, papers, or real-world case studies — every named example unpacks what they actually built/did and what they discovered (`>= 2–3` concrete sentences showing the mechanism), or omits the name to teach the engineering phenomenon directly.

---

## Gate B.5 — 3-Stage GenMedia Cohesion & OCR Audit (Stage 4, `gemini_qa.py`)

Runs automatically inside `genmedia_assets.py` (via `render_assets.py`) for every `editorial_plate` and `icon_emblem` compiled in `editorial_standard` mode (`AssetAnchorsManifest.cohesion_score`, `gate_b5_metrics`, `fallback_used`), logging exact modality-split `CallTelemetry` (`nb3_thought_tokens`, `decision_qa_calls`, `helium_qa_calls`, `genmedia_actual_usd`):

| Stage | Model / Cost | Pass Condition |
|---|---|---|
| **Stage 1 — Deterministic NumPy Telemetry** *(always on)* | Local (`$0.00`) | Post-bake canonical `_C` / obsidian gamut share **`>= 0.82`** (pre-bake `>= 0.65`), mean luminance **`<= 0.34`** (pre-bake `<= 0.62`), peak luminance **`<= 0.86`**, black-floor median **`<= 0.045`**, RGBA opaque coverage in **`[0.02, 0.92]`** for transparent cutouts, and expected layer count (`1..6`) matched |
| **Stage 2 — Fast Zero-Output Typed Triage** | `gemini-decision-2` (`~$0.0003`/plate, `0` output tokens) | Single `client.decisions.create()` pass over `[contact_sheet, candidate, prompt]` evaluating 7 isolated questions (`has_visible_text`, `bas_obsidian_palette_match`, `bas_accent_restraint`, `bas_no_uncanny_faces`, `dsg_subject_matches_prompt`, `gqm_clean_edges_no_artifacts`, `cohesion_score 1..5`). **Auto-Accept Fast Path:** `has_visible_text <= 0.20` (`conf >= 0.80`), all 5 binary checks `>= 0.75` (`conf >= 0.70`), AND `cohesion_score >= 4.0` -> **PASS immediately (`0` Helium calls!)** |
| **Stage 3 — Escalated Critique & OCR Token Extraction** | `gemini-helium` (`thinking_level="low"`, 95% implicit cache) | Triggered **ONLY** on Stage 2 failure or low confidence (or legacy mock without `.decisions`): runs `run_ocr_hygiene_check()` to extract exact `detected_tokens[]` for `previous_interaction_id` surgical text erase, and/or `run_vlm_cohesion_check()` for concrete retry critique + verified cohesion `>= 4.0 / 5.0` |
| **Retry & Clean Fallback Contract** | Max `2` retries -> `$0` fallback | Up to **2 critique-guided retries** (OCR-erase chains stay Standard Interactions); if still failing (or under `--no-genmedia` / `deterministic_pro`), emits `fallback_used: true` so `load_diorama()` / `load_editorial_frame()` renders a deterministic `GlassCard + SafeIcon` cleanly |

---

## Gate B — Visual, Plane-Aware Geometry, WebScene DOM Gate C & VLM Contact-Sheet Audit (Stage 5)

### Layer 1: Static AST & WebScene Lint Gates (`hooks.json` `PostToolUse`)
- **ManimCE (`scene.py`):** `lint_scene.py` `error_count == 0` across **`CTL001`–`CTL020`** (incl. `CTL017` unboxed diorama/double-bezel/box-header caps, `CTL018` diorama-only micro-drift, `CTL019` HUD-pinned zoom guard, `CTL020` raw ASCII `<=`/`->` guard).
- **`WebScene` (`scene.html` / Tier-A compiled HTML):** `lint_web_scene.py` (auto-delegated by `lint_scene.py --hook` via `uv run --no-project`!) `error_count == 0` across **`WCTL001`–`WCTL008`** (no non-deterministic JS or unseeded `rough.*`, no non-`ctl.local` URLs, no wall-clock timers/CSS animations, required `__ctlSetTime`/`#scene-root`/`tokens.css`, no bright backgrounds/remote fonts, standalone & ASCII hygiene, audio cue parity, no WebGL `alpha:true`/`UnrealBloomPass`).

### Layer 2A: ManimCE Plane-Aware Bounding-Box Gate (`04_scenes/<scene_id>/geometry_report.json`)
Emitted automatically on every `LectureScene` render (`verify_frame` at beat starts, beat ends, and `scene_end`), scoped by **`CTL_PLANES = ("backdrop", "diorama", "scrim", "content", "hud")`**:
- `passed == true` and `error_count == 0`:
  - **`0` `EDGE_OVERFLOW`:** Checked strictly on `plane in ("content", "hud")` inside `SAFE_FRAME` (`x ∈ [-6.60, 6.60]`, `y ∈ [-2.85, 3.55]`); unboxed `ParallaxDiorama` (`"diorama"`), `"scrim"`, and `"backdrop"` are exempt.
  - **`0` `CAPTION_ZONE_INTRUSION`:** Checked strictly on `plane in ("content", "hud")` above `y = -2.90` (`BOTTOM_CAPTION_SAFE`).
  - **`0` `MOBJECT_OVERLAP`:** Checked strictly intra-plane (`content × content` and `hud × hud`; `IoU > 0.08` or `IoMin > 0.15`; anonymous plain `Group` wrappers unwrapped; cross-plane stacking is legal).
  - **`0` `IMAGE_BUDGET_EXCEEDED`:** `<= 5` distinct top-level image assets AND `<= 8` raw `ImageMobject`s in frame (supports 4–6 layer `ParallaxDiorama` + 1 card cleanly).
- Review any `LEGIBILITY_FLOOR_WARNING` (glyph height `< 0.22` Manim units) and split dense layouts across beats.

### Layer 2B: WebScene Runtime DOM Gate C (`04_scenes/<scene_id>/web_gate_c_report.json` + `geometry_report.json`)
Executed by `lint_web_scene.run_dom_gate_c()` inside Playwright across `t = 0.0`, every `cue_s + 0.35`, `0.5 * duration_s`, and `duration_s - 0.1`:
- **`0` `DOM_OVERFLOW`:** `scrollWidth <= clientWidth + 1` and `scrollHeight <= clientHeight + 1`.
- **`0` `CAPTION_ZONE_INTRUSION`:** Visible `[data-no-overlap], [data-hud], [data-callout], h1, h2, .katex-display` satisfy `rect.bottom <= (925 / 1080) * height_px` (**`<= 925px`** at 1080p).
- **`0` `DOM_OVERLAP`:** Visible `[data-no-overlap]` pairs satisfy **`IoU <= 0.02`** and **`IoMin <= 0.05`**.
- **`0` `TYPOGRAPHY_FLOOR`:** Computed `fontSize >= 24px` (scaled) on body text and **`>= 17px`** on monospace (`.xterm`, `code`, `pre`).
- **`0` `SEEK_NONDETERMINISM`:** Two-pass scrub (`0.0 -> 0.9*dur -> 0.5*dur` repeated) satisfies **`p99.9 pixel diff <= 2`** and **`mean diff <= 0.15`**.

### Layer 3: Host Agent VLM Inspection of `qa_contact_sheet.png`
Inspect `04_scenes/<scene_id>/qa_contact_sheet.png` (plus `qa_contact_sheet_2.png` if >9 beats) via `view_file`. Each `1920×1080` sheet renders up to 9 beat-climax tiles (`640×360`) overlaid with a `2.0`-unit coordinate ruler grid, dashed cyan `SAFE_FRAME`, red hatched `CAPTION SAFE` strip, and top status bar.

**Visual Pass Checklist (all 7 must pass per scene):**
1. **Legibility & Hierarchy:** All prose, card text, axis ticks, and formula subscripts cleanly readable (`>= 26pt` Manim / `>= 24px` body & `>= 17px` mono WebScene); `<= 25` display words outside HTML cards; HTML cards `<= 75` rendered words (muted `source_citation` excluded).
2. **Safe-Zone & Caption Hygiene:** Nothing in `content`/`hud` clips cyan `SAFE_FRAME` or dips into the red `CAPTION SAFE` strip (`y < -2.90` Manim / `> 925px` WebScene).
3. **Zero Unintended Overlap:** Arrows, braces, projected 3D pins, rough.js highlights, and formulas never collide with card text or each other.
4. **Palette, Obsidian Surface & Container Discipline:** Clean obsidian mood backdrop (zero YUV purple bloom shift; exact `ctl_tokens.json` hex parity across Manim & WebScene cuts), `<= 4` active semantic hues, unboxed `ParallaxDiorama` for multi-layer plates (zero caged dioramas or double-bezel stingers!), HUD-pinned `HeaderBar` during zooms, zero `Indicate` fill washout (`CTL015`), zero CMU Serif Greek glyphs (`CTL014`), and zero raw ASCII `<=`/`->` leaks (`CTL020`/`WCTL006`).
5. **Anchor, Spotlight, Multi-Layer, Overlay & Orthogonal D2 Route Precision:** Every `anchor_rect`, `spotlight`, `arrow_to`, `route_mobject`, `trace_route`, `ParallaxDiorama.reveal_layer(...)`, and `video_overlays.json` slot aligns flush without clipping or shift. Animated orthogonal D2 routes must use `route, dot, anim = card.trace_route(edge_id, ...)` (`CTL013`).
6. **Pedagogical Clarity & Motion Dynamism:** Each tile visually reinforces the beat's narration with continuous `carry_morph` / parallax motion rather than frozen slides, while keeping `4–6s` calm stillness during math derivations (`CTL018`).
7. **Standalone Visual Hygiene & Spoiler Check:** Zero `"Further Reading"` end cards / book-credit end slates, `"Chapter N"`, `"Figure N-M"`, companion-handout, or unexplained internal trace-ID banners/headers anywhere (`CTL016`/`WCTL006`, incl. final beat); muted corner `.card-citation` (`source_citation`) stays inside `SAFE_FRAME`; zero premature formula spoilers.

### Repair Decision Tree (Max **3 Iterations** Per Scene)
1. **Traceback or `CTL`/`WCTL` error:** Read `docstring_hint` / linter hint + RITL-DOC recipes in [`references/lecture_kit_api.md`](./lecture_kit_api.md) or [`references/web_scene_api.md`](./web_scene_api.md) -> patch `scene.py` / `scene.html` -> re-render draft.
2. **Geometry / DOM Gate C / VLM coordinate bug:** Use contact-sheet ruler grid or `web_gate_c_report.json` offending rects -> adjust zones, padding, or `[data-no-overlap]` bounds -> re-render draft.
3. **Card overflow, missing anchor, or GenMedia fallback:** Tighten text, adjust `width_px`, or refine `editorial_plate` prompt -> re-run `render_assets.py --scenes <scene_id>` -> re-render draft.
4. **Beat timing overrun (`actual_beat_offsets.json` `overrun_s > 0.15s`):** Bind animation `run_time` to `self.timeline.span()` / `remaining_until()` / `wait_until_word()` -> re-render draft.
5. **Still failing after 3 iterations:** Stop looping and present the contact sheet + geometry report to the user at HITL CP-2.

---

## Gate C — Audio QA, Micro-SFX, Stream Parity, Publish Pack & Final Master Audit (Stages 3 & 6)

### Stage 3 Per-Chunk 5-Point Audio QA & Internal Split Quietness (`03_audio/<scene_id>/<short_hash>.qa.json`)
Automatic in `tts_align.py` (retries bad takes up to 3× — escalating sluggish Attempt 1 takes with a brisk cadence hint and midpoint-splitting trailing repeats — before flagging):
1. **Acoustics & Clipping:** Speech RMS `>= -45.0 dBFS`, no severe digital clipping, clean silence trim *(auto-generated `voices.create()` / `voices.get()` preview clips are exempt from synthesis clipping QA)*.
2. **WPM Anomaly Bound:** `chunk_wpm` within **`[135, 225]`** (`[125, 225]` in `dense_math_mode`) and `active_wpm` within **`[150, 255]`** (`[140, 255]` in `dense_math_mode`).
3. **Transcript Fidelity:** Normalized Levenshtein WER `<= 8.0%` via `gemini-transcribe-1`.
4. **Hallucination / Trailing Repeat + Check #4b Acoustic Boundary Speech Guard:** Zero looped trailing phrases or hallucinated suffixes, plus **Check #4b**: `tail_active_speech_s <= 0.60s` and `head_active_speech_s <= 0.60s` (20ms active frames `> -40 dBFS` outside ASR span `±0.35s`; logs `"trailing_repeat"` + `"untranscribed_tail"` / `"untranscribed_head"`).
5. **Spoken-Tag Leak Guard:** Zero vocal/anchor tags read aloud (`"short pause"`, `"anchor id"`).
6. **Internal Multi-Beat Split Quietness (`<= -36 dBFS`):** Adaptive RMS silence-valley search (`find_rms_valley_s`) snaps multi-beat cuts into genuine inter-sentence silence valleys (`measure_split_rms_dbfs <= -36.0 dBFS`, targeting `<= -42 dBFS`).

> **Dual `active_wpm` Metric Note:** Do not conflate Stage 3 `QaReport.active_wpm` (`[150, 255]` / `[140, 255]` dense math, excluding `>160ms` internal pauses) with `SceneAudioManifest.pacing_summary.active_wpm` / Gate A `L02` planned `active_wpm` (`[175, 205]` / `[160, 200]` dense math, full speech span excluding inter-beat `visual_hold_s`).

### Stage 6 Master Verification (`05_output/assembly_report.json`, `youtube_publish_pack.md` & `ffprobe`)
Audit every field of `05_output/assembly_report.json` after `assemble.py --workspace "<CHAPTER_DIR>" --quality final`:

| Metric | Pass Threshold |
|---|---|
| Lossless concat (`used_stream_copy`) | `true` (`fallback_reasons == []`; ALL ManimCE AND `WebScene` `final_1080p30.mp4` clips match `h264 High@4.1`, `1920×1080`, `30.000 fps` CFR, `yuv420p`, `bt709`, `timescale 30000`, `has_audio: false`) |
| Loudness (`loudness`) | Integrated `-14.0 ± 1.0 LUFS` (`±0.5` target), True Peak `<= -1.0 dBTP` (`<= -0.9` tolerance), two-pass linear `loudnorm` |
| Audio format (`probe`) | `48 kHz` stereo AAC (`192k` final), sample-exact `adelay=<start_frame * 1600>S:all=1` |
| Micro-SFX Bus (`sfx_events.json`) | D-minor tonal match with `lyria-4` (+ D5+A5 Pause & Ponder chime deduped within `1.0s`), `<= 12 cues/min` non-ponder density cap, `>= 450 ms` refractory spacing, pre-mixed in NumPy before mastering with `0.000 ms` A/V drift (`--no-sfx` override supported) |
| A/V Sync & Overruns (`probe`, `overrun_audit`) | `|video_dur - audio_dur| <= 0.10 s`; zero severe unresolved overruns (`> 1.5s/beat` or `> 2.0s` total) |
| Chapters, Publish Pack & Captions | `chapters_count == len(scenes)`, embedded `FFMETADATA1` chapters (`-map_chapters 2`), `-movflags +faststart`; **`05_output/youtube_publish_pack.md`** emitted & recorded (`assembly_report.json.youtube_publish_pack`) with `00:00` first chapter, `>= 10s` chapter validation, source attribution, and pinned Pause-&-Ponder draft; `.srt` & `.vtt` clean (`<= 42` chars/line, `<= 2` lines, zero scene-cut straddling, zero raw tags) |
| Cost & Repo Hygiene | Real modality-split API spend logged in `project.json` (`nb3_thought_tokens`, `decision_qa_calls`, `helium_qa_calls`, `genmedia_actual_usd`); `git status` clean with zero private scans, `lectures/`, `web_gate_c_report.json`, or `youtube_publish_pack.md` tracked |
