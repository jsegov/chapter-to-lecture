# Shared Pydantic v2 IR Schemas, CP-1 Outline & Storyboard Linter Contracts

Load this reference during **Stage 1 (Ingestion)** and **Stage 2 (Pedagogy & Storyboard)**. All models live in `skills/chapter-to-lecture/scripts/schemas.py` and inherit from `StrictModel` (`ConfigDict(extra="forbid", validate_assignment=True)`) — **unknown keys fail validation immediately**.

---

## 1. CLI Validator & Locked Regex Patterns

Validate any JSON artifact on disk via:
```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/schemas.py" validate <kind> <path> [--json]
```
Supported `<kind>` values (`12` total):
`project` | `book_memory` | `prep_report` | `chapter_knowledge` | `storyboard` | `audio_manifest` | `anchors` | `actual_beat_offsets` | `render_meta` | `visual_bible` | `video_overlays` | `sfx_events`.

### Locked Identifier & Value Regexes (`schemas.py`)
| Type / Field | Exact Regex | Example |
|---|---|---|
| `Sha256Str` | `^sha256:[0-9a-f]{64}$` | `sha256:9f86d081884c...` |
| `SlugStr` (`book_id`, `chapter_id`, `lesson_id`) | `^[a-z0-9][a-z0-9_-]{1,63}$` | `ch04_collaborative_eval` |
| `SceneIdStr` (`scene_id`) | `^scene_[0-9]{2}_[a-z0-9_]+$` | `scene_01_team_eval_and_duplex` |
| `HexColorStr` | `^#[0-9A-Fa-f]{6}$` | `#93D2EC` |
| `beat_id` | `^s[0-9]{2}_b[0-9]{2}$` | `s01_b01` |
| `tts_chunk_id` | `^s[0-9]{2}_chunk_[0-9]{2}$` | `s01_chunk_01` |
| `asset_id` | `^[a-z0-9][a-z0-9_-]{1,48}$` | `duplex_case_card` |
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
Lives at `./lectures/<book_id>/book_memory.json`. Carries `theme_id: ThemeId | None = None` (resolving via `ctl_tokens.resolve_theme_id()` to `"warm_chalkboard"` if omitted), `voice_config_ref` (canonical `"voice_config.json"` at `<BOOK_DIR>/voice_config.json`, with backwards-compatible fallback for legacy chapter-nested refs), `visual_bible_ref: str | None = None` (canonical `"visual_bible.json"` at `<BOOK_DIR>/visual_bible.json`), `learner_profile` (`preferred_runtime_band_min` defaults to `(18, 26)`), `global_symbol_color_ledger` (`{symbol: {hex, color_name, meaning, spoken_as, first_chapter}}`), `notation_collisions[]`, `world_bible` (`WorldBibleRegistry`), and `completed_chapters[]`.

### 2.3 `02_pedagogy/director_storyboard.json` (`DirectorStoryboard`) & V5/V6 Schema Extensions
Key strict invariants:
- **`ProjectConfig` V4–V6 fields (`project.json`):** `theme_id: ThemeId | None = None` (`"warm_chalkboard"` | `"engineering_vellum"` | `"editorial_broadsheet"`, default `"warm_chalkboard"`), `visual_tier: "editorial_standard" | "deterministic_pro"` (default `"editorial_standard"`), `enable_ambient_canvas: bool = True`, `enable_bloom: bool = False` *(Bloom permanently OFF in V6 post-production)*, `enable_sfx: bool = True`, `scene_edge_fade_s: float = 0.25` (`[0.0, 1.0]`), `web_scene_workers: int = 4` (`[1, 8]`), and `enable_web_gate_c: bool = True`.
- **Closed V5/V6 Literals & Expanded Enums:**
  - `ThemeId` / `AestheticPreset`: `"warm_chalkboard" | "engineering_vellum" | "editorial_broadsheet"` (`DEFAULT_THEME_ID = "warm_chalkboard"`). Removed legacy dark-void presets raise `ObsidianThemeRemovedError` / Pydantic `ValidationError` immediately.
  - `VisualBiblePlateId` (`PLATE_ORDER`): `("ref_world_campus", "ref_metaphor_object", "ref_human_cast", "ref_backdrop_texture")`.
  - `VisualModality`: `"web_scene"` alongside `"manim"`, `"manim_card"`, `"manim_diagram"`, `"manim_chart"`, `"manim_figure_overlay"`, `"manim_editorial"`, `"manim_motion"`.
  - `AssetProducer`: `"html_card" | "d2_diagram" | "mpl_chart" | "editorial_plate" | "icon_emblem" | "html_motion" | "omni_video" | "normal_relight"`.
  - `HtmlMotionTemplate`: `"act_stinger" | "animated_code_diff" | "act_stinger_v2" | "world_3d_orbit" | "data_morph_katex" | "terminal_notebook_replay" | "trace_stream_panel" | "eval_harness_replay" | "sim_playground_canvas" | "world_map_flyin" | "normal_relight_stage"`.
  - `ShotType`: `"FULL_BLEED_DIORAMA" | "PARALLAX_PUSH" | "RACK_FOCUS_DETAIL" | "CONCRETE_TO_SYMBOL_MORPH" | "LIVE_PARAM_EXPLORER" | "KINETIC_TYPO_BEAT" | "THREE_D_ORBIT" | "SPLIT_STAGE_COMPARE"`.
  - `TransitionIn`: `"carry_morph" | "spatial_pan" | "dolly_through" | "match_cut" | "rack_handoff" | "beat_cut" | "fade_clear"`.
  - `CameraMove`: `"static" | "micro_drift" | "dolly_push" | "dolly_pull" | "lateral_pan" | "parallax_push" | "orbit_3d"`.
  - `HudHeaderMode`: `"shown" | "auto_hide" | "hidden"`.
  - `SceneEngine`: `"manim" | "web"`.
  - `WebSceneArchetype`: `"world_3d_orbit" | "data_morph_katex" | "terminal_notebook_replay" | "trace_stream_panel" | "act_stinger_v2" | "eval_harness_replay" | "sim_playground_canvas" | "world_map_flyin" | "normal_relight_stage" | "custom"`.
  - `OmniFallbackTransition`: `"chalk_sweep" | "ink_wipe" | "paper_dissolve"`.
  - `WordCueSpec`: `{word: str, occurrence: int = 1, action: str, offset_s: float = 0.0 (-1.0..2.0)}`.
- **V5 `BeatVisualTrack` extensions:** Motion fields `shot_type: ShotType | None`, `transition_in: TransitionIn | None`, `camera_move: CameraMove | None`, `carry_objects: list[str]`, `hud_header_mode: HudHeaderMode | None`, `word_cues: list[WordCueSpec]`; plus `experiment_ref: str | None`, `world_state_ref: str | None`, `short_clip_eligible: bool = False`, `explorable_widget: str | None`.
- **V5 `StoryboardScene` extensions:** `scene_engine: SceneEngine = "manim"`, `web_scene_template: WebSceneArchetype | str | None = None`, `web_scene_spec: dict[str, Any] | None = None`, plus scene-level `experiment_ref`, `world_state_ref`, `short_clip_eligible`, `explorable_widget`.
- **V5 `SceneManifestEntry` & `TelemetrySummary` (`project.json`):** `SceneManifestEntry.scene_engine: SceneEngine = "manim"` (`code_path` accepts `"04_scenes/<scene_id>/scene.py"` or `"04_scenes/<scene_id>/scene.html"`). `TelemetrySummary` adds `nb3_thought_tokens: int = 0`, `decision_qa_calls: int = 0`, `helium_qa_calls: int = 0`, `genmedia_actual_usd: float | None = None`.
- `scenes[].scene_index` must be contiguous `1..N`; `audio_manifest_ref` must equal `"03_audio/<scene_id>_audio_manifest.json"`.
- `ACT_ORDER` starts with optional `"act0_stage_setting"` followed by `"act1_hook"`..`"act7_synthesis_callback"` (`OPENING_ACTS = {"act0_stage_setting", "act1_hook"}`). Both opening acts ban `introduces_formalism: true` and `display_latex`, and cap `new_technical_terms` at `<= 2` plain-English framing terms in the first 150 spoken words.
- `omitted_topics: list[OmittedTopic]` records strictly internal planning metadata for out-of-scope source material omitted silently from the lecture (`topic`, `source_blocks`, `source_pages >= 1`, `reason` in `routine_code_or_drill | sop_or_checklist | algebraic_proof_plumbing | secondary_sidebar_or_caveat | redundant_example_or_table | out_of_scope_tangent`). Items recorded here must NEVER be mentioned, teased, or signposted in narration or visuals.
- `pacing_profile` defaults: `target_overall_wpm_range: [165, 185]`, `target_active_wpm_range: [175, 205]` (planned speech-span WPM), `target_silence_ratio_range: [0.08, 0.14]`, `tts_chunk_word_range: [75, 150]`.
- `beats[].audio_track.visual_hold_s` in `[0.0, 12.5]`: `pause_and_ponder: true` requires `>= 3.0s`; non-ponder beats cap at `<= 2.0s` (`> 3.0s` error), with `>= 50%` of beats `<= 1.2s` in full lectures. Split Goldilocks `75–150w` `tts_chunk_id` windows across **2–4 snappy beats** (warn on monolithic single-beat chunks `> 95w`).
- `beats[].visual_track.layout_zones.bottom_caption_safe_zone` must equal `"RESERVED_EMPTY"`; `on_screen_text_max_words <= 25` (non-card text), `active_equation_lines <= 3`, `active_palette_keys <= 4`. HTML cards cap at `<= 75` rendered words (`> 100` error), two-tier speech-vs-card content overlap (`<= 45%` dense `> 65w` / `<= 65%` slim `<= 65w`), `manim_card <= 40%` runtime (`> 55%` error), and `<= 2` consecutive card scenes. Optional muted bottom-right `spec.source_citation` is auto-excluded from `L09` word/overlap counts and `L11b`/`L11d`/`L11e`/`L11f` leak checks.
- Every `<anchor id="foo"/>` in `spoken_text` must appear 1:1 as `trigger: "anchor:foo"` in `visual_events[]` (and vice versa).

```json
{
  "schema_version": "1.0",
  "book_id": "evals_for_ai_engineers",
  "chapter_id": "ch04_collaborative_eval_v6",
  "lesson_id": "ch04_stage_setting_v6",
  "title": "How Engineering Teams Agree on AI Quality",
  "running_example": "Real-estate investor duplex pitch scored by three domain reviewers on Client Persona Match",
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
    "P_o": { "hex": "#8DD4A0", "color_name": "GREEN", "meaning": "Observed agreement", "spoken_as": "P sub oh" },
    "P_e": { "hex": "#93D2EC", "color_name": "BLUE", "meaning": "Chance agreement", "spoken_as": "P sub e" },
    "kappa": { "hex": "#F2CF6D", "color_name": "YELLOW", "meaning": "Cohen's kappa", "spoken_as": "kappa" }
  },
  "pronunciation_glossary": { "kappa": "KAP-uh", "P_o": "P sub oh", "P_e": "P sub e" },
  "custom_vocabulary": ["kappa", "Cohen", "rubric", "annotator", "duplex"],
  "omitted_topics": [
    {
      "topic": "Python collections.Counter implementation boilerplate for cohens_kappa",
      "source_blocks": ["blk_001"],
      "source_pages": [63, 64],
      "reason": "routine_code_or_drill"
    }
  ],
  "scenes": [
    {
      "scene_id": "scene_01_team_eval_and_duplex",
      "scene_index": 1,
      "act": "act0_stage_setting",
      "title": "Why Teams Clash on AI Quality",
      "chapter_marker_label": "1. Why Teams Clash on AI Quality",
      "music_mood": "curiosity",
      "visual_modality": "manim_card",
      "estimated_duration_sec": 53.2,
      "introduces_formalism": false,
      "new_technical_terms": ["criteria drift"],
      "active_palette_keys": ["P_o", "P_e", "kappa"],
      "source_grounding": { "blocks": ["blk_001"], "figures": [], "equations": [], "source_pages": [55, 67] },
      "canvas_entry_state": "Clean #19231F warm chalkboard stage with native Manim solo-to-team evaluation network",
      "canvas_exit_state": "Slim Investor Duplex card spotlighted on Reviewer B disagreement",
      "assets": [
        {
          "asset_id": "duplex_case_card",
          "producer": "html_card",
          "template": "trace_review_card",
          "spec": {
            "title": "Investor Duplex Pitch — Client Persona Match",
            "subtitle": "Investor Client · 3-Bed/2-Bath Duplex",
            "badge": "2–1 Split",
            "turns": [
              {
                "role": "assistant",
                "label": "AI Assistant",
                "text": "Duplex near transit: $2,400/mo rent, popular with families, big backyard.",
                "anchor_id": "criterion_hdr"
              }
            ],
            "annotators": [
              { "name": "A", "verdict": "PASS", "rationale": "Accurate rent math", "anchor_id": "ann_a" },
              { "name": "B", "verdict": "FAIL", "rationale": "Family pitch, wrong buyer", "anchor_id": "ann_b" },
              { "name": "C", "verdict": "PASS", "rationale": "Solid cash flow", "anchor_id": "ann_c" }
            ],
            "source_citation": "Shankar & Husain, Evals for AI Engineers, p. 67 · Trace #23"
          },
          "expected_anchors": ["criterion_hdr", "ann_a", "ann_b", "ann_c"],
          "expected_routes": [],
          "width_px": 1200,
          "dpr": 3
        }
      ],
      "audio_manifest_ref": "03_audio/scene_01_team_eval_and_duplex_audio_manifest.json",
      "beats": [
        {
          "beat_id": "s01_b01",
          "tts_chunk_id": "s01_chunk_01",
          "pedagogical_intent": "Open cold on solo-to-team AI evaluation stakes and name criteria drift",
          "audio_track": {
            "spoken_text": "Evaluating an AI product feels fast when it's just you inside one notebook. <short pause> The moment an engineering team starts grading outputs together, hidden criteria drift quietly breaks everything. <breath> Even sharp domain experts read the exact same model reply and walk away with completely opposite verdicts on whether it passes.",
            "caption_text": "Evaluating an AI product feels fast when it's just you inside one notebook. The moment an engineering team starts grading outputs together, hidden criteria drift quietly breaks everything. Even sharp domain experts read the exact same model reply and walk away with completely opposite verdicts on whether it passes.",
            "style_cue": "puzzle",
            "visual_hold_s": 0.8,
            "pause_and_ponder": false,
            "estimated_speech_sec": 16.0
          },
          "visual_track": {
            "layout_zones": { "main_stage": "Native Manim solo-to-team evaluation network", "bottom_caption_safe_zone": "RESERVED_EMPTY" },
            "on_screen_text_max_words": 12,
            "active_equation_lines": 0,
            "display_latex": [],
            "asset_refs": [],
            "visual_events": [
              { "trigger": "beat_start", "action": "Animate Manim solo-to-team reviewer node diagram from 0:00" }
            ]
          }
        },
        {
          "beat_id": "s01_b02",
          "tts_chunk_id": "s01_chunk_01",
          "pedagogical_intent": "Deliver Winston Empowerment Promise, 3-question roadmap, and introduce the Investor Duplex cold",
          "audio_track": {
            "spoken_text": "Over the next twenty minutes, you'll see why raw percent agreement misleads teams, how Cohen's kappa exposes chance luck, and how to realign broken rubrics fast. <anchor id=\"show_card\"/> Let's make this concrete right now. Picture a property investor asking a real-estate assistant about buying a rental duplex, graded strictly on client persona fit.",
            "caption_text": "Over the next twenty minutes, you'll see why raw percent agreement misleads teams, how Cohen's kappa exposes chance luck, and how to realign broken rubrics fast. Let's make this concrete right now. Picture a property investor asking a real-estate assistant about buying a rental duplex, graded strictly on client persona fit.",
            "style_cue": "puzzle",
            "visual_hold_s": 1.2,
            "pause_and_ponder": false,
            "estimated_speech_sec": 16.0
          },
          "visual_track": {
            "layout_zones": { "main_stage": "duplex_case_card", "bottom_caption_safe_zone": "RESERVED_EMPTY" },
            "on_screen_text_max_words": 10,
            "active_equation_lines": 0,
            "display_latex": [],
            "asset_refs": ["duplex_case_card"],
            "visual_events": [
              { "trigger": "beat_start", "action": "Display 3-question Manim roadmap icons" },
              { "trigger": "anchor:show_card", "action": "FadeIn duplex_case_card and pulse criterion header", "target_asset": "duplex_case_card", "target_anchor": "criterion_hdr" }
            ]
          }
        },
        {
          "beat_id": "s01_b03",
          "tts_chunk_id": "s01_chunk_01",
          "pedagogical_intent": "Surface 2-to-1 split and pose pause-and-ponder question paid off immediately in the next scene",
          "audio_track": {
            "spoken_text": "Three experienced reviewers read that single listing summary and split two against one. Two graders stamped it solid because the monthly cash flow holds up. <anchor id=\"spot_b\"/> Yet Reviewer B caught a tone mismatch the others shrugged off. Before we peek at their notes, what happens if you just take majority vote?",
            "caption_text": "Three experienced reviewers read that single listing summary and split two against one. Two graders stamped it solid because the monthly cash flow holds up. Yet Reviewer B caught a tone mismatch the others shrugged off. Before we peek at their notes, what happens if you just take majority vote?",
            "style_cue": "puzzle",
            "visual_hold_s": 3.2,
            "pause_and_ponder": true,
            "estimated_speech_sec": 16.0
          },
          "visual_track": {
            "layout_zones": { "main_stage": "duplex_case_card", "bottom_caption_safe_zone": "RESERVED_EMPTY" },
            "on_screen_text_max_words": 8,
            "active_equation_lines": 0,
            "display_latex": [],
            "asset_refs": ["duplex_case_card"],
            "visual_events": [
              { "trigger": "anchor:spot_b", "action": "Spotlight Reviewer B FAIL badge on duplex_case_card", "target_asset": "duplex_case_card", "target_anchor": "ann_b" }
            ]
          }
        }
      ]
    }
  ]
}
```

### 2.4 Downstream Stage 3–6 Schemas & Artifacts (Read-Only Contracts)
- **`ThemeManifest` (`skills/chapter-to-lecture/assets/themes/*.json`):** `schema_version: "2.0"`, `theme_id: ThemeId`, `display_name`, `lineage`, `polarity: "dark_matte" | "light_paper"`, `compositing_mode: "chalk_key" | "multiply"`, `surfaces`, `accents`, `syntax`, `typography`, `baker` (`ThemeBakerProfile` incl. `black_floor_p05_bounds` for `dark_matte` or `white_point_normalize=True` + `ink_floor_p05_min` for `light_paper`), `postprod` (`enable_bloom: Literal[False]`, `allow_optical_bloom: Literal[False]`, `saturation_boost`, `edge_dip_hex`, `omni_fallback_transition`), `sub_engines` (`card_radius_px`, `code_polarity`, `d2_theme_id`, `d2_sketch`, `mpl_colormap_stops`, `threejs_*`, `relight_*`), `prompt_dna` (`plate_prompts` covering all 4 `PLATE_ORDER` keys + `cast_sheet_prompt`), `qa_rubric`, `thumbnail`, `recommended_music_profile`. Validated via `schemas.resolve_theme_manifest(...)` & `ctl_tokens.validate_theme_photometry(...)`.
- **`BookVisualBible` (`../visual_bible.json`):** `schema_version: "1.0"`, `book_id`, `aesthetic_preset: ThemeId = "warm_chalkboard"`, `theme_sha256: Sha256Str | None`, `palette_hex: dict[str, HexColorStr]`, `style_lock` (`VisualBibleStyleLock`), `reference_plates.{ref_world_campus, ref_metaphor_object, ref_human_cast, ref_backdrop_texture}` (`ReferencePlateRecord`, strictly matching `PLATE_ORDER`), `style_contact_sheet_path: "visual_bible/style_contact_sheet.png"`, `world_kit: WorldKitRecord | None` (`silhouette_sheet_path: "visual_bible/cast_poses_rgba.png"`), `approved: bool`, `model_id: "gemini-nano-banana-3"`, `created_at`, `updated_at`, `visual_bible_sha256`.
- **`SceneAudioManifest` (`03_audio/<scene_id>_audio_manifest.json`):** `fps: 30`, `sample_rate: 24000`, `total_frames`, `total_scene_duration_s`, `pacing_summary.{spoken_words, active_speech_s, silence_s, silence_ratio, overall_wpm, active_wpm}`, and `beats[]` (`beat_id`, `tts_chunk_id`, `audio_file`, `style_cue`, `chunk_audio_start_s`, `chunk_audio_end_s`, `chunk_rms_dbfs`, `timeline_start_s`, `speech_start_s`, `speech_end_s`, `visual_hold_s`, `pause_and_ponder`, `timeline_end_s`, `spoken_text`, `caption_text`, `cues: {cue_id: float}`, `words[]`, `caption_words[{text, start_s, end_s}]`).
- **`AssetAnchorsManifest` (`04_scenes/<scene_id>/assets/<asset_id>.anchors.json`):** `asset_id`, `producer`, `spec_hash`, `canvas_px.{width, height, dpr, physical_width, physical_height}`, `anchors.{key: {x, y, w, h}}`, `routes.{edge_id: [[u, v], ...]}`, `qa_checks.{overflow_x_px, overflow_y_px, missing_expected_anchors, missing_expected_routes}`, `layers: dict[str, str]` (`1..6` NB3 layers), `mp4_path: str | None`, `duration_s: float | None`, `frame_count: int | None`, `fallback_used: bool`, `cohesion_score: float | None`, `gate_b5_metrics: dict`.
- **`VideoOverlayManifest` (`04_scenes/<scene_id>/video_overlays.json`):** `schema_version: "1.0"`, `scene_id`, `fps` (`[1, 120]`, default `30`), `resolution: [1920, 1080]`, `overlays[{asset_id, mp4_path, start_frame, end_frame (> start_frame), rect_px: [x, y, w, h], corner_radius_px (default 18, `0` for FULL_BLEED pass-through), fade_in_frames (8), fade_out_frames (8), apply_saturation_grade (false), apply_book_lut (bool), strip_audio (true)}]`.
- **`SfxEventManifest` (`04_scenes/<scene_id>/sfx_events.json`):** `schema_version: "1.0"`, `scene_id`, `fps` (`[1, 120]`, default `30`), `events[{frame (>= 0), cue_name (whoosh_in|whoosh_out|tick_soft|pop_reveal|bloom_formula|chime_ponder|thud_alert|lock_click), volume_db (default 0.0, [-24.0, 6.0]), beat_id?: str}]` (emitted by both ManimCE `self.sfx(...)` and WebScene `window.__ctlCollectSfx()`).
- **`ActualBeatOffsets` (`04_scenes/<scene_id>/actual_beat_offsets.json`):** `scene_id`, `fps` (`15` draft / `30` final), `planned_total_s`, `actual_total_s`, `has_overrun`, `total_overrun_s`, `max_overrun_s`, `beats[{beat_id, planned_start_s, planned_end_s, actual_start_s, actual_end_s, overrun_s, cue_misses}]` (emitted by both ManimCE and WebScene `window.__ctlBeatOffsets()`).
- **`RenderMeta` (`04_scenes/<scene_id>/render_meta.json`):** `scene_id`, `quality` (`"draft_480p15"` | `"final_1080p30"`), `artifact_path`, `code_hash`, `render_input_hash`, `mp4_sha256`, `color_graded`, `saturation`, `stream_spec.{codec, profile, level: int, width, height, fps, pix_fmt, video_track_timescale, color_space, has_audio, duration_s, frame_count}`, `geometry_passed`, `geometry_error_count`, `has_timing_overrun`, `max_overrun_s`, `contact_sheet_paths`, `render_wall_s`.
- **Stage 6 Publish Pack (`05_output/youtube_publish_pack.md`):** Written atomically by `assemble.py` alongside `chapters.ffmetadata` (recorded at `assembly_report.json.youtube_publish_pack`) with 3 standalone YouTube title candidates, copy-paste description containing verified `00:00` `ReconciledTimeline` chapters (`>= 10s` validation), key concepts, source book/author attribution, Stage 6b placeholder markers (`<!-- CTL_SPEC3_DYNAMIC_THUMBNAILS_START -->`..`_END`, `<!-- CTL_SPEC3_EXPLORABLE_LINK -->`, `<!-- CTL_SPEC3_SHORTS_LINKS -->`), pinned Pause-&-Ponder comment draft, and upload checklist.

---

## 3. HITL Checkpoint CP-1 Outline Template (`02_pedagogy/lesson_outline.md`)

Present this exact structure at **CP-1** before compiling `director_storyboard.json` (following **CP-0.5** `$0` theme selection via `theme_picker_sheet.png`). **Do NOT present a narrator voice choice menu at CP-1** — `Whiteboard Peer Educator` is auto-locked per book.

```markdown
# Lecture Outline — <Standalone Subject Title>
> **HITL Checkpoint CP-1:** Review the Subject-First Title, Empowerment Promise, Essential Questions, runtime budget, Standalone Scope & Silent-Omission Triage, prerequisites, running example, locked V6 theme / Book Visual Bible, and scene roadmap below. Reply to approve or adjust before Stage 2b, TTS & scene generation begin.

- **Grounding Source (Internal Provenance):** <Book Title>, pp. <start>–<end> (<page_count> pages)
- **Empowerment Promise:** <1 sentence stating what a cold viewer will be able to diagnose or build after watching>
- **Essential Questions (3–4):** Q1 ... | Q2 ... | Q3 ...
- **Learner Profile:** <background_level> | <goal> (from `../book_memory.json`)
- **Narrator:** `Whiteboard Peer Educator` (auto-locked per book via `<BOOK_DIR>/voice_config.json`)
- **V6 Theme & Visual Tier:** `<warm_chalkboard|engineering_vellum|editorial_broadsheet>` (locked at CP-0.5 via `theme_picker_sheet.png`) | `<editorial_standard (4-plate ref sheet approved at CP-1) | deterministic_pro ($0)>`
- **Adaptive Format & Runtime:** <Single Video (18–26 min, 6–9 scenes) | 2-Part Series> (<K> core pillars)
- **Pacing Budget:** ~<W> words | 165–185 overall WPM (175–205 planned speech WPM) | 8–14% silence | ~<C> multi-beat TTS chunks (<= 90 RPD)
- **Persistent Running Example:** <Single cold human scenario threaded Act 0/1 -> Act 7 (zero spoken internal IDs; optional muted HTML `.card-citation` / `source_citation` ONLY; zero spoken book/author shoutouts or `"Further Reading"` end cards — credit books in `youtube_publish_pack.md`)>
- **Visual Mix & Motion Budget:** ManimCE + co-equal `WebScene` | `SPLIT_STAGE_COMPARE <= 20%` | `carry_morph >= 40%` | `manim_card <= 40%` runtime | `<= 2` consecutive card scenes | `<= 75w`/card (`source_citation` excluded) | `redraw_first` policy

## 1. Prerequisite Audit (`[x]` = included)
- [x] **<Prereq>** (`RECAP_INLINE`, ~35s) — *<Why needed; taught cold in context>*

## 2. Standalone Coverage & Silent-Omission Triage (Closure Principle)
| Concept / Topic | Concept Scope | Budget / Treatment | Source Blocks & Pages |
| :--- | :--- | :--- | :--- |
| <Load-bearing core pillar> | **Core** *(Tier 1 — 4-Beat Causal Link)* | 2.5–5.0 min | `blk_001` (pp. 60–62) |
| <Neighbor tool / boundary> | **Fence Extension** *(Tier 2 — Complete Intuition)* | 45–90s solving 1 felt crack | `blk_008` (pp. 64–65) |
| <Routine code / checklist / trivia> | **Omit Silently** *(Tier 3 -> `omitted_topics[]`)* | 0s (`0` mentions in video) | `blk_009` (pp. 63–64) |

## 3. Global Symbol & Color Lock (<= 4 Active Colors/Frame, Active V6 Theme)
| Symbol | Role / Color | Hex | Spoken As |
| :--- | :--- | :--- | :--- |

## 4. Subject-First Stage-Setting & Seven-Act Scene Roadmap (`act0_stage_setting` -> `act7_synthesis_callback`)
| # | Scene ID | Engine | Act | Est. Min | Modality & Assets | Card Words | Visual Metaphor & Causal Bridge | Formalism? | Pages |
|---:|---|---|---|---:|---|---:|---|---|---|
```

---

## 4. `lint_storyboard.py` Rules (`L01`–`L17`) & SHA-256 DAG Nodes

Run: `uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/lint_storyboard.py" --workspace "<CHAPTER_DIR>" [--v5] [--strict] [--json]`
- **V5 Mode Activation:** Passing `--v5` OR declaring any V5 motion field (`shot_type`/`transition_in`/`camera_move`) on any beat OR setting `scene_engine == "web"` on any scene activates V5 severity (`L12` `ERROR`, plus `L13`–`L15`). Legacy V1–V4 storyboards (all V5 fields `None`) retain warning-only `L12` for 100% backward compatibility.
- Exit codes: **`0`** pass (`0` errors, and `0` warnings under `--strict`), **`1`** lint failure, **`2`** file missing/unparseable.
- Report written atomically to `02_pedagogy/storyboard_lint_report.json` (`{passed, error_count, warning_count, metrics, findings}`).

| Rule | Enforced Invariant (V3 / V4 / V5 / V6) |
|---|---|
| `L01` | Valid `DirectorStoryboard` schema (`extra="forbid"`), contiguous `scene_index`, unique IDs, exact `audio_manifest_ref`, valid `source_grounding` & silent internal `omitted_topics[]` block/page refs against `chapter_knowledge.json` (`ERROR`); logs `block_coverage_ratio` & `omitted_topic_count` as informational telemetry |
| `L02` | Overall WPM `165–185` warn / `150–200` error (`150–180` / `135–200` dense math); planned speech WPM `175–205` warn / `160–225` error (`160–200` / `145–225` dense math); per-beat WPM `[130, 210]` warn / `[110, 240]` error (`>= 15w` beats); silence ratio `8–14%` (`8–16%` dense math) warn / `6–20%` error; `pause_and_ponder=true` requires `visual_hold_s >= 3.0` (`ERROR`); non-ponder `visual_hold_s > 2.0s` warn / `> 3.0s` error; full-lecture pause variety `>= 50%` beats `<= 1.2s` warn |
| `L03` | Zero raw LaTeX, Unicode math, SSML, `<long pause>`, `[brackets]`, literal syntax prose in `spoken_text`; zero leaked `<tags>` in `caption_text` (`ERROR`); full lectures (`>= 1,000w`) warn if allowlisted vocal tags (`<short pause>`/`<breath>`/`<chuckle>`) `== 0` or `> 6.0/100w` |
| `L04` | Zero condescending phrases (`obviously`, `clearly`, `trivially`, `simply memorize`, `as is easily seen`, etc. `ERROR`); full lectures (`>= 1,000w`) warn on contractions `< 0.5/100w` (possessives excluded), avg sentence `> 19.0w`, or direct `?` cadence `< 1.0` per 4 min |
| `L05` | `>= 150` spoken words/new term warn (`< 130` error); opening acts (`act0_stage_setting`, `act1_hook`) allow `<= 2` plain-English framing terms within the first `150` spoken words (`> 2` error) |
| `L06` | Monotonic `ACT_ORDER` (`act0_stage_setting` optional through `act7_synthesis_callback`); zero formalism/equations in both `act0_stage_setting` and `act1_hook`; first `introduces_formalism` arrives `>= 30%` runtime (slice: `>= scene_index 2`); full lectures require at least one opening act (`act0|act1`) plus `act2`, `act3`, `act4`, `act7` |
| `L07` | Goldilocks `tts_chunk_id` (`75–150` words warn / `[45, 175]` error, contiguous beats, uniform `style_cue`, `<= 65` warn / `<= 90` error total chunks, trailing `?` `< 1.5s` hold warn, and monolithic single-beat chunk `> 95w` warn to encourage 2–4 snappy beats/chunk) |
| `L08` | Strict 1:1 parity between `<anchor id="..."/>` in `spoken_text` and `anchor:...` in `visual_events[]`; valid `asset_refs`, `target_asset`, and `target_anchor` |
| `L09` | Active-theme `_C` palette (`<= 4` `active_palette_keys` defined in `symbol_palette`; hard-bans removed legacy dark-void & legacy neon hexes as `ERROR`), `bottom_caption_safe_zone == "RESERVED_EMPTY"`, `<= 25` non-card words, `<= 3` equation lines, `redraw_first`, HTML card rendered words `> 75w` warn / `> 100w` error (muted `spec.source_citation` excluded), two-tier speech-vs-card content overlap warn (`> 45%` dense `> 65w` / `> 65%` slim `<= 65w`, `>= 12` content tokens; `source_citation` excluded), `manim_card` runtime `> 40%` warn / `> 55%` error (full lecture `>= 3` scenes), and consecutive `manim_card` scenes `> 2` error |
| `L10` | Every `display_latex[].latex` dry-runs cleanly via `tex2typst` + `typst.compile()` (when `math_engine == "typst"`) |
| `L11` | **Standalone YouTube Self-Containment Gate (`standalone_leak_count`):** Scans narration, cards, `html_motion` (`title`, `act_label`, `subtitle`, `before_badge`, `after_badge`, `before_text`, `after_text`), and `editorial_plate`/`icon_emblem` `fallback_card.{title,subtitle}`. `L11a` bans companion-handout / cheat-sheet mentions everywhere including `source_citation` & final beat (`ERROR`); `L11b` bans page-number homework, spoken book/author shoutouts/plugs, and `"Further Reading"` callouts across **ALL beats including the final beat** (`ERROR`; credit books/authors in `youtube_publish_pack.md` & muted HTML `.card-citation` footers ONLY); `L11c` bans chapter-index framing everywhere (`ERROR`); `L11d` bans book-internal figure/table/section/listing numbering outside `source_citation` (`ERROR`); `L11e` bans book-pointer/page/chapter and `"Further Reading"` visual banners/headers/end cards everywhere (`ERROR`); `L11f` warns on unexplained internal trace/exercise IDs outside `source_citation` (`WARNING`); `L11g` warns on unclosed sibling crowding (`>= 3` new terms with `< 100w/term` or `< 40s/term`, `WARNING`) |
| `L12` | **Visual-Cadence & V5 Shot/Camera Rhythm (`ERROR` in V5 mode; `WARNING` in legacy V4):** Keeps `L12a`/`L12b`/`L12c`; in V5 mode tightens `L12b` single-asset static freeze from `> 45.0s` to **`> 20.0s`** (`< 2` anchors/layer reveals), requires scenes with `>= 4` beats to use `>= 3` distinct `shot_type`s and `>= 2` non-`static` `camera_move`s, and requires every `editorial_plate` asset to appear in at least one `PARALLAX_PUSH` or `RACK_FOCUS_DETAIL` beat |
| `L13` | **Transition Continuity & Object Permanence (V5 `ERROR`):** Across intra-scene beats (`b02..bN`), requires `carry_morph` share **`>= 40%`**, `fade_clear` share **`<= 20%`**, zero consecutive `fade_clear` beats, and non-empty `carry_objects[]` on every `carry_morph` / `spatial_pan` / `rack_handoff` beat referencing an ID introduced in beat `i-1` |
| `L14` | **Anti-Slide-Deck Composition Cap (V5 `ERROR`):** Hard-caps `SPLIT_STAGE_COMPARE` to **`<= 20%`** of beats per scene, bans `>= 2` consecutive `SPLIT_STAGE_COMPARE` beats, and enforces **`<= 2` boxed assets/containers per beat** (single explicit synthesis-grid exception allowed on `act7_synthesis_callback`) |
| `L15` | **Concrete-Before-Abstraction (V5 `WARNING`, `ERROR` under `--strict`):** Tracks seen `eq_id`s across the storyboard; **ONLY on the first appearance of a primary `eq_id` formula** (`display_latex` item with non-null `eq_id` unseen in prior beats), requires `shot_type in ("CONCRETE_TO_SYMBOL_MORPH", "LIVE_PARAM_EXPLORER")` OR immediately following a concrete visual beat sharing `carry_objects[]`. Explicitly exempts algebraic rewrites (repeated `eq_id`), formula callbacks, and `act7_synthesis_callback` recaps |
| `L16` | **Computed-Truth & Omni Audio Hygiene (`L16a`–`L16d`):** Verifies frozen `ExperimentArtifact` SHA-256 + `sanity_assertions` + simulated-rater disclosure (`L16a`), caps demo beats `<= 35.0%` (`L16b`), bans orphaned `experiment_ref` (`L16c`), and bans narration overlap with `omni_video` `strip_audio: false` (`L16d`) |
| `L17` | **Concept-Named Deixis Guard (`WARNING` only, `deixis_warning_count`):** Flags bare color/position pointers lacking a domain concept noun within `±6` words for accessibility |

**SHA-256 DAG Nodes (`project.json`) & Theme-Reactive Cache Integrity:**
`N0 prep` -> `N1 ingestion` -> `N2 storyboard` (`+ experiments_bundle_sha256` when Stage 2b active) -> `N3a tts_chunk_v1` (anchor-tag-invariant!) + `N3b audio_manifest` -> `N3c asset_spec` (`+ theme_sha256, visual_bible_sha256, saturation_boost, tokens_sha256, vendor_sha256, data_ref_sha256`) -> `N4 scene_render` (`+ theme_sha256, enable_ambient_canvas, enable_bloom, scene_edge_fade_s, video_overlays_sha256, book_lut_sha256, experiment_refs_sha256`; `+ scene_engine="web", web_kit_sha256, tokens_sha256, data_payload_sha256` when `scene_engine == "web"`) -> `N5 assembly` (`+ sfx_events_hashes, enable_sfx`). Switching `--theme` cleanly invalidates visual assets & renders via `theme_sha256` while preserving Stage 3 TTS chunks (`$0` re-synthesis)!
