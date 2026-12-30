# 3Blue1Brown Pedagogical & Visual Style Specification (`style_spec_3b1b_v1`)

Load this reference during **Stage 2 (Pedagogical Direction & Storyboard)** and **Stage 5 (Scene Authoring)**. Every numeric threshold here is enforced deterministically by `scripts/lint_storyboard.py` (`L01`–`L10`) and `scripts/lecture_kit.py`.

---

## 1. Empirical Pacing, Silence & Cognitive Load Budget

```yaml
style_spec_3b1b_v1:
  narrator:
    persona: "single warm curious guide (viewer = student; no synthetic co-host)"
    language: "en-US"
    tts_model: "gemini-3.8-flash-tts"   # HttpOptions(api_version="v1beta")
  pacing:
    target_overall_wpm: [165, 185]      # warn outside [165, 185]; hard error outside [150, 200]
    target_active_wpm: [185, 200]       # warn outside [185, 200]; hard error outside [165, 220] (TTS QA: [125, 225])
    target_silence_ratio: [0.10, 0.15]  # dense_math_mode widens warn ceiling to [0.10, 0.18]; hard error outside [0.08, 0.25]
    pause_tiers_sec:
      comma_micro: 0.4                  # clause breath via <short pause> or natural punctuation
      beat_boundary: 0.8                # visual_hold_s after standard concept beat
      visual_reveal: 1.5                # visual_hold_s after major diagram/formula reveal
      pause_and_ponder: [3.0, 3.5]      # pause_and_ponder=true requires visual_hold_s >= 3.0 (enforced by L02)
  cognitive_load:
    min_words_per_new_term: 150         # total_words / count(new_technical_terms) >= 150
    jargon_free_opening_words: 150      # first 150w of act1_hook contain zero new_technical_terms
    formalism_min_arrival_pct: 0.30     # first introduces_formalism=true scene starts >= 30% runtime
    act1_equations_allowed: 0           # zero display_latex in act1_hook
    tts_chunk_word_window: [75, 150]    # Goldilocks chunking (<= 90 total chunks to beat Tier-1 100 RPD cap)
    max_display_words_per_frame: 25
    max_active_equation_lines: 3
    max_active_semantic_colors: 4
```

### Adaptive Runtime Formula & Five-Bucket Content Triage

Compute core conceptual pillars (`is_core_pillar == true` in `chapter_knowledge.json` `concept_dag`):
- **1–2 pillars:** `10–16 min` single video (`5–7` scenes)
- **3–5 pillars:** `20–30 min` single video (`8–12` scenes, e.g. ~20.5 min / 10 scenes for a dense engineering chapter)
- **6+ pillars:** propose a **multi-part series** at HITL CP-1

Allocate runtime strictly via the **5-Bucket Content Triage**:
1. **AMPLIFY (~60%):** Motivating hook/puzzle, core visual proof/mechanism, explicit misconception confrontation, persistent running example.
2. **KEEP & VISUALIZE (~25%):** Core definitions *after* intuition lands, flagship formula/workflow, decisive edge cases.
3. **COMPRESS (~15%):** Secondary variants, brief conceptual bridges, inline prerequisite recaps.
4. **CUT FROM VIDEO (0%):** Textbook boilerplate, repetitive plug-and-chug algebra, tangential historical footnotes.
5. **OFFLOAD (`05_output/companion_study_sheet.md`):** Full multi-page code listings with docstrings, dense reference lookup tables, worked exercises with video timestamps.

---

## 2. Seven-Act Textbook Inversion

Textbooks present `Definition -> Theorem -> Proof -> Example`. Lectures invert that order completely and must maintain **strictly monotonic act progression** (`ACT_ORDER` in `schemas.py`):

| Order | `ActName` Enum | Typical Share | Pedagogical Job | Formalism Allowed? |
|---:|---|---:|---|---|
| 1 | `act1_hook` | 6–10% | Concrete puzzle, paradox, or broken real-world case (`>= 150` jargon-free words); introduces the **single persistent running example** | **Never** (`0` equations) |
| 2 | `act2_toy_sandbox` | 12–16% | Stripped-down concrete toy case where the viewer can compute/see the failure mode by hand | Optional informal numbers only |
| 3 | `act3_visual_discovery` | 18–22% | Geometric/structural mechanism built visually (unit square, swimlane loop, transformation) before naming it | Visual geometry first |
| 4 | `act4_formalism_reveal` | 16–20% | Formal equation/definition lands as an *inevitable compression* of what the viewer already saw (`>= 30%` runtime) | **Yes** (primary reveal) |
| 5 | `act5_scale_nuance` | 14–18% | Stress-test on skew, edge cases, multi-rater extensions, or code-to-formula bridge | Yes |
| 6 | `act6_caveats_misconceptions` | 10–14% | Confront classic practitioner traps head-on (Grover rule: never regress to the misconception after refuting it) | Yes |
| 7 | `act7_synthesis_callback` | 8–12% | Resolve the Act 1 running example end-to-end; zoom out to the reusable mental model | Summary only |

*(Full lectures [`is_vertical_slice: false`] must include at least `act1_hook`, `act2_toy_sandbox`, `act3_visual_discovery`, `act4_formalism_reveal`, and `act7_synthesis_callback`. Vertical slices [`is_vertical_slice: true`] may sample a strictly monotonic subset of acts.)*

---

## 3. Seven-Domain Translation Matrix

Map `ChapterKnowledge.domain` to primary visual metaphors and `VisualModality` (`manim`, `manim_card`, `manim_diagram`, `manim_chart`, `manim_figure_overlay`):

| `domain` | Signature Visual Metaphors | Primary Architecture B Modalities |
|---|---|---|
| `pure_math` | Moving grid/basis transforms, area/volume dissections, dynamic `SafeAxes` & `SafeNumberLine` sweeps, `morph_formula` derivations | `manim` (85%), `manim_chart` (15%) |
| `cs_ml_engineering` | Annotated trace cards, before/after rubric diffs, distilled `code_card` <-> `Formula` arrows, D2 TALA workflow swimlanes, metric heatmaps | `manim_card`, `manim_diagram`, `manim`, `manim_chart` |
| `physics_ee` | Vector/field lines, phase-space trajectories, conservation balances, circuit/signal block diagrams | `manim`, `manim_diagram`, `manim_chart` |
| `economics_finance` | Supply/demand equilibrium shifts, payoff matrices (`SafeMatrix`), game trees, empirical distribution CIs | `manim`, `manim_chart`, `manim_card` |
| `biology_chem` | Pathway swimlanes (D2), concentration kinetics curves, state-transition networks, comparative tables | `manim_diagram`, `manim_chart`, `manim` |
| `history_law_humanities` | Causal timelines, primary-source excerpt spotlight cards, multi-factor comparison cards, institutional flow diagrams | `manim_card`, `manim_diagram` |
| `mixed` | Blend domain metaphors consistently; lock one running example across all acts | Hybrid per scene |

---

## 4. Five Spoken-Math Rules, Vocal Tags & Anti-Misconception Discipline

Every beat carries **triple-track text** (`spoken_text`, `caption_text`, `display_latex`):

1. **Visual Deixis (`±0.25s` lock):** Pair deictic words (*"this numerator"*, *"that red loop"*) with explicit `<anchor id="..."/>` cues matched 1:1 to `visual_events[].trigger = "anchor:<id>"`.
2. **Inside-Out / Meaning-First Narration:** Speak what symbols *mean* before or alongside reading structure (*"observed agreement minus chance agreement, divided by the remaining headroom above chance"* — never *"backslash frac open paren P underscore o..."*).
3. **Phonetic Respellings & Glossary:** Write pure spoken English in `spoken_text` (e.g., `"P sub oh"`, `"kappa"`, `"ninety-five percent"`) and record domain acronyms/symbols in `pronunciation_glossary` and `custom_vocabulary` (for `gemini-transcribe-1`). Keep clean readable punctuation/symbols in `caption_text` (zero `<anchor/>` or vocal tags).
4. **Strict Tag Hygiene (`L03` & `tts_align.py`):**
   - **Allowed vocal tags (only 3 by default):** `<short pause>`, `<breath>`, `<chuckle>`.
   - **Hard bans in `spoken_text`:** `<long pause>` (always use `visual_hold_s`), raw LaTeX (`\frac`, `$x$`, `P_o`, `{}`), Unicode math symbols (`κ`, `∑`, `≤`, `→`, etc.), SSML (`<break>`, `<prosody>`), `[stage directions]`, and literal syntax prose (`"backslash"`, `"open paren"`, `"subscript"`).
   - **4 `style_cue` values (`STYLE_CUE_TO_GEMINI_STYLE`):**
     - `exposition` -> `"calm, clear, curious educational narration"`
     - `puzzle` -> `"engaged, conversational, lightly inquisitive"`
     - `wonder` -> `"warm, slightly slower, thoughtful wonder"`
     - `recap` -> `"steady, grounded, reassuring"`
5. **Anti-Condescension & Grover Anti-Misconception Rule (`L04`):**
   - **Banned words/phrases:** `"obviously"`, `"clearly"`, `"trivially"`, `"trivial"`, `"simply memorize"`, `"as is easily seen"`, `"it is easy to see"`, `"needless to say"`.
   - **Grover (2025) Misconception Rule:** Whenever a beat raises a tempting wrong intuition (e.g., *"90% raw agreement sounds great!"*), explicitly test and break it on screen, and **never** revert to loose phrasing that validates the misconception in later scenes.

---

## 5. Canonical `_C` Palette & Frame Geometry

Lock symbol-to-color bindings globally across chapters in `../book_memory.json` (`global_symbol_color_ledger`). Use at most **4 active semantic hues per frame** (`active_palette_keys <= 4`):

| Token (`_C.*`) | Hex | Canonical Role |
|---|---|---|
| `BLACK` / `CANVAS_BG` | `#000000` | Pure black Manim stage background |
| `DARK_INK` | `#010101` | **Mandatory** dark text ink inside bright `Typst` / `Formula` pills (prevents `Typst.init_colors()` white-flip bug) |
| `CARD_BG` | `#0D1117` | Primary dark HTML/D2 card surface |
| `CARD_BG_ELEVATED` | `#161B22` | Elevated sub-panel / pill surface |
| `CARD_BORDER` | `#30363D` | Subtle card border stroke |
| `BLUE` | `#58C4DD` | Primary concept / input / baseline |
| `YELLOW` | `#FFFF00` | Active spotlight / focal insight / key result |
| `TEAL` | `#5CD0B3` | Secondary structure / helper mechanism |
| `GREEN` | `#83C167` | Pass / agreement / positive gain / verified state |
| `RED` | `#FC6255` | Fail / contradiction / error / loop-back hazard |
| `ORANGE` | `#FF862F` | Caution / skew / threshold warning |
| `PURPLE` | `#9A72AC` | Meta-layer / abstraction / judge / synthesis |
| `WHITE` | `#FFFFFF` | Primary typography & crisp equations |
| `GREY_B` | `#BBBBBB` | Secondary labels / axes / muted metadata |
| `GREY_D` | `#444444` | Dividers / dimmed context / subtle guides |

- **Safe frame:** `x ∈ [-6.60, 6.60]`, `y ∈ [-2.85, 3.55]` (`SAFE_FRAME`).
- **Caption safe band:** `y ∈ [-4.00, -2.90]` (`BOTTOM_CAPTION_SAFE`, bottom 14%) — strictly `RESERVED_EMPTY`.
- **Legibility floor:** `>= 26pt` equivalent at 1080p (`fit_in_zone` min glyph height `0.22` Manim units).
