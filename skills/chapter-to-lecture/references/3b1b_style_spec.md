# 3Blue1Brown Pedagogical & Visual Style Specification (`style_spec_3b1b_v3`)

Load this reference during **Stage 2 (Pedagogical Direction & Storyboard)** and **Stage 5 (Scene Authoring)**. Every numeric threshold here is enforced deterministically by `scripts/lint_storyboard.py` (`L01`–`L12`), `scripts/tts_align.py` (Gate C), and `scripts/lecture_kit.py`. For V4 `editorial_standard` GenMedia, `CinemaKit` v2, and micro-SFX details, pair with [`references/visual_craft_and_genmedia.md`](./visual_craft_and_genmedia.md).

---

## 1. Empirical Pacing, Silence & Cognitive Load Budget

```yaml
style_spec_3b1b_v3:
  narrator:
    default_voice: "Whiteboard Peer Educator (whiteboard-peer Voice Design preset; offline fallback: Sadaltager)"
    persona: "dyadic peer professor at a whiteboard ('you and I', viewer = smart collaborator; no synthetic co-host)"
    language: "en-US"
    tts_model: "gemini-3.8-flash-tts"   # HttpOptions(api_version="v1beta")
  pacing:
    target_overall_wpm: [165, 185]      # warn outside [165, 185] ([150, 180] dense math); error outside [150, 200] ([135, 200] dense math)
    target_active_wpm: [175, 205]       # planned speech-span WPM; warn outside [175, 205] ([160, 200] dense); error outside [160, 225] ([145, 225] dense)
                                        # Stage 3 Audio QA: chunk_wpm [135, 225] (125 dense), active_wpm [150, 255] (140 dense; excludes >160ms pauses)
    per_beat_speech_wpm: [130, 210]     # beats >= 15w; hard error outside [110, 240]
    target_silence_ratio: [0.08, 0.14]  # dense_math_mode widens warn ceiling to [0.08, 0.16]; hard error outside [0.06, 0.20]
    non_ponder_visual_hold_max_sec: 2.0 # warn > 2.0s; hard error > 3.0s
    short_hold_beat_min_ratio: 0.50     # >= 50% of beats <= 1.2s in full lectures
    pause_tiers_sec:
      comma_micro: 0.4                  # clause breath via <short pause> or natural punctuation
      beat_boundary: [0.6, 1.0]         # snappy visual_hold_s after standard concept beat
      visual_reveal: [1.2, 2.0]         # visual_hold_s after major diagram/formula reveal (cap <= 2.0s)
      pause_and_ponder: [3.0, 4.0]      # pause_and_ponder=true requires visual_hold_s >= 3.0 (cognitive joints only)
  cognitive_load:
    min_words_per_new_term: 150         # warn < 150; hard error < 130
    opening_framing_terms_max: 2        # <= 2 plain-English framing terms across opening acts within first 150w (> 2 error)
    opening_equations_allowed: 0        # zero display_latex & introduces_formalism=false in act0_stage_setting & act1_hook
    formalism_min_arrival_pct: 0.30     # first introduces_formalism=true scene starts >= 30% runtime (vertical slice: >= scene_index 2)
    tts_chunk_word_window: [75, 150]    # Goldilocks chunking (error outside [45, 175]; <= 65 warn / <= 90 error total chunks)
    beats_per_chunk_target: [2, 4]      # 2-4 snappy beats (30-65w each) sharing one tts_chunk_id
    monolithic_single_beat_warn_words: 95
    max_display_words_per_frame: 25     # non-card Manim display text
    max_html_card_words: 75             # warn > 75 rendered words; hard error > 100 (muted spec.source_citation excluded)
    max_card_speech_overlap:            # two-tier L09 content-token overlap (cards >= 12 content tokens; source_citation excluded)
      dense_gt_65w: 0.45                # warn > 45% when card rendered words > 65
      slim_le_65w: 0.65                 # warn > 65% when card rendered words <= 65
    max_manim_card_runtime_share: 0.40  # warn > 40%; hard error > 55% (full lectures >= 3 scenes)
    max_consecutive_card_scenes: 2      # hard error > 2 consecutive manim_card scenes
    max_consecutive_multi_column_cards: 1  # L12 visual cadence warning (> 1 consecutive multi-box/column beat)
    max_active_equation_lines: 3
    max_active_semantic_colors: 4
    spoken_craft_full_lecture:          # >= 1,000w full lectures (L03/L04 warnings)
      min_contractions_per_100w: 0.5
      vocal_tags_per_lecture_min: 1     # allowlisted <short pause>/<breath>/<chuckle>; warn > 6.0/100w
      max_avg_sentence_words: 19.0      # aim <= 16w
      min_direct_questions_per_4min: 1.0
```

### Standalone YouTube Subject Contract, Runtime Calibration & The Closure Principle

Compute core conceptual pillars (`is_core_pillar == true` in `chapter_knowledge.json` `concept_dag`):
- **1–2 pillars:** `12–16 min` single video (`4–6` scenes)
- **3–5 pillars:** **`18–26 min`** single video (**`6–9` focused scenes**, e.g. `~22 min` / `8` scenes for a dense engineering chapter; `LearnerProfile.preferred_runtime_band_min` defaults to `(18, 26)`)
- **6+ pillars:** propose a **multi-part standalone series** at HITL CP-1

The lecture is a **100% standalone YouTube college lecture** grounded in the source chapter — never a chapter walkthrough dependent on an external book or companion handout. Govern every concept with four V3 laws:

1. **The Closure Principle (*Explain Completely OR Omit Silently*) — 3-Tier Scope Triage:**
   Every concept, sibling tool, or detail in the source chapter must be assigned to one of three tiers during Stage 2 planning:

   | Tier | Pedagogical Treatment in Video | Time Budget | External Pointers |
   |---|---|---:|---:|
   | **Tier 1 — Core Causal Link** *(Enduring Understanding)* | Full earned arc: concrete scenario, naive intuition/misconception, breaking point, visual/numerical mechanism, and transition wall | **`2.5–5.0 min`** each | **`0`** |
   | **Tier 2 — Fence Extension / Structural Sibling** *(Winston's "Building a Fence")* | Complete standalone mini-arc solving **ONE felt crack** in a Tier 1 tool: name the exact broken assumption, teach the intuitive mechanism, and state the concrete "when to switch" rule (zero 3-second drive-by name-drops!) | **`45–90s`** each | **`0`** |
   | **Tier 3 — Silent Omission** *(Internal `omitted_topics[]`)* | Routine code boilerplate (`routine_code_or_drill`), operational checklists (`sop_or_checklist`), algebraic proof plumbing (`algebraic_proof_plumbing`), secondary sidebar caveats (`secondary_sidebar_or_caveat`), redundant examples/tables (`redundant_example_or_table`), or tangents (`out_of_scope_tangent`). Recorded silently for internal provenance and **never mentioned, teased, or signposted** | **`0s`** (`0` mentions) | **`0`** |

2. **The 4-Beat Causal Link Law & Refutation Discipline:**
   Never teleport a formula, definition, or variant onto screen. Chain every major progression across four earned steps — including **at least one productive naive-fix failure** (showing a tempting fix break on screen before unveiling the real mechanism) and **Muller Refutation** (`d = 0.79`: explicitly voice & refute tempting misconceptions before resolving):
   - **Link 1 — Feel Naive Failure (`>= 40s`):** Let the viewer inhabit the intuitive default until its failure is undeniable on a concrete example.
   - **Link 2 — Derive Fix from Exact Crack (`>= 40s`):** Construct the new concept/formula directly as the minimal repair to Link 1's flaw.
   - **Link 3 — Stress-Test to Breaking Point & Unpack Mechanism (`>= 45s`):** Push the fix into edge cases or scale until IT breaks, unpacking *why* geometrically/mechanistically before introducing the remedy.
   - **Link 4 — Extend to Sibling Solving ONE Felt Crack (`>= 45s` each):** Every structural sibling earns its name by fixing ONE broken assumption from Link 3 and completes its intuition on screen before moving on.

3. **Visual-Only Attribution (`spec.source_citation`) & Zero End `"Further Reading"` Cards or Spoken Book Credits (`L11`):**
   - **Zero leaks across ALL beats (including the final beat):** Never speak or display `"Chapter N"`, `"Last chapter"`, `"next chapter"`, `"pages X–Y"`, `"Figure N-M"`, `"Table N-M"`, `"the textbook"`, companion handouts, unexplained book-internal IDs (`"Trace 23"`), **spoken book/author shoutouts**, or **`"Further Reading"` end cards** anywhere in the video — enforced deterministically by `L11b`/`L11e` across **ALL beats including the final beat of the final scene**. Introduce every concrete scenario cold as a living domain story, and end cleanly on a crisp subject-mastery synthesis/takeaway.
   - **Where Book/Author Credit Belongs:** Credit the grounded book and authors in the **YouTube description**, and subtly via muted bottom-right `.card-citation` footers (`spec.source_citation`, e.g., `Shankar & Husain, Evals for AI Engineers, p. 67 · Trace #23`) on source-grounded HTML cards ONLY (auto-excluded from `L09` word/overlap caps and `L11b`/`L11d`/`L11e`/`L11f` leak scans).

4. **Patrick Winston's Cold-Outsider Test:**
   Before locking any storyboard, read the entire narration aloud assuming the viewer has never heard of the book, owns no PDF, and has zero prior chapter context. If any noun, scenario, threshold, or ID relies on unstated source context (*Expert Hallucination*), rewrite it so the lecture stands 100% on its own.

5. **No Unpacked Name-Drops (Companies, Papers, Real-World Case Studies):**
   Never drop a company, paper, or real-world case study in a throwaway 1-sentence clause (e.g., citing a company by name without explaining what they actually built or learned). Either **unpack what they actually built/did and what they discovered (`>= 2–3` concrete sentences showing the mechanism)** OR **omit the name entirely and teach the engineering phenomenon directly**.

6. **Unhurried Concrete Operational Scale Calibration:**
   Whenever introducing scoring bands, decision thresholds, or metric cutoffs (e.g., reliability bands, model-judge floors, confidence intervals, or latency SLAs), **slow down and walk through each band on a visual ruler or gauge (`SafeNumberLine` with `.add_band(...)`) tied to concrete real-world engineering decisions** — what counts as rough-draft, moderate, substantial, automation/judge-ready, or high-stakes deployment. Never rattle off numerical cutoffs in one rushed sentence.

---

## 2. Subject-First Stage-Setting, 5-Altitude Wave & 7-Act Textbook Inversion

Textbooks present `Definition -> Theorem -> Proof -> Example`. Lectures invert that order completely and must maintain **strictly monotonic act progression** (`ACT_ORDER` in `schemas.py`):

| Order | `ActName` Enum | Typical Share | Pedagogical Job | Formalism Allowed? |
|---:|---|---:|---|---|
| 0 | `act0_stage_setting` *(optional)* | 8–12% (60–120s) | **Subject-First Stage-Setting Protocol:** (1) Winston **Empowerment Promise** & live subject stakes, (2) 3–4 Essential Questions roadmap (zero chapter/book framing), (3) cold human running example introduced naturally *after* the question is felt (`<= 2` plain framing terms in first 150w; may merge with `act1_hook`) | **Never** (`0` equations) |
| 1 | `act1_hook` | 6–10% | Concrete puzzle, paradox, or broken real-world case (`<= 2` plain framing terms in first 150w); introduces the **single persistent running example** | **Never** (`0` equations) |
| 2 | `act2_toy_sandbox` | 12–16% | Stripped-down concrete toy case where the viewer can compute/see the failure mode by hand | Optional informal numbers only |
| 3 | `act3_visual_discovery` | 18–22% | Geometric/structural mechanism built visually (unit square, swimlane loop, transformation) before naming it | Visual geometry first |
| 4 | `act4_formalism_reveal` | 16–20% | Formal equation/definition lands as an *inevitable compression* of what the viewer already saw (`>= 30%` runtime) — always delivered with the **Mandatory Formula -> Plain-Intuition Double-Read** | **Yes** (primary reveal) |
| 5 | `act5_scale_nuance` | 14–18% | Stress-test to breaking point on skew/edge cases + unhurried operational scale calibration + complete `45–90s` structural sibling fence extensions | Yes |
| 6 | `act6_caveats_misconceptions` | 10–14% | Confront classic practitioner traps head-on (Grover rule: never regress to the misconception after refuting it) | Yes |
| 7 | `act7_synthesis_callback` | 8–12% | Resolve the opening running example end-to-end; zoom out to the reusable mental model & crisp subject-mastery synthesis/takeaway (**ZERO** spoken book/author shoutouts and **ZERO** `"Further Reading"` end cards — credit books in the YouTube description) | Summary only |

**5-Altitude Progressive Deepening Wave** *(explicitly narrate each zoom transition)*:
`30k ft (Empowerment Promise & subject stakes)` -> `10k ft (3–4 essential questions)` -> `3k ft (cold human running example & toy anchor)` -> `500 ft (visual mechanics)` -> `0 ft (earned formula)` -> `Stress-Test Breaking Point & 45–90s Fence Extensions` -> `Full-circle zoom-out synthesis`.

*(Full lectures [`is_vertical_slice: false`] must include at least one opening act [`act0_stage_setting` or `act1_hook`] plus `act2_toy_sandbox`, `act3_visual_discovery`, `act4_formalism_reveal`, and `act7_synthesis_callback` — `act6` may merge into `act7` on compact blueprints. Vertical slices [`is_vertical_slice: true`] may sample a strictly monotonic subset of acts.)*

---

## 3. Seven-Domain Translation Matrix, V5 Cinema Motion Grammar & Anti-Slide-Deck Rules

Map `ChapterKnowledge.domain` to primary visual metaphors and `VisualModality` (`manim`, `manim_card`, `manim_diagram`, `manim_chart`, `manim_figure_overlay`, `manim_editorial`, `manim_motion`, plus V5 **`web_scene`** for co-equal offline Playwright scenes — see [`references/web_scene_api.md`](./web_scene_api.md)):

| `domain` | Signature Visual Metaphors | Primary Modalities (`manim` + `web_scene`) |
|---|---|---|
| `pure_math` | Moving grid/basis transforms, area/volume dissections, dynamic `SafeAxes` & `SafeNumberLine` sweeps, `morph_formula` derivations, 3D parametric surfaces | `manim` (80%), `web_scene` / `manim_chart` (20%) |
| `cs_ml_engineering` | Unboxed `ParallaxDiorama` cutaways, native Manim failure-mode animations, WebScene 3D orbits / KaTeX morphs / `@xterm/xterm` notebook replays / trace streams, D2 TALA swimlanes, metric heatmaps, sparse slim trace/diff cards | `manim`, `web_scene`, `manim_editorial`, `manim_motion`, `manim_diagram`, `manim_chart`, `manim_card` |
| `physics_ee` | Vector/field lines, phase-space trajectories, conservation balances, 3D field orbits, circuit/signal block diagrams | `manim`, `web_scene`, `manim_diagram`, `manim_chart` |
| `economics_finance` | Supply/demand equilibrium shifts, payoff matrices (`SafeMatrix`), game trees, empirical distribution CIs, KaTeX calibration rails | `manim`, `web_scene`, `manim_editorial`, `manim_chart`, `manim_card` |
| `biology_chem` | Pathway swimlanes (D2), concentration kinetics curves, state-transition networks, comparative tables | `manim_diagram`, `manim_chart`, `manim`, `manim_editorial` |
| `history_law_humanities` | Causal timelines, primary-source excerpt spotlight cards, multi-factor comparison cards, institutional flow diagrams | `manim_card`, `manim_editorial`, `manim_diagram`, `web_scene` |
| `mixed` | Blend domain metaphors consistently; lock one running example across all acts | Hybrid per scene |

### V5 Cinema Motion Grammar (`ShotType`, `TransitionIn`, `CameraMove` — Enforced by `L12`–`L15`)
Kill the slide-deck `[EditorialFrame left | stacked GlassCards right]` loop by assigning explicit cinematic grammar on every beat (`BeatVisualTrack`):

| `ShotType` (8 Closed Values) | Visual Grammar & When to Use |
|---|---|
| `FULL_BLEED_DIORAMA` | Edge-to-edge unboxed `ParallaxDiorama` (`overscan=1.06`, zero glass bezel, `hide_header()`) anchoring a real-world scene |
| `PARALLAX_PUSH` | Camera `dolly_to()` / `pan_to()` across registered (`-0.045/+0.035`) or spatial (`-0.14/+0.08`) diorama layers + floating HUD elbow callouts |
| `RACK_FOCUS_DETAIL` | `stage.rack_focus()` or `diorama.reveal_layer(..., scrim_opacity=0.48)` dimming backdrop cleanly behind focal formula/callout without wiping context |
| `CONCRETE_TO_SYMBOL_MORPH` | Tangible concrete tokens/tiles/bars transform directly (`carry_morph` / `morph_formula` / `flubber`) into abstract symbols on first `eq_id` reveal (`L15`) |
| `LIVE_PARAM_EXPLORER` | Dynamic `SafeAxes` / `SafeVariable` sweep or `data_morph_katex` operational calibration rail driven by live parameter change |
| `KINETIC_TYPO_BEAT` | Full-bleed `act_stinger_v2` (`bezel=False`, `zone=FULL_BLEED`) or sparse word-locked kinetic statement (`<= 12` words, `hide_header()`) |
| `THREE_D_ORBIT` | Co-equal WebScene `world_3d_orbit.html` (WebGL2 opaque 720p AA canvas + crisp 1080p DOM pins) |
| `SPLIT_STAGE_COMPARE` | Side-by-side comparison (`LEFT_ZONE` vs `RIGHT_ZONE`) — **strictly rationed to `<= 20%` of beats/scene and NEVER consecutive (`L14`)!** |

- **`TransitionIn` (`7` values):** `carry_morph` (`>= 40%` intra-scene share, non-empty `carry_objects[]` referencing beat `i-1`!), `spatial_pan`, `dolly_through`, `match_cut`, `rack_handoff`, `beat_cut`, `fade_clear` (**capped `<= 20%`**, zero consecutive `fade_clear`; `L13`).
- **`CameraMove` (`7` values):** `static` (required for `4–6s` calm reading stillness on math derivations — **NEVER** run `start_micro_drift()` during math, `CTL018`!), `micro_drift` (dioramas ONLY), `dolly_push`, `dolly_pull`, `lateral_pan`, `parallax_push`, `orbit_3d`.
- **`HudHeaderMode`:** `shown` (HUD-pinned via `pin_to_hud`, `CTL019`), `auto_hide`, `hidden` (`hide_header()` on full-bleed cinema shots).
- **Anti-Slide-Deck & Visual Cadence Discipline (`L09`, `L12`–`L15`):**
  - Keep `manim_card` runtime `<= 40%` (`> 55%` error) and `<= 2` consecutive card scenes; cap every `html_card` at `<= 75` rendered words (`> 100w` error; muted `spec.source_citation` excluded) and enforce two-tier speech-vs-card overlap (`<= 45%` dense `> 65w` / `<= 65%` slim `<= 65w`).
  - Open with native Manim motion or full-bleed `act_stinger_v2` from `0:00`.
  - Cap single-asset static freeze at **`<= 20.0s`** (`L12b`), require `>= 3` distinct `shot_type`s and `>= 2` non-`static` `camera_move`s on `>= 4`-beat scenes (`L12`), cap `<= 2` boxed containers per beat (`L14`), and introduce every first-seen `eq_id` via `CONCRETE_TO_SYMBOL_MORPH` / `LIVE_PARAM_EXPLORER` or immediately after a concrete beat sharing `carry_objects[]` (`L15`; algebraic rewrites & Act 7 recaps exempt).

---

## 4. Spoken-Math, Positive Conversational Voice & Voice Style Maps

Every beat carries **triple-track text** (`spoken_text`, `caption_text`, `display_latex`):

1. **Visual Deixis (`±0.25s` lock):** Pair deictic words (*"this numerator"*, *"that red loop"*) with explicit `<anchor id="..."/>` cues matched 1:1 to `visual_events[].trigger = "anchor:<id>"`, or lock sub-beat impacts directly to ASR `words[]` via `word_cues[]` (`AudioTimeline.wait_until_word()` / `ctl.wordTime()`).
2. **MANDATORY Formula -> Plain-Intuition Double-Read (Always On):** **EVERY formula introduced in a lecture MUST be read twice.**
   - *Pass 1 — Crisp Spoken Symbols:* Read the structure in clean, natural spoken English (e.g., *"kappa equals P sub oh minus P sub e, divided by one minus P sub e"* — never *"backslash frac open paren P underscore o..."*).
   - *Pass 2 — Immediate Part-by-Part Plain-English Translation:* Immediately translate the **numerator**, the **denominator**, and the **whole ratio/relationship** into plain everyday intuition so viewers internalize *what it means* without memorizing symbols (e.g., *"the top is the agreement you actually earned above blind chance; the bottom is all the headroom still available above chance; so the whole ratio is simply what fraction of the possible gain above luck your team captured"*). Pair this second pass with visual braces/highlights (`SafeBraceLabel` + color-locked `Formula`).
3. **Phonetic Respellings & Glossary:** Write pure spoken English in `spoken_text` (e.g., `"P sub oh"`, `"kappa"`, `"ninety-five percent"`) and record domain acronyms/symbols in `pronunciation_glossary` and `custom_vocabulary` (for `gemini-transcribe-1`). Keep clean readable punctuation/symbols in `caption_text` (zero `<anchor/>` or vocal tags).
4. **Strict Tag Hygiene (`L03` & `tts_align.py`) & Voice Style Maps:**
   - **Allowed vocal tags (only 3 by default):** `<short pause>`, `<breath>`, `<chuckle>`.
   - **Hard bans in `spoken_text`:** `<long pause>` (always use `visual_hold_s`), raw LaTeX (`\frac`, `$x$`, `P_o`, `{}`), Unicode math symbols (`κ`, `∑`, `≤`, `→`, etc.), SSML (`<break>`, `<prosody>`), `[stage directions]`, and literal syntax prose (`"backslash"`, `"open paren"`, `"subscript"`).
   - **Default `Whiteboard Peer Educator` / designed voices (`DESIGNED_STYLE_MAP` in `tts_align.py`):**
     - `exposition` -> `""` *(empty — the Voice Design prompt carries warm, brisk whiteboard cadence)*
     - `puzzle` -> `"engaged, lightly inquisitive"`
     - `wonder` -> `"warm, bright realization"`
     - `recap` -> `"crisp, confident, grounded"`
   - **Prebuilt voice fallback (`STYLE_CUE_TO_GEMINI_STYLE` in `schemas.py`, e.g., `Sadaltager`):**
     - `exposition` -> `"warm, brisk, conversational college lecturer explaining clearly at a whiteboard, natural lively cadence"`
     - `puzzle` -> `"engaged, curious, upbeat peer posing an intriguing puzzle, crisp conversational pace"`
     - `wonder` -> `"warm, bright realization, expressive and clear without dragging"`
     - `recap` -> `"crisp, energetic, confident synthesis with warm forward momentum"`
5. **Anti-Condescension & Grover Anti-Misconception Rule (`L04`):**
   - **Banned words/phrases:** `"obviously"`, `"clearly"`, `"trivially"`, `"trivial"`, `"simply memorize"`, `"as is easily seen"`, `"it is easy to see"`, `"needless to say"`.
   - **Grover (2025) Misconception Rule:** Whenever a beat raises a tempting wrong intuition (e.g., *"90% raw agreement sounds great!"*), explicitly test and break it on screen, and **never** revert to loose phrasing that validates the misconception in later scenes.
6. **Positive Conversational Voice & Multi-Beat Rhythm (`L03`, `L04`, `L07`):**
   - Speak in a **dyadic `"you and I"` peer register** from the builder's chair — never dry textbook prose.
   - Full lectures (`>= 1,000w`) must hit natural contractions (`>= 0.5/100w`; explicit English contractions like `we're`, `it's`, `don't` — possessives like `"Cohen's"` do not count), organic `<short pause>`/`<breath>`/`<chuckle>` tags (`>= 1` total, `<= 6.0/100w`, aim ~1–2/100w), punchy sentences (avg `<= 19.0w`, aim `<= 16w`), and direct questions or voiced objections (`>= 1.0` `?` per 4 min, aim every 2–3 min).
   - Split every Goldilocks `75–150w` `tts_chunk_id` across **2–4 rhythmic beats (`30–65w` each)** with varied pause tiers (`>= 50%` beats `<= 1.2s`); avoid monolithic single-beat chunks (`> 95w` triggers `L07` warning).

---

## 5. V6 3-Theme `ThemeManifest` Token Matrix, Surfaces, Post-Production & Frame Geometry

Lock symbol-to-color bindings globally across chapters in `../book_memory.json` (`global_symbol_color_ledger`). All hex values below are verified 1:1 across `skills/chapter-to-lecture/assets/themes/*.json`, compiled `ctl_tokens.json` v2.0, dynamic `lecture_kit._C` (`apply_theme()`), and WebScene `https://ctl.local/tokens.css`, and pass mathematical **WCAG 2.1 (`>= 4.5:1` accents, `>= 7.0:1` primary ink)**, **APCA-W3 (`Lc >= +65` light / `<= -60` dark; `|Lc| <= 94.5` dark halation ceiling)**, and **CIELAB `ΔE76 >= 15.0`** vs `#C15F3C` anti-slop checks. Use at most **4 active semantic hues per frame** (`active_palette_keys <= 4`):

| Semantic Role (`_C.*` / `tokens.css`) | `warm_chalkboard` *(Primary Default, `dark_matte`)* | `engineering_vellum` *(`light_paper`)* | `editorial_broadsheet` *(`light_paper`)* | Canonical Role |
|---|---|---|---|---|
| `CANVAS_BG` (`--ctl-bg-canvas`) | `#19231F` *(center `#202D28`, edge `#121A17`)* | `#F3EFE6` *(center `#F8F5EE`, edge `#E6DFD0`)* | `#F6F3EC` *(center `#FAF8F3`, edge `#EAE4D7`)* | Stage background & 12 pre-baked `1920×1080` mood backdrops (`{theme}_{mood}.png`) |
| `SURFACE` / `CARD_BG` (`--ctl-surface`) | `#202D28` *(elevated `#25342E`, border `#465C52`)* | `#EAE4D7` *(elevated `#F9F6F0`, border `#C7BFB0`)* | `#EDE8DC` *(elevated `#FAF8F3`, border `#D5CEC0`)* | Card, container, and D2 step surfaces (`card_radius_px = 2`) |
| `SURFACE_CODE` (`--ctl-surface-code`) | `#131B18` *(ink `#F0EBE0`, `match_theme`)* | `#1C2126` *(ink `#EFECE4`, `dark_inset`)* | `#EFEBE1` *(ink `#1B1917`, `match_theme`)* | Code cards & `@xterm/xterm` terminal panels |
| `SCRIM_BG` (`--ctl-scrim`) | `#111815` | `#EAE4D7` | `#EDE8DC` | Rack-focus scrim behind foreground HUD/formulas (`z=1.0`, `_ctl_plane="scrim"`) |
| `TEXT_PRIMARY` (`--ctl-text-primary`) | `#F2EDE2` *(warm chalk ivory)* | `#1A222D` *(iron-gall blue-black)* | `#1B1917` *(warm charcoal ink)* | Primary prose, headings & `Formula` ink |
| `TEXT_MUTED` (`--ctl-text-muted`) | `#BCC2B7` | `#525C6B` | `#5C564D` | Secondary labels, axes & muted captions |
| `DARK_INK` (`--ctl-dark-ink`) | `#010101` | `#010101` | `#010101` | **Mandatory** dark text ink inside bright `Typst` / `Formula` pills (never `#000000`, prevents `Typst.init_colors()` white-flip bug) |
| `PRIMARY` / `BLUE` (`--ctl-accent-primary`) | `#93D2EC` | `#1C4D87` | `#1E4D7B` | Primary concept / input / baseline |
| `SECONDARY` / `TEAL` (`--ctl-accent-secondary`) | `#7AD8C5` | `#1A6070` | `#1B6068` | Secondary structure / flow paths |
| `POSITIVE` / `GREEN` (`--ctl-accent-positive`) | `#8DD4A0` | `#1B6B4A` | `#236B48` | Pass / agreement / verified state |
| `WARNING` / `YELLOW` (`--ctl-accent-warning`) | `#F2CF6D` *(fill `#F2CF6D`)* | `#825600` *(fill `#E5B72E`)* | `#885404` *(fill `#E8BB4A`)* | Active spotlight / focal tension / threshold highlight |
| `NEGATIVE` / `RED` (`--ctl-accent-negative`) | `#FAA99B` | `#AC2B21` | `#B53626` | Fail / contradiction / error / loop-back hazard |
| `TERTIARY` / `PURPLE` (`--ctl-accent-tertiary`) | `#CBB3EB` | `#783554` | `#6D3F6B` | Meta-layer / abstraction / synthesis |
| `ORANGE` / `PINK` | `#F5B878` / `#EFA9CE` | `#9B4614` / `#962E68` | `#9E4514` / `#942F64` | Skew warning / auxiliary contrast accents |

- **Bundled Static Typography (`assets/fonts/`, `25` static SIL OFL `.ttf`, zero `fvar` variable fonts, zero CJK `.ttf`):** `warm_chalkboard` uses `Source Serif 4` display + `Inter` body + `JetBrains Mono NL` mono; `engineering_vellum` uses `IBM Plex Sans` display/body + `IBM Plex Mono`; `editorial_broadsheet` uses `Source Serif 4` display + `IBM Plex Sans` body + `IBM Plex Mono`; all three keep `New Computer Modern Math` (`CMU Serif`) for math and upright `Inter` (`Inter-Bold` / `Inter-Black`) for thumbnails (`use_italic_kickers = false`).
- **Typography hygiene (`CTL020` / `WCTL006`):** Never leak raw ASCII `<=`, `>=`, `!=`, `->`, `<-`, `<->`, `=>` inside rendered display text (outside `MonoText`/`<code>`/`<pre>`/`Formula`) — always use clean Unicode `≤`, `≥`, `≠`, `→`, `←`, `↔`, `⇒` (`font="Inter"` or `Formula` / KaTeX).
- **Theme-Native Matplotlib Charts (`mpl_chart`):** Configured dynamically via `render_assets.build_mpl_rcparams(theme)` (zero static `.mplstyle` files) using registered sequential colormaps **`ctl_warm_chalkboard_seq`**, **`ctl_engineering_vellum_seq`**, **`ctl_editorial_broadsheet_seq`**, and active alias **`ctl_theme_seq`**, plus `masked_hatch: true` for clean masked/N/A cells.
- **Single-Pass Step 4 Post-Production (`render_scene.py`, Bloom OFF):** **Bloom is hard-disabled across all 3 themes (`enable_bloom = False`, `allow_optical_bloom = False`)** so matte chalk and archival paper never suffer glowing sci-fi halation. ManimCE runs subtle theme-calibrated `eq=saturation` (**`1.04`** on `warm_chalkboard`, **`1.02`** on `engineering_vellum`/`editorial_broadsheet`) -> `video_overlays.json` compositing at `1.00×` (with `book_unifier.cube` `lut3d` on `omni_video` and mask-free pass-through for `FULL_BLEED` `bezel=False`) -> theme-matched **`0.25s` edge dip fades** (`#19231F` / `#F3EFE6` / `#F6F3EC`, preventing black flashes on light paper). `WebScene` runs Step 4 at **`saturation=1.00`** + theme-matched edge dips -> canonical `bt709` H.264 stream parity (`used_stream_copy=True`).
- **Harmonic D-minor micro-SFX & YouTube Publish Pack (`assemble.py`):** Eight bundled D-minor studio cues (`assets/sfx/*.wav`, supporting `align="apex"` impact offsets) + **D5 + A5** Pause & Ponder chime pre-mixed in NumPy before `-14 LUFS` mastering (`<= 12 cues/min`, `450 ms` refractory). `assemble.py` also writes **`05_output/youtube_publish_pack.md`** — the canonical home for verified `00:00` YouTube description chapters, source book/author attribution, and a pinned Pause-&-Ponder comment draft.
- **Safe frame & caption band:** Manim `SAFE_FRAME` `x ∈ [-6.60, 6.60], y ∈ [-2.85, 3.55]` (`BOTTOM_CAPTION_SAFE` `y ∈ [-4.00, -2.90]` empty); WebScene `safe_frame {x: 69, y: 61, w: 1782, h: 864}` (`caption_safe_y_px: 925` at 1080p); legibility floor `>= 26pt` Manim (`0.22` units) / `>= 24px` body & `>= 17px` mono WebScene.
