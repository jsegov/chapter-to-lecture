# Shared Pydantic v2 IR Schemas, CP-1 Outline & Storyboard Linter Contracts

Load this reference during **Stage 1 (Ingestion)** and **Stage 2 (Pedagogy & Storyboard)**. All models live in `skills/chapter-to-lecture/scripts/schemas.py` and inherit from `StrictModel` (`ConfigDict(extra="forbid", validate_assignment=True)`) — **unknown keys fail validation immediately**.

---

## 1. CLI Validator & Locked Regex Patterns

Validate any JSON artifact on disk via:
```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/schemas.py" validate <kind> <path> [--json]
```
Supported `<kind>` values (`9` total):
`project` | `book_memory` | `prep_report` | `chapter_knowledge` | `storyboard` | `audio_manifest` | `anchors` | `actual_beat_offsets` | `render_meta`.

### Locked Identifier & Value Regexes (`schemas.py`)
| Type / Field | Exact Regex | Example |
|---|---|---|
| `Sha256Str` | `^sha256:[0-9a-f]{64}$` | `sha256:9f86d081884c...` |
| `SlugStr` (`book_id`, `chapter_id`, `lesson_id`) | `^[a-z0-9][a-z0-9_-]{1,63}$` | `ch04_collaborative_eval` |
| `SceneIdStr` (`scene_id`) | `^scene_[0-9]{2}_[a-z0-9_]+$` | `scene_01_trace23_hook` |
| `HexColorStr` | `^#[0-9A-Fa-f]{6}$` | `#58C4DD` |
| `beat_id` | `^s[0-9]{2}_b[0-9]{2}$` | `s01_b01` |
| `tts_chunk_id` | `^s[0-9]{2}_chunk_[0-9]{2}$` | `s01_chunk_01` |
| `asset_id` | `^[a-z0-9][a-z0-9_-]{1,48}$` | `trace23_card` |
| `VisualEvent.trigger` | `^(beat_start\|speech_end\|anchor:[a-z0-9_]+)$` | `anchor:ann_b_fail` |
| `section_id` / `block_id` / `fig_id` / `eq_id` / `ConceptNode.id` | `^sec_[a-z0-9_]+$` / `^blk_[0-9]{3,}$` / `^fig_[a-z0-9_]+$` / `^eq_[a-z0-9_]+$` / `^c_[a-z0-9_]+$` | `sec_kappa`, `blk_001`, `fig_4_1`, `eq_kappa`, `c_chance_agree` |

---

## 2. Core Artifact Contracts (Compact Valid Examples)

### 2.1 `01_ingested/chapter_knowledge.json` (`ChapterKnowledge`)
`schemas.py validate chapter_knowledge` additionally runs Kahn's topological sort (DAG acyclicity), checks `source_blocks` / `figure_refs` / `cross_refs` referential integrity, and dry-runs every `equations[].latex` through `tex2typst` + `typst.compile()`.

```json
{
  "schema_version": "1.0",
  "book_id": "evals_for_ai_engineers",
  "book_title": "Evals for AI Engineers",
  "chapter_id": "ch04_collaborative_eval",
  "chapter_number": 4,
  "chapter_title": "Collaborative Evaluation Practices",
  "domain": "cs_ml_engineering",
  "source_provenance": {
    "input_type": "phone_photos",
    "raw_file_count": 10,
    "normalized_page_count": 19,
    "printed_page_range": [55, 73],
    "missing_printed_pages": [],
    "extraction_method": "host_agent_vision",
    "quality_warnings": []
  },
  "source_pages": [
    {
      "page_index": 1,
      "printed_page": 55,
      "normalized_image_path": "inputs/normalized/p001_single.png",
      "source_raw_file": "inputs/raw/photo-1.jpg",
      "spread_side": "single",
      "blur_score": 412.5,
      "warnings": []
    }
  ],
  "sections": [
    {
      "section_id": "sec_cohens_kappa",
      "title": "Measuring Agreement with Cohen's Kappa",
      "printed_page_span": [60, 66],
      "blocks": [
        {
          "block_id": "blk_001",
          "type": "definition",
          "title": "Cohen's Kappa",
          "markdown": "Kappa adjusts observed agreement $P_o$ for chance agreement $P_e$.",
          "equations": [
            {
              "eq_id": "eq_cohens_kappa",
              "label": "(4.1)",
              "latex": "\\kappa = \\frac{P_o - P_e}{1 - P_e}",
              "typst_preview": null,
              "latex_verified": true,
              "typst_verified": true,
              "symbols_used": ["\\kappa", "P_o", "P_e"]
            }
          ],
          "figure_refs": ["fig_4_1"],
          "cross_refs": [],
          "user_highlighted": false,
          "provenance": { "printed_pages": [61], "normalized_pages": ["inputs/normalized/p007_left.png"] }
        }
      ]
    }
  ],
  "figures": [
    {
      "fig_id": "fig_4_1",
      "label": "Figure 4-1",
      "caption": "Three-phase collaborative rubric alignment workflow.",
      "figure_type": "swimlane_workflow",
      "figure_policy": "redraw_first",
      "visual_strategy": "RECONSTRUCT_IN_D2",
      "redrawable": true,
      "copyright_source_asset": true,
      "reference_crop_path": null,
      "semantic_summary": "Independent labeling -> Kappa check -> Refine rubric loop until >= 0.7.",
      "regions": [{ "region_id": "phase_1", "label": "Phase 1", "bbox_norm": [0.05, 0.1, 0.95, 0.35] }],
      "extracted_data_or_spec": { "phases": ["Independent", "Measure", "Align"] },
      "provenance": { "printed_pages": [59], "normalized_pages": ["inputs/normalized/p005_left.png"] }
    }
  ],
  "concept_dag": {
    "nodes": [
      {
        "id": "c_chance_agree",
        "label": "Chance Agreement P_e",
        "node_type": "concept",
        "source_blocks": ["blk_001"],
        "is_implicit_prereq": false,
        "is_core_pillar": true,
        "complexity": 2,
        "visualizability": 5
      },
      {
        "id": "c_cohens_kappa",
        "label": "Cohen's Kappa",
        "node_type": "definition",
        "source_blocks": ["blk_001"],
        "is_implicit_prereq": false,
        "is_core_pillar": true,
        "complexity": 3,
        "visualizability": 5
      }
    ],
    "edges": [{ "source": "c_chance_agree", "target": "c_cohens_kappa", "relation": "motivates" }]
  },
  "implicit_prerequisites": [
    {
      "concept_id": "c_error_analysis",
      "name": "Error Analysis & Failure Modes",
      "reason_needed": "Defines trace pass/fail labels used in annotation.",
      "source_chapter_hint": "Chapter 3",
      "recommended_treatment": "RECAP_INLINE",
      "est_recap_sec": 30
    }
  ]
}
```

### 2.2 `../book_memory.json` (`BookMemory`)
Lives at `./lectures/<book_id>/book_memory.json`. Carries `voice_config_ref` (canonical `"voice_config.json"` at `<BOOK_DIR>/voice_config.json`, with backwards-compatible fallback for legacy chapter-nested refs), `learner_profile` (`preferred_runtime_band_min` defaults to `(15, 22)`), `global_symbol_color_ledger` (`{symbol: {hex, color_name, meaning, spoken_as, first_chapter}}`), `notation_collisions[]`, and `completed_chapters[]`.

### 2.3 `02_pedagogy/director_storyboard.json` (`DirectorStoryboard`)
Key strict invariants:
- `scenes[].scene_index` must be contiguous `1..N`; `audio_manifest_ref` must equal `"03_audio/<scene_id>_audio_manifest.json"`.
- `ACT_ORDER` starts with optional `"act0_stage_setting"` followed by `"act1_hook"`..`"act7_synthesis_callback"` (`OPENING_ACTS = {"act0_stage_setting", "act1_hook"}`). Both opening acts ban `introduces_formalism: true` and `display_latex`, and cap `new_technical_terms` at `<= 2` plain-English framing terms in the first 150 spoken words.
- `deferred_to_book: list[DeferredBookItem]` records the ~25–35% book reference layer (`topic`, `source_blocks`, `source_pages >= 1`, `reason` in `routine_code_or_drill | sibling_variant_or_table | sop_or_checklist | algebraic_proof_plumbing | secondary_sidebar_or_caveat | offloaded_to_study_sheet`, `spoken_signpost_scene_id`, `spoken_signpost_note`, `in_study_sheet`).
- `pacing_profile` defaults: `target_overall_wpm_range: [165, 185]`, `target_active_wpm_range: [175, 205]` (planned speech-span WPM), `target_silence_ratio_range: [0.08, 0.14]`, `tts_chunk_word_range: [75, 150]`.
- `beats[].audio_track.visual_hold_s` in `[0.0, 12.5]`: `pause_and_ponder: true` requires `>= 3.0s`; non-ponder beats cap at `<= 2.0s` (`> 3.0s` error), with `>= 50%` of beats `<= 1.2s` in full lectures. Split Goldilocks `75–150w` `tts_chunk_id` windows across **2–4 snappy beats** (warn on monolithic single-beat chunks `> 95w`).
- `beats[].visual_track.layout_zones.bottom_caption_safe_zone` must equal `"RESERVED_EMPTY"`; `on_screen_text_max_words <= 25` (non-card text), `active_equation_lines <= 3`, `active_palette_keys <= 4`. HTML cards cap at `<= 75` rendered words (`> 100` error), two-tier speech-vs-card content overlap (`<= 45%` dense `> 65w` / `<= 65%` slim `<= 65w`), `manim_card <= 40%` runtime (`> 55%` error), and `<= 2` consecutive card scenes.
- Every `<anchor id="foo"/>` in `spoken_text` must appear 1:1 as `trigger: "anchor:foo"` in `visual_events[]` (and vice versa).

```json
{
  "schema_version": "1.0",
  "book_id": "evals_for_ai_engineers",
  "chapter_id": "ch04_collaborative_eval_v2",
  "lesson_id": "ch04_stage_setting_v2",
  "title": "Why 90% Agreement Can Still Mean Zero Alignment",
  "running_example": "Trace #23 real-estate duplex pitch scored by Annotators A, B, and C",
  "target_duration_sec": 60,
  "is_vertical_slice": true,
  "pacing_profile": {
    "target_overall_wpm_range": [165, 185],
    "target_active_wpm_range": [175, 205],
    "target_silence_ratio_range": [0.08, 0.14],
    "dense_math_mode": false,
    "tts_chunk_word_range": [75, 150],
    "min_words_per_new_term": 150,
    "fps": 30
  },
  "symbol_palette": {
    "P_o": { "hex": "#83C167", "color_name": "GREEN", "meaning": "Observed agreement", "spoken_as": "P sub oh" },
    "P_e": { "hex": "#FC6255", "color_name": "RED", "meaning": "Chance agreement", "spoken_as": "P sub e" },
    "kappa": { "hex": "#FFFF00", "color_name": "YELLOW", "meaning": "Cohen's kappa", "spoken_as": "kappa" }
  },
  "pronunciation_glossary": { "kappa": "KAP-uh", "P_o": "P sub oh", "P_e": "P sub e" },
  "custom_vocabulary": ["kappa", "Cohen", "rubric", "annotator", "duplex"],
  "deferred_to_book": [
    {
      "topic": "Python cohens_kappa implementation and edge-case guard",
      "source_blocks": ["blk_001"],
      "source_pages": [63, 64],
      "reason": "routine_code_or_drill",
      "spoken_signpost_scene_id": "scene_01_stage_and_trace23",
      "spoken_signpost_note": "Book contract announces code listings and checklists live in Chapter 4 pp. 63-64 and the companion study sheet.",
      "in_study_sheet": true
    }
  ],
  "scenes": [
    {
      "scene_id": "scene_01_stage_and_trace23",
      "scene_index": 1,
      "act": "act0_stage_setting",
      "title": "Stage-Setting & the Trace #23 Split",
      "chapter_marker_label": "1. Stage-Setting & the Trace #23 Split",
      "music_mood": "curiosity",
      "visual_modality": "manim_card",
      "estimated_duration_sec": 53.2,
      "introduces_formalism": false,
      "new_technical_terms": ["criteria drift"],
      "active_palette_keys": ["P_o", "P_e", "kappa"],
      "source_grounding": { "blocks": ["blk_001"], "figures": [], "equations": [], "source_pages": [55, 67] },
      "canvas_entry_state": "Clean #000000 stage with native Manim Chapter 3 -> Chapter 4 roadmap",
      "canvas_exit_state": "Slim Trace #23 card spotlighted on Annotator B disagreement",
      "assets": [
        {
          "asset_id": "trace23_card",
          "producer": "html_card",
          "template": "trace_review_card",
          "spec": {
            "title": "Trace #23 · Criterion: Client Persona Match",
            "subtitle": "Real-Estate Duplex Pitch",
            "badge": "2-to-1 Split",
            "turns": [
              {
                "role": "assistant",
                "label": "Bot",
                "text": "Duplex near transit: $2,400/mo gross yield, 3% local vacancy.",
                "anchor_id": "criterion_hdr"
              }
            ],
            "annotators": [
              { "name": "A", "verdict": "PASS", "rationale": "Accurate cash flow", "anchor_id": "ann_a" },
              { "name": "B", "verdict": "FAIL", "rationale": "Retail tone", "anchor_id": "ann_b" },
              { "name": "C", "verdict": "PASS", "rationale": "Low vacancy cited", "anchor_id": "ann_c" }
            ]
          },
          "expected_anchors": ["criterion_hdr", "ann_a", "ann_b", "ann_c"],
          "expected_routes": [],
          "width_px": 1200,
          "dpr": 3
        }
      ],
      "audio_manifest_ref": "03_audio/scene_01_stage_and_trace23_audio_manifest.json",
      "beats": [
        {
          "beat_id": "s01_b01",
          "tts_chunk_id": "s01_chunk_01",
          "pedagogical_intent": "Welcome viewer, bridge Chapter 3 solo evals to Chapter 4 team scale, and name criteria drift",
          "audio_track": {
            "spoken_text": "Welcome to Chapter Four. <short pause> In Chapter Three, you hunted AI failure modes solo inside one local notebook. Now we're scaling evaluation across an entire team, and that's where hidden criteria drift quietly breaks everything. <breath> Even sharp reviewers read the exact same model reply and walk away with completely opposite verdicts.",
            "caption_text": "Welcome to Chapter 4. In Chapter 3, you hunted AI failure modes solo inside one local notebook. Now we're scaling evaluation across an entire team, and that's where hidden criteria drift quietly breaks everything. Even sharp reviewers read the exact same model reply and walk away with completely opposite verdicts.",
            "style_cue": "puzzle",
            "visual_hold_s": 0.8,
            "pause_and_ponder": false,
            "estimated_speech_sec": 16.0
          },
          "visual_track": {
            "layout_zones": { "main_stage": "Native Manim Ch.3 -> Ch.4 team-eval transition", "bottom_caption_safe_zone": "RESERVED_EMPTY" },
            "on_screen_text_max_words": 12,
            "active_equation_lines": 0,
            "display_latex": [],
            "asset_refs": [],
            "visual_events": [
              { "trigger": "beat_start", "action": "Animate Manim solo-to-team node diagram from 0:00" }
            ]
          }
        },
        {
          "beat_id": "s01_b02",
          "tts_chunk_id": "s01_chunk_01",
          "pedagogical_intent": "Give 3-question roadmap, book co-pilot contract, and mount slim Trace #23 card framed by criterion",
          "audio_track": {
            "spoken_text": "Today we'll unpack three core questions together: why raw agreement lies, how Cohen's kappa fixes it, and how teams realign rubrics fast. We'll park Python listings and checklists in the book and your study sheet so we stay visual. <anchor id=\"show_card\"/> Here's our running test case, scored strictly on client persona fit.",
            "caption_text": "Today we'll unpack three core questions together: why raw agreement lies, how Cohen's kappa fixes it, and how teams realign rubrics fast. We'll park Python listings and checklists in the book and your study sheet so we stay visual. Here's our running test case, scored strictly on client persona fit.",
            "style_cue": "puzzle",
            "visual_hold_s": 1.2,
            "pause_and_ponder": false,
            "estimated_speech_sec": 16.0
          },
          "visual_track": {
            "layout_zones": { "main_stage": "trace23_card", "bottom_caption_safe_zone": "RESERVED_EMPTY" },
            "on_screen_text_max_words": 10,
            "active_equation_lines": 0,
            "display_latex": [],
            "asset_refs": ["trace23_card"],
            "visual_events": [
              { "trigger": "beat_start", "action": "Display 3-icon Manim roadmap and book-handoff badge" },
              { "trigger": "anchor:show_card", "action": "FadeIn trace23_card and pulse criterion header", "target_asset": "trace23_card", "target_anchor": "criterion_hdr" }
            ]
          }
        },
        {
          "beat_id": "s01_b03",
          "tts_chunk_id": "s01_chunk_01",
          "pedagogical_intent": "Frame 2-to-1 Trace #23 split and pose pause-and-ponder question before revealing hidden rubric gap",
          "audio_track": {
            "spoken_text": "Three seasoned domain experts read that single housing recommendation and split two against one. Two reviewers stamped it good because the numbers hold up. <anchor id=\"spot_b\"/> Yet Reviewer B flagged a flaw the others brushed past. Before we peek at their notes, what could make seasoned experts clash on one short paragraph?",
            "caption_text": "Three seasoned domain experts read that single housing recommendation and split two against one. Two reviewers stamped it good because the numbers hold up. Yet Reviewer B flagged a flaw the others brushed past. Before we peek at their notes, what could make seasoned experts clash on one short paragraph?",
            "style_cue": "puzzle",
            "visual_hold_s": 3.2,
            "pause_and_ponder": true,
            "estimated_speech_sec": 16.0
          },
          "visual_track": {
            "layout_zones": { "main_stage": "trace23_card", "bottom_caption_safe_zone": "RESERVED_EMPTY" },
            "on_screen_text_max_words": 8,
            "active_equation_lines": 0,
            "display_latex": [],
            "asset_refs": ["trace23_card"],
            "visual_events": [
              { "trigger": "anchor:spot_b", "action": "Spotlight Annotator B FAIL badge on trace23_card", "target_asset": "trace23_card", "target_anchor": "ann_b" }
            ]
          }
        }
      ]
    }
  ]
}
```

### 2.4 Downstream Stage 3–5 Schemas (Read-Only Contracts for Scene Authoring & Assembly)
- **`SceneAudioManifest` (`03_audio/<scene_id>_audio_manifest.json`):** `fps: 30`, `sample_rate: 24000`, `total_frames`, `total_scene_duration_s`, `pacing_summary.{spoken_words, active_speech_s, silence_s, silence_ratio, overall_wpm, active_wpm}`, and `beats[]` (`beat_id`, `tts_chunk_id`, `audio_file`, `style_cue`, `chunk_audio_start_s`, `chunk_audio_end_s`, `chunk_rms_dbfs`, `timeline_start_s`, `speech_start_s`, `speech_end_s`, `visual_hold_s`, `pause_and_ponder`, `timeline_end_s`, `spoken_text`, `caption_text`, `cues: {cue_id: float}`, `words[]`, `caption_words[{text, start_s, end_s}]`).
- **`AssetAnchorsManifest` (`04_scenes/<scene_id>/assets/<asset_id>.anchors.json`):** `asset_id`, `producer`, `spec_hash`, `canvas_px.{width, height, dpr, physical_width, physical_height}`, `anchors.{key: {x, y, w, h}}`, `routes.{edge_id: [[u, v], ...]}`, `qa_checks.{overflow_x_px, overflow_y_px, missing_expected_anchors, missing_expected_routes}`.
- **`ActualBeatOffsets` (`04_scenes/<scene_id>/actual_beat_offsets.json`):** `scene_id`, `fps` (`15` draft / `30` final), `planned_total_s`, `actual_total_s`, `has_overrun`, `total_overrun_s`, `max_overrun_s`, `beats[{beat_id, planned_start_s, planned_end_s, actual_start_s, actual_end_s, overrun_s, cue_misses}]`.
- **`RenderMeta` (`04_scenes/<scene_id>/render_meta.json`):** `scene_id`, `quality` (`"draft_480p15"` | `"final_1080p30"`), `artifact_path`, `code_hash`, `render_input_hash`, `mp4_sha256`, `color_graded`, `saturation`, `stream_spec.{codec, profile, level: int, width, height, fps, pix_fmt, video_track_timescale, color_space, has_audio, duration_s, frame_count}`, `geometry_passed`, `geometry_error_count`, `has_timing_overrun`, `max_overrun_s`, `contact_sheet_paths`, `render_wall_s`.

---

## 3. HITL Checkpoint CP-1 Outline Template (`02_pedagogy/lesson_outline.md`)

Present this exact structure at **CP-1** before compiling `director_storyboard.json`. **Do NOT present a narrator voice choice menu at CP-1** — `Whiteboard Peer Educator` is auto-locked per book.

```markdown
# Lecture Outline — <Book Title>, Chapter <N>: <Chapter Title>
> **HITL Checkpoint CP-1:** Review runtime, ~70/30 `DEFER TO BOOK` split, prerequisites, running example, and scene roadmap below. Reply to approve or adjust before TTS & scene generation begin.

- **Source Pages:** pp. <start>–<end> (<page_count> pages)
- **Learner Profile:** <background_level> | <goal> (from `../book_memory.json`)
- **Narrator:** `Whiteboard Peer Educator` (auto-locked per book via `<BOOK_DIR>/voice_config.json`)
- **Adaptive Format & Runtime:** <Single Video (15–22 min, 6–9 scenes) | 2-Part Series> (<K> core pillars)
- **Pacing Budget:** ~<W> words | 165–185 overall WPM (175–205 planned speech WPM) | 8–14% silence | ~<C> multi-beat TTS chunks (<= 90 RPD)
- **Persistent Running Example:** <Single concrete example threaded Act 0/1 -> Act 7>
- **Visual Mix & Card Budget:** `manim_card <= 40%` runtime | `<= 2` consecutive card scenes | `<= 75w`/card | `redraw_first` policy

## 1. Prerequisite Audit (`[x]` = included)
- [x] **<Prereq>** (`RECAP_INLINE`, ~35s) — *<Why needed; source chapter>*

## 2. 70/30 Textbook Distillation Triage
| Bucket | Share | Elements |
| :--- | ---: | :--- |
| **AMPLIFY** *(Video Spine)* | ~50% | ... |
| **KEEP & VISUALIZE** *(Video Spine)* | ~20% | ... |
| **DEFER TO BOOK** *(+ standard `companion_study_sheet.md`)* | ~25–35% | *See Section 2b below* |
| **CUT FROM VIDEO** *(Boilerplate)* | ~0% | ... |

## 2b. DEFER TO BOOK (~25–35%) Signpost Table
| Deferred Topic | Source Blocks | Printed Pages | Reason | Spoken Signpost Scene | In Study Sheet? |
| :--- | :--- | :--- | :--- | :--- | :---: |

## 3. Global Symbol & Color Lock (<= 4 Active Colors/Frame)
| Symbol | Color | Hex | Spoken As |
| :--- | :--- | :--- | :--- |

## 4. Stage-Setting & Seven-Act Scene Roadmap (`act0_stage_setting` -> `act7_synthesis_callback`)
| # | Scene ID | Act | Est. Min | Modality & Assets | Card Words | Visual Metaphor | Formalism? | Pages |
|---:|---|---|---:|---|---:|---|---|---|
```

---

## 4. `lint_storyboard.py` Rules (`L01`–`L10`) & SHA-256 DAG Nodes

Run: `uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/lint_storyboard.py" --workspace "<CHAPTER_DIR>" [--strict] [--json]`
- Exit codes: **`0`** pass (`0` errors, and `0` warnings under `--strict`), **`1`** lint failure, **`2`** file missing/unparseable.
- Report written atomically to `02_pedagogy/storyboard_lint_report.json` (`{passed, error_count, warning_count, metrics, findings}`).

| Rule | Enforced Invariant (V2) |
|---|---|
| `L01` | Valid `DirectorStoryboard` schema, contiguous `scene_index`, unique IDs, exact `audio_manifest_ref`, valid `source_grounding` & `deferred_to_book[]` block/page/scene refs against `chapter_knowledge.json` (`ERROR`); full lectures (`>= 8` blocks) warn if `deferred_to_book == []` or primary block coverage `> 90%` |
| `L02` | Overall WPM `165–185` warn / `150–200` error (`150–180` / `135–200` dense math); planned speech WPM `175–205` warn / `160–225` error (`160–200` / `145–225` dense math); per-beat WPM `[130, 210]` warn / `[110, 240]` error (`>= 15w` beats); silence ratio `8–14%` (`8–16%` dense math) warn / `6–20%` error; `pause_and_ponder=true` requires `visual_hold_s >= 3.0` (`ERROR`); non-ponder `visual_hold_s > 2.0s` warn / `> 3.0s` error; full-lecture pause variety `>= 50%` beats `<= 1.2s` warn |
| `L03` | Zero raw LaTeX, Unicode math, SSML, `<long pause>`, `[brackets]`, literal syntax prose in `spoken_text`; zero leaked `<tags>` in `caption_text` (`ERROR`); full lectures (`>= 1,000w`) warn if allowlisted vocal tags (`<short pause>`/`<breath>`/`<chuckle>`) `== 0` or `> 6.0/100w` |
| `L04` | Zero condescending phrases (`obviously`, `clearly`, `trivially`, `simply memorize`, `as is easily seen`, etc. `ERROR`); full lectures (`>= 1,000w`) warn on contractions `< 0.5/100w` (possessives excluded), avg sentence `> 19.0w`, or direct `?` cadence `< 1.0` per 4 min |
| `L05` | `>= 150` spoken words/new term warn (`< 130` error); opening acts (`act0_stage_setting`, `act1_hook`) allow `<= 2` plain-English framing terms within the first `150` spoken words (`> 2` error) |
| `L06` | Monotonic `ACT_ORDER` (`act0_stage_setting` optional through `act7_synthesis_callback`); zero formalism/equations in both `act0_stage_setting` and `act1_hook`; first `introduces_formalism` arrives `>= 30%` runtime (slice: `>= scene_index 2`); full lectures require at least one opening act (`act0|act1`) plus `act2`, `act3`, `act4`, `act7` |
| `L07` | Goldilocks `tts_chunk_id` (`75–150` words warn / `[45, 175]` error, contiguous beats, uniform `style_cue`, `<= 65` warn / `<= 90` error total chunks, trailing `?` `< 1.5s` hold warn, and monolithic single-beat chunk `> 95w` warn to encourage 2–4 snappy beats/chunk) |
| `L08` | Strict 1:1 parity between `<anchor id="..."/>` in `spoken_text` and `anchor:...` in `visual_events[]`; valid `asset_refs`, `target_asset`, and `target_anchor` |
| `L09` | Canonical `_C` palette (`<= 4` `active_palette_keys` defined in `symbol_palette`), `bottom_caption_safe_zone == "RESERVED_EMPTY"`, `<= 25` non-card words, `<= 3` equation lines, `redraw_first`, HTML card rendered words `> 75w` warn / `> 100w` error, **two-tier speech-vs-card content overlap warn (`> 45%` dense cards `> 65w` / `> 65%` slim cards `<= 65w`, `>= 12` content tokens)**, `manim_card` runtime `> 40%` warn / `> 55%` error (full lecture `>= 3` scenes), and consecutive `manim_card` scenes `> 2` error |
| `L10` | Every `display_latex[].latex` dry-runs cleanly via `tex2typst` + `typst.compile()` (when `math_engine == "typst"`) |

**SHA-256 DAG Nodes (`project.json`):** `N0 prep` -> `N1 ingestion` -> `N2 storyboard` -> `N3a tts_chunk_v1` (anchor-tag-invariant!) + `N3b audio_manifest` -> `N4 asset_spec` -> `N5 scene_render` -> `N6 assembly`. Editing one scene invalidates only that scene's downstream nodes.
