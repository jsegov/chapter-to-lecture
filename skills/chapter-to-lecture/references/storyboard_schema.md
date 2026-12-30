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
Lives at `./lectures/<book_id>/book_memory.json`. Carries `voice_config_ref`, `learner_profile`, `global_symbol_color_ledger` (`{symbol: {hex, color_name, meaning, spoken_as, first_chapter}}`), `notation_collisions[]`, and `completed_chapters[]`.

### 2.3 `02_pedagogy/director_storyboard.json` (`DirectorStoryboard`)
Key strict invariants:
- `scenes[].scene_index` must be contiguous `1..N`; `audio_manifest_ref` must equal `"03_audio/<scene_id>_audio_manifest.json"`.
- `beats[].visual_track.layout_zones.bottom_caption_safe_zone` must equal `"RESERVED_EMPTY"`.
- `beats[].visual_track.on_screen_text_max_words <= 25`, `active_equation_lines <= 3`, `active_palette_keys` length `<= 4`.
- `beats[].audio_track.visual_hold_s` in `[0.0, 12.5]`; if `pause_and_ponder: true`, `visual_hold_s >= 3.0` (enforced by `L02`).
- Every `<anchor id="foo"/>` in `spoken_text` must appear 1:1 as `trigger: "anchor:foo"` in `visual_events[]` (and vice versa).

```json
{
  "schema_version": "1.0",
  "book_id": "evals_for_ai_engineers",
  "chapter_id": "ch04_vertical_slice",
  "lesson_id": "ch04_slice_v1",
  "title": "Why 90% Agreement Can Still Mean Zero Alignment",
  "running_example": "Trace #23 real-estate duplex pitch scored by Annotators A, B, and C",
  "target_duration_sec": 245,
  "is_vertical_slice": true,
  "pacing_profile": {
    "target_overall_wpm_range": [165, 185],
    "target_active_wpm_range": [185, 200],
    "target_silence_ratio_range": [0.10, 0.15],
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
  "scenes": [
    {
      "scene_id": "scene_01_trace23_hook",
      "scene_index": 1,
      "act": "act1_hook",
      "title": "The Disagreement on Trace #23",
      "chapter_marker_label": "1. The Disagreement on Trace #23",
      "music_mood": "curiosity",
      "visual_modality": "manim_card",
      "estimated_duration_sec": 45.0,
      "introduces_formalism": false,
      "new_technical_terms": [],
      "active_palette_keys": ["P_o", "P_e", "kappa"],
      "source_grounding": { "blocks": ["blk_001"], "figures": [], "equations": [], "source_pages": [55, 67] },
      "canvas_entry_state": "Clean #000000 stage",
      "canvas_exit_state": "Trace #23 card dims with Annotator B disagreement framed",
      "assets": [
        {
          "asset_id": "trace23_card",
          "producer": "html_card",
          "template": "trace_review_card",
          "spec": { "title": "Trace #23", "turns": [], "annotators": [] },
          "expected_anchors": ["ann_a", "ann_b", "ann_c"],
          "expected_routes": [],
          "width_px": 1200,
          "dpr": 3
        }
      ],
      "audio_manifest_ref": "03_audio/scene_01_trace23_hook_audio_manifest.json",
      "beats": [
        {
          "beat_id": "s01_b01",
          "tts_chunk_id": "s01_chunk_01",
          "pedagogical_intent": "Hook viewer with three experts disagreeing on one AI answer",
          "audio_track": {
            "spoken_text": "Look closely at Trace twenty-three. <anchor id=\"show_card\"/> Three experienced reviewers read the exact same duplex pitch...",
            "caption_text": "Look closely at Trace #23. Three experienced reviewers read the exact same duplex pitch...",
            "style_cue": "puzzle",
            "visual_hold_s": 3.0,
            "pause_and_ponder": true,
            "estimated_speech_sec": 12.0
          },
          "visual_track": {
            "layout_zones": { "main_stage": "trace23_card", "bottom_caption_safe_zone": "RESERVED_EMPTY" },
            "on_screen_text_max_words": 10,
            "active_equation_lines": 0,
            "display_latex": [],
            "asset_refs": ["trace23_card"],
            "visual_events": [
              { "trigger": "beat_start", "action": "FadeIn SafeTitle" },
              { "trigger": "anchor:show_card", "action": "FadeIn trace23_card", "target_asset": "trace23_card", "target_anchor": "ann_b" }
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

Present this exact structure at **CP-1** before compiling `director_storyboard.json`:

```markdown
# Lecture Outline — <Book Title>, Chapter <N>: <Chapter Title>
> **HITL Checkpoint CP-1:** Review runtime, running example, prerequisites, and cut/offload list below. Reply to approve or adjust before TTS & scene generation begin.

- **Source Pages:** pp. <start>–<end> (<page_count> pages)
- **Adaptive Format & Runtime:** <Single Video (~20 min, 10 scenes) | 2-Part Series> (<K> core pillars)
- **Pacing Budget:** ~<W> words | 165–185 overall WPM (185–200 active) | 10–15% silence | ~<C> TTS chunks (<= 90 RPD)
- **Persistent Running Example:** <Single concrete example threaded Act 1 -> Act 7>
- **Figure Policy:** `redraw_first` (100% original 3b1b dark visuals; zero cropped publisher scans)

## 1. Prerequisite Audit (`[x]` = included)
- [x] **<Prereq>** (`RECAP_INLINE`, ~35s) — *<Why needed; source chapter>*

## 2. Five-Bucket Content Triage
| Bucket | Share | Elements |
| :--- | ---: | :--- |
| **AMPLIFY** | ~60% | ... |
| **KEEP & VISUALIZE** | ~25% | ... |
| **COMPRESS** | ~15% | ... |
| **CUT FROM VIDEO** | 0% | ... |
| **OFFLOAD (`companion_study_sheet.md`)** | — | ... |

## 3. Global Symbol & Color Lock (<= 4 Active Colors/Frame)
| Symbol | Color | Hex | Spoken As |
| :--- | :--- | :--- | :--- |

## 4. Seven-Act Scene Roadmap
| # | Scene ID | Act | Est. Min | Modality & Assets | Visual Metaphor | Formalism? | Pages |
|---:|---|---|---:|---|---|---|---|
```

---

## 4. `lint_storyboard.py` Rules (`L01`–`L10`) & SHA-256 DAG Nodes

Run: `uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/lint_storyboard.py" --workspace "<CHAPTER_DIR>" [--strict] [--json]`
- Exit codes: **`0`** pass (`0` errors, and `0` warnings under `--strict`), **`1`** lint failure, **`2`** file missing/unparseable.
- Report written atomically to `02_pedagogy/storyboard_lint_report.json` (`{passed, error_count, warning_count, metrics, findings}`).

| Rule | Enforced Invariant |
|---|---|
| `L01` | Valid `DirectorStoryboard` schema, contiguous `scene_index`, unique IDs, exact `audio_manifest_ref`, non-dangling `source_grounding` refs against `chapter_knowledge.json` |
| `L02` | Overall WPM `165–185` warn / `150–200` error; active WPM `185–200` warn / `165–220` error; silence ratio `10–15%` (`10–18%` when `dense_math_mode: true`; `8–25%` error); `pause_and_ponder` beats require `visual_hold_s >= 3.0` |
| `L03` | Zero raw LaTeX, Unicode math, SSML, `<long pause>`, `[brackets]`, literal syntax prose in `spoken_text`; zero leaked `<tags>` in `caption_text` |
| `L04` | Zero condescending phrases (`obviously`, `clearly`, `trivially`, `simply memorize`, `as is easily seen`, etc.) |
| `L05` | `>= 150` spoken words per new technical term; first `150` words of `act1_hook` jargon-free |
| `L06` | Monotonic 7-act progression; zero Act-1 formalism/equations; first `introduces_formalism` arrives `>= 30%` runtime |
| `L07` | Goldilocks `tts_chunk_id` (`75–150` words, contiguous beats, uniform `style_cue`, `<= 90` total chunks, trailing `?` hold guard) |
| `L08` | Strict 1:1 parity between `<anchor id="..."/>` in `spoken_text` and `anchor:...` in `visual_events[]`; valid `asset_refs`, `target_asset`, and `target_anchor` |
| `L09` | Canonical `_C` palette (`<= 4` `active_palette_keys` defined in `symbol_palette`), `bottom_caption_safe_zone == "RESERVED_EMPTY"`, `<= 25` words, `<= 3` equation lines, `redraw_first` policy compliance |
| `L10` | Every `display_latex[].latex` dry-runs cleanly via `tex2typst` + `typst.compile()` (when `math_engine == "typst"`) |

**SHA-256 DAG Nodes (`project.json`):** `N0 prep` -> `N1 ingestion` -> `N2 storyboard` -> `N3a tts_chunk_v1` (anchor-tag-invariant!) + `N3b audio_manifest` -> `N4 asset_spec` -> `N5 scene_render` -> `N6 assembly`. Editing one scene invalidates only that scene's downstream nodes.
