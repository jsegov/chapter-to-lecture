# Multi-Gate Quality Assurance Rubric & Repair Decision Tree

Load this reference during **Stage 3.5 (Ear Check)**, **Stage 4 (Gate B.5 GenMedia & Omni QA)**, **Stage 4.5 (Multimodal Draft Screening)**, **Stage 5 (Draft Visual QA)**, and **Stage 6 (Final Master Audit)**. A lecture ships only when **Gate A**, **Gate B.5** (when `editorial_standard` plates or `omni_video` clips are used), **Gate B** (incl. Stage 4.5 critic loop), and **Gate C** (incl. Stage 3.5 Ear Check & Stage 6 final sanity) all pass.

---

## Gate A — Pedagogy, Pacing & Schema Audit (Stage 2)

**Command:**
```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/lint_storyboard.py" \
    --workspace "<CHAPTER_DIR>" --v5 --strict --json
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
| Standalone self-containment (`L11`) | `0` `L11a`–`L11e` errors across **ALL beats including the final beat of the final scene** (including `html_motion` titles/diff text & `editorial_plate`/`icon_emblem` `fallback_card` text): bans companion handouts/cheat-sheets everywhere (including `source_citation`), bans page-number homework outside muted HTML `spec.source_citation`, bans **ALL** spoken book/author shoutouts/plugs and `"Further Reading"` callouts (`L11b`), bans chapter-index & sequel-video framing everywhere (`L11c`: `"Chapter N"`, `"next video"`, `"click here"`), bans book-internal figure/table/section numbering (`L11d`), and bans book-pointer/page/chapter and `"Further Reading"` visual banners/end cards (`L11e`). Explicitly permits timeless domain-level 4K world-map framing and a closing domain-level curiosity skyway tease over `world_map_flyin.html` with zero chapter/sequel plugs; credit books/authors in `youtube_publish_pack.md` & muted HTML `.card-citation` footers ONLY. `0` `L11f` unexplained internal trace/exercise ID warnings; `0` `L11g` unclosed sibling crowding warnings (`>= 100w` & `>= 40s` per term when `>= 3` terms/scene) |
| Visual cadence & V5 Cinema Motion (`L12`–`L15`) | V5 mode (`--v5` or any V5 motion field / `scene_engine="web"`): **`L12`** (`ERROR`; legacy V4: `WARNING`) tightens static single-asset freeze to `<= 20.0s` (`< 2` anchors/layers), requires `>= 3` shot types & `>= 2` non-static camera moves on `>= 4`-beat scenes, and requires every `editorial_plate` in `PARALLAX_PUSH`/`RACK_FOCUS_DETAIL`; **`L13`** (`ERROR`) requires `>= 40%` `carry_morph`, `<= 20%` `fade_clear`, `0` consecutive `fade_clear`, and valid `carry_objects[]`; **`L14`** (`ERROR`) caps `SPLIT_STAGE_COMPARE <= 20%`, bans consecutive splits, and caps `<= 2` boxed containers/beat (Act 7 synthesis-grid exception); **`L15`** (`WARNING`, `ERROR` under `--strict`) requires first-seen `eq_id` formulas to use `CONCRETE_TO_SYMBOL_MORPH`/`LIVE_PARAM_EXPLORER` or follow a concrete beat sharing `carry_objects[]` (rewrites & Act 7 recaps exempt) |
| Computed-Truth & Omni audio hygiene (`L16`) | **`L16a`** (`ERROR`): every `experiment_ref` / `data_ref` resolves to a valid frozen `ExperimentArtifact` with verified `artifact_sha256` and 100% passing `sanity_assertions`, AND any `llm_simulated_raters` / `epistemic_disclosure_required` experiment has transparent simulated-model disclosure in spoken narration with zero deceptive human-annotator claims; **`L16b`** (`WARNING`, `ERROR` under `--strict`): Computed-Truth demo beats `<= 35.0%` of total lecture runtime (target **`20–30%`**); **`L16c`** (`ERROR`): zero orphaned `scene.experiment_ref` declarations; **`L16d`** (`ERROR`, plus runtime guard in `mount_video_slot()`/`assemble.py`): any `omni_video` asset with `strip_audio: false` has **`0.0s` spoken-narration overlap** (silent cold-open/stinger pocket only) |

**Mandatory Pedagogical Craft Checks (Gate A Qualitative Audit — all 3 required before Stage 3):**
1. **Formula -> Plain-Intuition Double-Read:** **EVERY formula introduced in the lecture is read twice** — first in crisp natural symbols, then immediately translated part-by-part (numerator, denominator, and whole ratio/relationship) into plain everyday intuition so viewers internalize *what it means* without memorizing symbols.
2. **Unhurried Concrete Operational Scale Calibration:** Scoring bands, decision thresholds, and metric cutoffs are walked through deliberately on a visual ruler/gauge tied to concrete real-world engineering decisions (never rattled off in one rushed sentence).
3. **No Unpacked Name-Drops:** Zero throwaway 1-sentence mentions of companies, papers, or real-world case studies — every named example unpacks what they actually built/did and what they discovered (`>= 2–3` concrete sentences showing the mechanism), or omits the name to teach the engineering phenomenon directly.

---

## Gate B.5 — 3-Stage Dual-Polarity GenMedia, Story World & Omni Video Audit (Stage 4, `gemini_qa.py`)

Runs automatically inside `genmedia_assets.py` (via `render_assets.py` and `visual_bible.py`) for every `editorial_plate`, `icon_emblem`, Story World Kit plate, and `omni_video` clip in `editorial_standard` mode (`AssetAnchorsManifest.cohesion_score`, `gate_b5_metrics`, `fallback_used`), logging exact modality-split `CallTelemetry` (`nb3_thought_tokens`, `decision_qa_calls`, `helium_qa_calls`, `genmedia_actual_usd`):

| Stage | Model / Cost | Pass Condition |
|---|---|---|
| **Stage 1 — Dual-Polarity Deterministic NumPy Telemetry** *(always on)* | Local (`$0.00`) | Post-bake active-theme gamut share **`>= 0.82`** (pre-bake `>= 0.65`), RGBA opaque coverage in **`[0.02, 0.92]`** (`[0.02, 0.70]` for sliced `768×768` cast poses), expected layer count (`1..6`) matched, and `abs(depth_parallax_px) <= 6`. **Polarity bounds:** `dark_matte` (`warm_chalkboard`) enforces post mean luma `[0.08, 0.45]`, peak `<= 0.90`, gamma-encoded Rec.709 `black_floor_p05_bounds` in `[0.05, 0.18]`; `light_paper` (`engineering_vellum` / `editorial_broadsheet`) enforces white-point paper shoulder (`luma > 0.92 & chroma < 0.08 -> 1.0`), post mean luma `[0.62, 0.96]`, peak `<= 0.99`, `ink_floor_p05_min >= 0.04`, and `0.00` `multiply` seam delta. |
| **Stage 2 — Fast Zero-Output Typed Triage (Gate 1 H6 Calibrated)** | `gemini-decision-2` (`~$0.0003`/plate, `0` output tokens) | Single `client.decisions.create()` pass over `[contact_sheet, candidate, prompt]` evaluating 7 isolated questions (`has_visible_text`, **`bas_theme_palette_match`**, `bas_accent_restraint`, `bas_no_uncanny_faces`, `dsg_subject_matches_prompt`, `gqm_clean_edges_no_artifacts`, `cohesion_score 1..5`). **Auto-Accept Fast Path:** `has_visible_text <= 0.20` (`conf >= 0.80`), **`dsg_subject_matches_prompt >= 0.65`** (`DECISION_DSG_NOUL_MIN = 0.65`, Gate 1 H6 calibrated), remaining 4 binary checks `>= 0.75` (`conf >= 0.70`), AND `cohesion_score >= 4.0` -> **PASS immediately (`0` Helium calls!)** |
| **Stage 3 — Escalated Critique & OCR Token Extraction (Gate 1 H6 Calibrated)** | `gemini-helium` (`thinking_level="low"`, 95% implicit cache) | Triggered **ONLY** on Stage 2 failure or low confidence (or legacy mock without `.decisions`): runs `run_ocr_hygiene_check()` to extract exact `detected_tokens[]` for `previous_interaction_id` surgical text erase, and/or `run_vlm_cohesion_check()` for concrete retry critique. **Gate 1 H6 Pass Floor:** accepts **`cohesion_score >= 3.4 / 5.0`** (`GATE_B5_COHESION_ALL_FLAGS_MIN = 3.4`) whenever **all 5/5 binary BAS/DSG/GQM flags are `True`** (otherwise requires `>= 4.0`). Dense 4K Campus Maps (`--init-world`) scoring `[3.5, 4.0)` with 5/5 binary flags are marked `cp1_review_ready` for CP-1 human sign-off. |
| **Omni Video Gate B.5 (`producer: "omni_video"`)** | NumPy + `gemini-decision-2` (`~$0.0003`) | Endpoint fidelity `frame0_mae <= 0.05` (plus `lastframe_mae <= 0.05` on `first_last_interp`/`ambient_loop`) + 5-check `run_decision_triage()` (`single_continuous_shot_no_cuts`, `zero_hallucinated_text`, `architectural_continuity`, `theme_palette_cohesion`, `smooth_artifact_free_motion`, `>= 0.75`). Max `1` retry -> **`$0` theme-native fallback MP4 (`chalk_sweep` / `ink_wipe` / `paper_dissolve`)** (`fallback_used: true`). |
| **Retry & Clean Fallback Contract** | Max `2` plate retries (`1` Omni retry) -> `$0` fallback | Up to **2 critique-guided plate retries** (OCR-erase & `stateful_chain` edits stay Standard Interactions); if still failing (or under `--no-genmedia` / `deterministic_pro`), emits `fallback_used: true` so `load_diorama()` / `load_editorial_frame()` renders a deterministic `GlassCard + SafeIcon` cleanly |

---

## Gate B — Visual, Plane-Aware Geometry, WebScene DOM Gate C, Contact Sheet & Stage 4.5 Critic Audit (Stages 4.5 & 5)

### Layer 1: Static AST & WebScene Lint Gates (`hooks.json` `PostToolUse`)
- **ManimCE (`scene.py`):** `lint_scene.py` `error_count == 0` across **`CTL001`–`CTL022`** (incl. `CTL017` unboxed diorama/double-bezel/box-header caps, `CTL018` diorama-only micro-drift, `CTL019` HUD-pinned zoom guard, `CTL020` raw ASCII `<=`/`->` guard, **`CTL021` read-only `load_experiment()` determinism & `<= ±6px` depth guard**, and **`CTL022` V6 theme polarity & legacy-void excision guard**).
- **`WebScene` (`scene.html` / Tier-A compiled HTML):** `lint_web_scene.py` (auto-delegated by `lint_scene.py --hook` via `uv run --no-project`!) `error_count == 0` across **polarity-aware `WCTL001`–`WCTL008`** (no non-deterministic JS or unseeded `rough.*`, no non-`ctl.local` URLs, no wall-clock timers/CSS animations, required `__ctlSetTime`/`#scene-root`/`tokens.css` & zero legacy dark-void hexes, polarity-aware background/contrast & remote font guard permitting `dark_inset` `.code-frame`/`#xterm-container`, standalone & ASCII hygiene, audio cue parity, no WebGL `alpha:true`/`UnrealBloomPass`).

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
Inspect `04_scenes/<scene_id>/qa_contact_sheet.png` (plus `qa_contact_sheet_2.png` if >9 beats) via `view_file`. Each `1920×1080` sheet renders up to 9 beat-climax tiles (`640×360`) overlaid with a luma-adaptive `2.0`-unit coordinate ruler grid, dashed `SAFE_FRAME`, red hatched `CAPTION SAFE` strip, and top status bar.

**Visual Pass Checklist (all 7 must pass per scene):**
1. **Legibility & Hierarchy:** All prose, card text, axis ticks, and formula subscripts cleanly readable (`>= 26pt` Manim / `>= 24px` body & `>= 17px` mono WebScene); `<= 25` display words outside HTML cards; HTML cards `<= 75` rendered words (muted `source_citation` excluded).
2. **Safe-Zone & Caption Hygiene:** Nothing in `content`/`hud` clips `SAFE_FRAME` or dips into the red `CAPTION SAFE` strip (`y < -2.90` Manim / `> 925px` WebScene).
3. **Zero Unintended Overlap:** Arrows, braces, projected 3D pins, rough.js highlights, and formulas never collide with card text or each other.
4. **Active-Theme WCAG/APCA Cohesion, Zero-Seam Blending & Container Discipline:** Active V6 theme backdrop (`warm_chalkboard` `#19231F` matte slate, `engineering_vellum` `#F3EFE6` 5mm grid, or `editorial_broadsheet` `#F6F3EC` cotton; **Bloom OFF**; exact theme token parity across Manim & WebScene cuts; `0.00`-seam `multiply` / `chalk_key` plate edges), `<= 4` active semantic hues, unboxed `ParallaxDiorama` for multi-layer plates (zero caged dioramas or double-bezel stingers!), HUD-pinned `HeaderBar` during zooms, zero `Indicate` fill washout (`CTL015`), zero CMU Serif Greek glyphs (`CTL014`), and zero raw ASCII `<=`/`->` leaks (`CTL020`/`WCTL006`).
5. **Anchor, Spotlight, Multi-Layer, Overlay & Orthogonal D2 Route Precision:** Every `anchor_rect`, `spotlight`, `arrow_to`, `route_mobject`, `trace_route`, `ParallaxDiorama.reveal_layer(...)`, and `video_overlays.json` slot aligns flush without clipping or shift. Animated orthogonal D2 routes must use `route, dot, anim = card.trace_route(edge_id, ...)` (`CTL013`).
6. **Pedagogical Clarity & Motion Dynamism:** Each tile visually reinforces the beat's narration with continuous `carry_morph` / parallax motion rather than frozen slides, while keeping `4–6s` calm stillness during math derivations (`CTL018`).
7. **Standalone Visual Hygiene & Spoiler Check:** Zero `"Further Reading"` end cards / book-credit end slates, `"Chapter N"`, `"Figure N-M"`, companion-handout, or unexplained internal trace-ID banners/headers anywhere (`CTL016`/`WCTL006`, incl. final beat); muted corner `.card-citation` (`source_citation`) stays inside `SAFE_FRAME`; zero premature formula spoilers.

### Layer 4: Stage 4.5 Automated Multimodal Draft Screening (`critic_audit.py --stage draft-screen`)
Run over `05_output/lecture_draft.mp4` (`assemble.py --quality draft --fast-draft`) before committing CPU to `1080p30` (full details in [`references/critic_loop_guide.md`](./critic_loop_guide.md)):
- **`$0.00` Muted Inline Feed-Preview Probe (`check_inline_preview_0_8s_frames()`):** Samples `t = 0.0, 0.5, 2.0, 4.5, 7.0s` confirming zero pure-black fade-in void, live muted motion (`MAE >= 0.012`), and foreground mass (`>= 0.06` by `t=2.0s`).
- **Tier 0 (`gemini-decision-2`):** **13** parallel atomic checks (`0` output tokens, incl. **`inline_preview_0_8s_clean`**); **Gate 1 H4 locked warning floor: `visual_dynamism >= 2.51 / 4.0`** (`3.51 / 5.0` shifted).
- **Tier 1 (`gemini-helium` `STATIC LOW`, fixed `--tier1-thinking` across 1a/1b/1c):** Director Watch-Notes (incl. `t=0:00–0:08` inline continuity + optional Slot-A thumbnail alignment) + `[GREAT]` protected timestamps, Closed-Book Simulated Student Quiz (`student_quiz_gaps == []` for unpacked name-drops/premises), and 3-Persona Visual Honesty (`visual_honesty_decorative_pct <= 40.0%`).
- **Tier 2 (AST-Triggered `STATIC HIGH 2fps`, `thinking_level="low"`):** Proactive `20–30s` high-res zooms on routes, plots, dense D2/HTML cards, and Tier-1 `visual_sync` timestamps (`--max-zoom-clips 4`).
- **4 Locked Neuro-Symbolic & Anti-Goodhart Guardrails:** (1) OCR grep verification suppresses unverified `LOW`-res hallucinations; (2) `>= 1.0s` temporal persistence downgrades transient mid-morph ghosts to `LOW`; (3) Pause & Ponder, Formula Double-Read, Scale Calibration, and `[GREAT]` moments are strictly shielded from pacing complaints; (4) max **2 bounded repair passes** strictly for `auto_fix_objective` defects, while subjective advisories compile into **`05_output/critic_cp2_digest.md`** (`<= 45` lines, scannable in **90 seconds** at HITL CP-2).

### Repair Decision Tree (Max **3 Iterations** Per Scene; Max **2 Bounded Passes** on Critic Auto-Fixes)
1. **Traceback or `CTL`/`WCTL` error:** Read `docstring_hint` / linter hint + RITL-DOC recipes in [`references/lecture_kit_api.md`](./lecture_kit_api.md) or [`references/web_scene_api.md`](./web_scene_api.md) -> patch `scene.py` / `scene.html` -> re-render draft.
2. **Geometry / DOM Gate C / VLM coordinate bug:** Use contact-sheet ruler grid or `web_gate_c_report.json` offending rects -> adjust zones, padding, or `[data-no-overlap]` bounds -> re-render draft.
3. **Card overflow, missing anchor, or GenMedia fallback:** Tighten text, adjust `width_px`, or refine `editorial_plate` prompt -> re-run `render_assets.py --scenes <scene_id>` -> re-render draft.
4. **Beat timing overrun (`actual_beat_offsets.json` `overrun_s > 0.15s`):** Bind animation `run_time` to `self.timeline.span()` / `remaining_until()` / `wait_until_word()` -> re-render draft.
5. **Stage 4.5 verified objective defect (grep-confirmed typo/ASCII, crop-confirmed clip, pure-black `t=0:00–0:08` void, unpacked name-drop GAP):** Fix surgically (max 2 bounded passes); NEVER auto-rewrite subjective taste advisories — present `05_output/critic_cp2_digest.md` + contact sheets at HITL CP-2.
6. **Still failing after 3 scene iterations:** Stop looping and present the contact sheet + geometry report + critic digest to the user at HITL CP-2.

---

## Gate C — Audio QA, Stage 3.5 Ear Check, Micro-SFX, Stream Parity, Packaging & Final Master Audit (Stages 3, 3.5, 6 & 6b)

### Stage 3 Per-Chunk 5-Point Audio QA & Internal Split Quietness (`03_audio/<scene_id>/<short_hash>.qa.json`)
Automatic in `tts_align.py` (retries bad takes up to 3× — escalating sluggish Attempt 1 takes with a brisk cadence hint and midpoint-splitting trailing repeats — before flagging):
1. **Acoustics & Clipping:** Speech RMS `>= -45.0 dBFS`, no severe digital clipping, clean silence trim *(auto-generated `voices.create()` / `voices.get()` preview clips are exempt from synthesis clipping QA)*.
2. **WPM Anomaly Bound:** `chunk_wpm` within **`[135, 225]`** (`[125, 225]` in `dense_math_mode`) and `active_wpm` within **`[150, 255]`** (`[140, 255]` in `dense_math_mode`).
3. **Transcript Fidelity:** Normalized Levenshtein WER `<= 8.0%` via `gemini-transcribe-1`.
4. **Hallucination / Trailing Repeat + Check #4b Acoustic Boundary Speech Guard:** Zero looped trailing phrases or hallucinated suffixes, plus **Check #4b**: `tail_active_speech_s <= 0.60s` and `head_active_speech_s <= 0.60s` (20ms active frames `> -40 dBFS` outside ASR span `±0.35s`; logs `"trailing_repeat"` + `"untranscribed_tail"` / `"untranscribed_head"`).
5. **Spoken-Tag Leak Guard:** Zero vocal/anchor tags read aloud (`"short pause"`, `"anchor id"`).
6. **Internal Multi-Beat Split Quietness (`<= -36 dBFS`):** Adaptive RMS silence-valley search (`find_rms_valley_s`) snaps multi-beat cuts into genuine inter-sentence silence valleys (`measure_split_rms_dbfs <= -36.0 dBFS`, targeting `<= -42 dBFS`).
7. **Vertical `lyria-4` Phase Lock (`music_bed.py --mode vertical`):** Pure-NumPy FFT onset cross-correlation `>= 0.70` locks 4 stems for `0.5–1.5s` equal-power transitions (`pause_and_ponder` -> solo felt piano); `< 0.70` automatically falls back cleanly to `5.0s` `acrossfade` with a logged diagnostic in `vertical_manifest.json`.

> **Dual `active_wpm` Metric Note:** Do not conflate Stage 3 `QaReport.active_wpm` (`[150, 255]` / `[140, 255]` dense math, excluding `>160ms` internal pauses) with `SceneAudioManifest.pacing_summary.active_wpm` / Gate A `L02` planned `active_wpm` (`[175, 205]` / `[160, 200]` dense math, full speech span excluding inter-beat `visual_hold_s`).

### Stage 3.5 Audio-Only Ear Check (`03_audio/ear_check_report.json`)
Run `critic_audit.py --workspace "<CHAPTER_DIR>" --stage ear-check --json` immediately after Stage 3 and **before** Stage 4/5 rendering:
- Re-verifies DSP split quietness (`<= -36.0 dBFS`) and Check #4b (`<= 0.60s`), fused with `gemini-helium` `content_layers=["AUDIO"]` (`thinking_level="low"`) against `spoken_text` + `pronunciation_glossary` while strictly filtering out `natural_breath`.
- `0` unresolved `[HIGH]` phoneme splices, metallic artifacts, mispronunciations, or scripted math-phrasing slips before rendering video.

### Stage 6 & 6b Master Verification (`05_output/assembly_report.json`, `final_sanity_report.json`, `packaging_qa_report.json`, `youtube_publish_pack.md` & `ffprobe`)
Audit every field of `05_output/assembly_report.json` after `assemble.py --workspace "<CHAPTER_DIR>" --quality final` (plus optional `critic_audit.py --stage final-sanity` and Stage 6b `thumbnails.py`):

| Metric | Pass Threshold |
|---|---|
| Lossless concat (`used_stream_copy`) | `true` (`fallback_reasons == []`; ALL ManimCE AND `WebScene` `final_1080p30.mp4` clips match `h264 High@4.1`, `1920×1080`, `30.000 fps` CFR, `yuv420p`, `bt709`, `timescale 30000`, `has_audio: false`, **Bloom OFF**, theme-matched `0.25s` edge dips; Step-4 `book_unifier.cube` `lut3d` matches active-theme substrate floor/ceiling cleanly) |
| Loudness (`loudness`) | Integrated `-14.0 ± 1.0 LUFS` (`±0.5` target), True Peak `<= -1.0 dBTP` (`<= -0.9` tolerance), two-pass linear `loudnorm` |
| Audio format (`probe`) | `48 kHz` stereo AAC (`192k` final), sample-exact `adelay=<start_frame * 1600>S:all=1` |
| Micro-SFX & Omni Ambient Bus (`sfx_events.json`) | D-minor tonal match with `lyria-4` (+ D5+A5 Pause & Ponder chime deduped within `1.0s`), `<= 12 cues/min` non-ponder density cap, `>= 450 ms` refractory spacing, opt-in `ambient_clips[]` strictly `0.0s` narration-overlap (`L16d`), pre-mixed in NumPy before mastering with `0.000 ms` A/V drift (`--no-sfx` override supported) |
| A/V Sync & Overruns (`probe`, `overrun_audit`) | `|video_dur - audio_dur| <= 0.10 s`; zero severe unresolved overruns (`> 1.5s/beat` or `> 2.0s` total) |
| Stage 6 Final Sanity (`final_sanity_report.json`) | Optional `critic_audit.py --stage final-sanity` (`$0` `check_inline_preview_0_8s_frames()` + `gemini-decision-2` 13-check Tier 0, `~$0.015`) confirms zero regressions vs approved draft (`visual_dynamism >= 2.51 / 4.0`, `inline_preview_0_8s_clean`) |
| Stage 6b Thumbnail Packaging (`packaging_qa_report.json`) | Optional `thumbnails.py`: 3 orthogonal layouts (`1920×1080` or `--uhd` `3840×2160` `< 10 MB`), `0` jargon/DOM/tofu errors, `$0` photometry pass (`warm_chalkboard >= 4.3:1`; light themes `>= 8.0:1` dark pop + `>= 8.0:1` `6px` ink light-edge keyline), Dual VLM pass (`factual_math_check == "PASS"`, **`cold_viewer_curiosity_score >= 0.70`**, **`educational_trust_prestige_score >= 0.65`**), and `t=0:00–0:08` inline preview + `0s..35s` `--video-uri` alignment |
| Chapters, Publish Pack & Captions | `chapters_count == len(scenes)`, embedded `FFMETADATA1` chapters (`-map_chapters 2`), `-movflags +faststart`; **`05_output/youtube_publish_pack.md`** emitted & recorded (`assembly_report.json.youtube_publish_pack`) with `00:00` first chapter, `>= 10s` chapter validation, source attribution, and pinned Pause-&-Ponder draft; `.srt` & `.vtt` clean (`<= 42` chars/line Latin / `<= 20` full-width units CJK, `<= 2` lines, zero scene-cut straddling, zero raw tags, never burned on 16:9) |
| Cost & Repo Hygiene | Real modality-split API spend logged in `project.json` (`experiments_api_calls`, `experiments_estimated_usd`, `nb3_thought_tokens`, `decision_qa_calls`, `helium_qa_calls`, `genmedia_actual_usd`); `git status` clean with zero private scans, `lectures/`, `*.cube`, `theme_picker_sheet.png`, `experiment_refs.json`, `ear_check_report.json`, `critic_audit_report.json`, `critic_cp2_digest.md`, `final_sanity_report.json`, `web_gate_c_report.json`, or `youtube_publish_pack.md` tracked |
