# Automated Multimodal Critic Loop & Anti-Goodhart Guardrails Guide (V5 Phase 2)

Load this reference during **Stage 3.5 (Audio-Only Ear Check)**, **Stage 4.5 (Tiered `480p15` Draft Screening & HITL CP-2 Digest)**, and **Stage 6 (Master Final Sanity)**. Every CLI flag, threshold, schema field, and guardrail below is locked 1:1 to `scripts/critic_audit.py`, `scripts/gemini_qa.py`, `scripts/tts_align.py`, and `scripts/schemas.py` (`CriticAuditReport`, `CriticFinding`).

---

## 1. Architecture, Seam C Binding & CLI Surface (`critic_audit.py`)

`critic_audit.py` closes the multimodal quality loop across three pipeline gates — routing every Gemini call through Seam C (`scripts/gemini_qa.py`: `make_v1beta_client`, `run_decision_triage`, `run_helium_structured_audit`, `extract_usage_telemetry`, `MODEL_RATES_2027_USD_PER_1M`) with zero duplicated SDK/billing code and zero new PyPI deps:

| Stage | CLI Invocation | Input -> Output | Typical Spend / Time |
|---|---|---|---|
| **Stage 3.5 — Ear Check** | `critic_audit.py --workspace "<CHAPTER_DIR>" --stage ear-check --json` | `03_audio/*_audio_manifest.json` + WAVs -> `03_audio/ear_check_report.json` | **`~$0.08`** / `25–35s` |
| **Stage 4.5 — Draft Screen** | `critic_audit.py --workspace "<CHAPTER_DIR>" --stage draft-screen --json` | `05_output/lecture_draft.mp4` (`480p15`) -> `05_output/critic_audit_report.json` + `05_output/critic_cp2_digest.md` | **`~$0.35`** / `75–95s` |
| **Optional Template A/B** | `critic_audit.py --workspace "<CHAPTER_DIR>" --stage ab-compare --ab-compare A.mp4 B.mp4 --json` | Two parameterized `WebScene`/`html_motion` MP4s -> de-biased winner JSON (`05_output/ab_compare_report.json` when attached to `draft-screen`) | **`~$0.0065`** / `8s` |
| **Stage 6 — Final Sanity** | `critic_audit.py --workspace "<CHAPTER_DIR>" --stage final-sanity --json` | `05_output/lecture_final.mp4` (`1080p30`) -> `05_output/final_sanity_report.json` | **`~$0.015`** / `10s` |

**Complete CLI Flags (`critic_audit.py`):**
- `--workspace <CHAPTER_DIR>` *(required)*
- `--stage {ear-check,draft-screen,final-sanity,ab-compare}` *(default: `draft-screen`)*
- `--media <path>` *(optional explicit audio/video override)*
- `--output <path>` *(optional explicit report JSON override)*
- `--tier1-thinking {minimal,low,medium,high}` *(fixed `thinking_level` shared across Tier 1a/1b/1c; default: `medium`)*
- `--max-zoom-clips <int>` *(maximum Tier-2 AST `HIGH 2fps` zoom windows; default: `4`)*
- `--visual-dynamism-floor <float>` *(Gate 1 H4 Tier-0 `visual_dynamism` warning floor on `0–4` scale; default: `2.51`)*
- `--skip-tier2` *(skip Tier-2 AST zoom passes during `draft-screen`)*
- `--ab-compare <VARIANT_A_MP4> <VARIANT_B_MP4>` & `--ab-prompt "<focus>"`
- `--json` *(emit validated `CriticAuditReport` or `AbCompareResult` JSON on stdout)*

---

## 2. Stage 3.5 — Audio-Only Ear Check (`--stage ear-check`)

Runs immediately **after Stage 3 `tts_align.py` and BEFORE Stage 4/5 rendering** so audio retakes never waste Manim or Playwright CPU:

1. **Primary `$0.00` Deterministic DSP Pass (`run_ear_check_dsp()`):** Scans every `03_audio/<scene_id>_audio_manifest.json` and `.qa.json`, re-verifying internal multi-beat splits via `tts_align.measure_split_rms_dbfs <= -36.0 dBFS` (`SPLIT_RMS_MAX_DBFS = -36.0`) and Check #4b acoustic boundary guards (`<= 0.60s`, `BOUNDARY_SPEECH_MAX_S = 0.60`).
2. **Dedicated Audio-Only VLM Pass (`gemini-helium`, `content_layers=["AUDIO"]`, `thinking_level="low"`):** Concatenates per-beat WAVs cleanly using stdlib `wave` (zero FFmpeg overhead), uploads once via free Gemini Files API (`~30 tok/s`), and supplies exact storyboard `spoken_text` + `pronunciation_glossary` so the critic separates **TTS synthesis defects** (`mispronunciation`, `phoneme_splice_or_stutter`, `metallic_artifact`) from **scripted phrasing slips** (`awkward_math_phrasing`, e.g., `"0.4 to 6"` which ASR WER passes).
3. **Natural-Breath Warmth Filter (`_fuse_ear_check_findings()`):** Explicitly discards `natural_breath` / `organic_breath` / `inhale` items so organic human delivery in `Whiteboard Peer Educator` is NEVER sanitized away.
4. **Routing (`03_audio/ear_check_report.json`):** Confirmed `[HIGH]` phoneme splices/artifacts map directly to `tts_chunk_id` for surgical single-chunk `tts_align.py` regeneration (max 2 retries); mispronunciations propose `pronunciation_glossary` entries; scripted phrasing slips are patched before Stage 4!

---

## 3. Stage 4.5 — Tiered `480p15` Draft Screening (`--stage draft-screen`)

Assemble `05_output/lecture_draft.mp4` (`assemble.py --workspace "<CHAPTER_DIR>" --quality draft --fast-draft`), then run `--stage draft-screen`. Before any API call, `critic_audit.py` runs the `$0.00` **`check_inline_preview_0_8s_frames(video_path, theme_id)`** probe (`t = 0.0s, 0.5s, 2.0s, 4.5s, 7.0s` at `320×180`, `< 150ms`) to verify zero pure-black `#000000` fade-in void, live muted motion (`MAE >= 0.012`), and immediate foreground visual mass (`>= 0.06` by `t=2.0s`) inside YouTube's muted *Playback in Feeds* window (`0:00–0:08`). Then `upload_media_once()` uploads the compact `480p15` cut **ONCE** via the free Files API (48h TTL) and shares that single URI across Tiers 0, 1, and 2:

### 3.1 Tier 0 — `gemini-decision-2` Zero-Output-Token Triage (`~$0.015`)
Evaluates **13 parallel atomic rubric questions** in one forward pass (`$0.00` output tokens):
- **6 Binary Defect Checks (`noul`):** `has_unpacked_namedrop`, `has_book_or_chapter_plug`, `has_visual_readability_bug`, `has_audible_glitch`, `has_raw_ascii_math_leak`, `has_telegraphed_puzzle`.
- **4 Binary Positive Checks (`noul`):** `formula_double_read_present`, `scale_calibration_unhurried`, `standalone_cold_outsider_clear`, **`inline_preview_0_8s_clean`** (*verifies `0:00–0:08` opens immediately into concrete visual tension/motion with zero black fade-in and zero channel logo bumper; `< 0.50` emits a `MED` `pacing_advisory` on `0.0..8.0s`*).
- **3 Score Checks (`0–4` scale):**
  - `visual_dynamism` — **Gate 1 H4 Locked Floor: warns if `< 2.51 / 4.0`** (`VISUAL_DYNAMISM_WARN_FLOOR = 2.51`, calibrated from V5.1 `3.012 - 0.5`; `3.51 / 5.0` shifted).
  - `visual_honesty_explanatory_ratio` (warns if `< 2.0 / 4.0`).
  - `hook_first_30s_strength` (warns if `< 2.0 / 4.0`).

### 3.2 Tier 1 — Fixed-`thinking_level` Cached `STATIC LOW` Screening (`~$0.25–$0.30`)
- **Strict Mode & Prefix-Cache Locks:** Uses `media_processing="STATIC"`, `media_resolution="LOW"` (`~105 tok/s`; **NEVER `AGENTIC`** on full cuts), immutable `TIER1_SHARED_SYSTEM_INSTRUCTION`, and an **identical `--tier1-thinking` level** (`medium` default) across Passes 1a, 1b, and 1c so Gemini 4's 95% implicit prefix cache (`$0.075/1M` cached input) never invalidates!
- **Pass 1a — Director Watch-Notes (+ Optional Slot-A Thumbnail Continuity):** Structured `CriticFinding[]` across `audio_defect`, `visual_sync`, `visual_geometry`, `pedagogy_gap`, `pacing_advisory`, plus **`protected_great`** (`severity="GREAT"`, `actionability="protected_keep"`) moments so repairs NEVER break what already shines. Also audits `t=0:00–0:08` muted inline feed-preview continuity — and whenever `05_output/thumbnails/thumbnail_plan.json` + Slot A PNG exist in the workspace, attaches Slot A PNG + paired title so `gemini-helium` verifies thumbnail-to-opening-7s visual promise alignment!
- **Pass 1b — Cached Simulated Student Closed-Book Quiz:** `build_student_quiz_questions()` deterministically extracts `5–8` transfer & named-entity questions from storyboard learning objectives and capitalized companies/papers/case studies, anchored to `BookMemory.learner_profile` (preventing over-naive prerequisite complaints). Evaluates strictly from the video and emits `GAP IN VIDEO: <premise>` for untaught premises or unpacked name-drops (`student_quiz_score`, `student_quiz_gaps`).
- **Pass 1c — Cached 3-Persona Visual Honesty & Retention Audit:** Scores 30s retention buckets and per-plate `explanatory` vs `decorative_wallpaper` tags across **`Backend Engineer`**, **`Staff ML Engineer`**, and **`Skeptical 3B1B Fan`**. Warns when `visual_honesty_decorative_pct > 40.0%`. Hard system & user prompt lock explicitly forbids penalizing Pause & Ponder holds (`3–4s`), Formula Double-Reads, or Operational Scale Calibration!

### 3.3 Tier 2 — AST-Triggered `STATIC HIGH 2fps` Surgical Zooms (`thinking_level="low"`)
Because `LOW` resolution (`70 tok/frame`) cannot resolve `12px` route chamfers or tight edge clips, `extract_ast_zoom_windows()` does **NOT** wait for Tier-1 flags — it proactively queues up to `--max-zoom-clips 4` targeted `20–30s` intervals (`fps=2.0`, `HIGH` resolution, **`thinking_level="low"`** to cap thought-token spend) on the **exact same uploaded Files API URI** whenever static inspection finds:
- Path/route animations in `scene.py` AST (`TracedPath`, `MoveAlongPath`, `trace_route`, `route_mobject`).
- Coordinate plots/charts (`SafeAxes`, `SafeBarChart`, `mpl_chart`).
- Dense `d2_diagram` assets (`>= 5` anchors/routes, `DENSE_D2_MIN_ITEMS = 5`).
- Dense `html_card` assets (`> 45` rendered words, `DENSE_HTML_MIN_WORDS = 45`) or Tier-B bespoke `WebScene` beats.
- Plus any Tier-1 `visual_sync` / `visual_geometry` timestamps!

### 3.4 Optional Position-Debiased Dual-Order (`AB` + `BA`) Template Self-Play (`--ab-compare`)
- **Strict Scope Rule:** Compares **ONLY parameterized `WebScene` / `html_motion` template variants** (e.g., cold-open layout config `A` vs `B`) — **NEVER** author two separate scratch Manim `scene.py` scripts!
- **Theme-Agnostic Evaluation:** `build_ab_compare_decision_questions(..., theme_id)` grades active-theme palette cohesion (`warm_chalkboard`, `engineering_vellum`, or `editorial_broadsheet`) rather than hardcoding any single dark substrate.
- **Mandatory Swapped Execution (`run_ab_template_compare()`):** Runs `gemini-decision-2` (`choice` over `visual_craft`, `pedagogical_clarity`, `overall_winner`) twice — `(A, B)` and `(B, A)` — computing `P_debiased(A) = 0.5 * (P_AB(A) + P_BA(A))` to neutralize `+13–26pp` Clip B recency bias.
- Auto-selects a winner ONLY when both presentation orders agree OR `P_debiased >= 0.70` (`AB_DECISION_CONFIDENT_THRESHOLD`); close margins (`|P_A - P_B| < 0.20`, `AB_DECISION_CLOSE_MARGIN`) escalate to a single `gemini-helium` (`thinking_level="low"`) hybrid layout recommendation.

---

## 4. Stage 6 — Lightweight Master Sanity (`--stage final-sanity`)

After `assemble.py --workspace "<CHAPTER_DIR>" --quality final`, run `--stage final-sanity` (`~$0.015`, ~`10s`): runs `$0.00` `check_inline_preview_0_8s_frames()` plus one Tier-0 `gemini-decision-2` 13-check pass (including `inline_preview_0_8s_clean`) on `05_output/lecture_final.mp4` confirming zero regressions between the approved `480p15` draft and `1080p30` final master, writing `05_output/final_sanity_report.json`.

---

## 5. Four Locked Neuro-Symbolic & Anti-Goodhart Guardrails

Every Stage 4.5 finding passes all four deterministic filters inside `critic_audit.py` before touching code or entering the HITL CP-2 digest:

| # | Guardrail & Function | Failure Mode Prevented | Deterministic Enforcement |
|---|---|---|---|
| **1** | **Neuro-Symbolic OCR Grep Gate** (`verify_ocr_finding_against_sources()`) | `LOW`-res VLM hallucinated typos or cropped glyphs. | Extracts claimed wrong substring from any `text_or_typo` finding and greps `scene.py` AST string literals, `director_storyboard.json`, and HTML/D2 specs. If absent from source (and not `HIGH`-res confirmed), sets `verified=False`, `suppressed_reason="unverified_lowres_ocr_hallucination"`, and blocks auto-fix. |
| **2** | **Temporal Persistence Gate `>= 1.0s`** (`enforce_temporal_persistence()`) | Single-frame mid-`Create` / mid-`morph_formula` crossfade ghosts. | Requires `duration_s >= 1.0` (`TEMPORAL_PERSISTENCE_MIN_S = 1.0`) or endpoint confirmation before promoting `visual_geometry`/`visual_sync`/`visual_honesty` items to `HIGH`. Transient `< 1.0s` artifacts auto-downgrade to `severity="LOW"` polish and NEVER trigger auto-repair loops. |
| **3** | **Protected Pedagogical Taste Invariants** (`protect_pedagogical_invariants()`) | Hyperactive YouTube persona bias penalizing deliberate pedagogical calm. | Cross-references every `pacing_advisory` timestamp against `ReconciledTimeline` beat metadata: automatically suppresses any complaint overlapping `pause_and_ponder == True`, a Formula Double-Read beat, an Operational Scale Calibration beat, or a `[GREAT]` (`protected_keep`) timestamp! |
| **4** | **Objective-Only Bounded Auto-Fix (Max 2 Passes) vs. 90-Second CP-2 Digest** (`classify_finding_actionability()` + `write_cp2_digest()`) | Goodhart's Law / unbounded judge->rewrite taste collapse. | **`auto_fix_objective` (max 2 bounded repair passes):** verified DSP/Ear-Check audio splice or stutter, grep-confirmed typo or raw ASCII `<=`/`->`, geometry/crop-confirmed border clip or missing axis, Student Quiz factual `GAP` on an unpacked name-drop.<br>**`hitl_cp2_advisory` (NEVER auto-rewritten):** pacing, metaphor, visual honesty, and retention critiques compiled into **`05_output/critic_cp2_digest.md` (`<= 45` lines, `CP2_DIGEST_MAX_LINES = 45`, scannable in 90 seconds at HITL CP-2)**! |
