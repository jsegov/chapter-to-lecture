# Persistent Story World, GenMedia Motion, 3D Normals & Vertical `lyria-4` Guide (V5 Phase 2)

Load this reference during **Stage 2 (Book Story World Initialization & Cold-Open/Outro Design)**, **Stage 3b (`music_bed.py --mode vertical`)**, **Stage 4 (Stateful Prop Evolution, `omni_video`, 3D Surface Normals)**, and **Stage 5 (`world_map_flyin.html`, `normal_relight_stage.html`, Step-4 `lut3d`)**. Every CLI flag, file path, schema model, and guardrail below is locked 1:1 to `scripts/visual_bible.py`, `scripts/genmedia_assets.py`, `scripts/music_bed.py`, `scripts/schemas.py`, `scripts/lecture_kit.py`, `scripts/render_scene.py`, `scripts/lint_storyboard.py`, `scripts/lint_scene.py`, and `templates/web_scenes/{world_map_flyin,normal_relight_stage}.html`.

---

## 1. Persistent Book-Wide Story World (`visual_bible.py --init-world`)

Building on the 4-plate master `BookVisualBible` (`--init-book`, `visual_bible_sha256`), `--init-world` bootstraps a **once-per-book** spatial world kit (`~$0.22–$0.31` total, `$0.00` reuse across chapters) stored in `BookVisualBible.world_kit` (`WorldKitRecord`) and `BookMemory.world_bible` (`WorldBibleRegistry`):

- **Cache-Isolation Invariant:** `BookVisualBible.visual_bible_sha256` hashes *strictly* over the 4 canonical style plates (`PLATE_ORDER`). Running `--init-world` writes `world_kit.world_kit_sha256` separately and **NEVER** invalidates already-cached `editorial_plate` PNGs from prior chapters!
- **Schema-Enforced Zero-Chapter Purity (`L11c`):** `WorldDistrictRecord` validates both `label` and `stage_tag` against `FORBIDDEN_CHAPTER_LABEL_RE` — any `"Chapter N"` or `"Ch. N"` string is rejected immediately by Pydantic.

### 1.1 Exact `visual_bible.py --init-world` CLI

```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
    --book-dir "<BOOK_DIR>" \
    --init-world \
    --world-spec "<BOOK_DIR>/world_spec.json" \
    --archetype cyclic_lifecycle_campus \
    --scope full_book \
    --auto-locate-districts \
    --json
```

| CLI Flag | Values / Default | Behavior |
|---|---|---|
| `--book-dir` / `--workspace` | Path (`--workspace` infers `workspace.parent`) | Book root containing `visual_bible.json` and `book_memory.json`. |
| `--init-world` | Flag | Generates 4K Discipline Map + 6-Pose RGBA Silhouette Kit (`768×768` sliced) + `33×33×33` `book_unifier.cube` LUT. |
| `--world-spec <json>` | Optional JSON path | Declares `districts[]`, `recurring_case_props`, and `diegetic_motif_grammar` (cyan/emerald/amber/coral/teal/purple materials). |
| `--archetype` | `cyclic_lifecycle_campus` *(default)* \| `layered_elevation_observatory` \| `constellation_archipelago` | Selects spatial architecture matching domain structure (iterative engineering lifecycle, layered math/theory strata, or survey islands). |
| `--scope` | `full_book` *(default)* \| `single_chapter` | `single_chapter` maps the single chapter's 4-Act mental territory instead of inventing fake surrounding chapters! |
| `--auto-locate-districts` | Flag (`~$0.004`) | Runs one `gemini-helium` structured-JSON bounding-box lookup over `world_map_preview_1080p.png` returning normalized `(cx, cy)` centers for `world_map_flyin.html`. |
| `--regenerate-world <target>` | `map` \| `silhouettes` \| `lut` | Surgically regenerates one Story World Kit artifact without touching the others or the 4 master plates. |
| `--thinking-level` | `minimal` \| `medium` *(default)* \| `high` | NB3 reasoning depth (`medium` default per Gate 1 H6 calibration; pass `--thinking-level high` for hero 4K book maps if needed). |
| `--dry-run`, `--force`, `--json` | Flags | Zero-cost plan inspection / cache bypass / structured JSON output. |

### 1.2 4K Discipline World Map (`visual_bible/world_map_4k.png`)

- Generated via `gemini-nano-banana-3` (`image_size="4K"`, `aspect_ratio="16:9"`, `background="opaque"`, target `5440×3060`) conditioned on `ref_world_isometric.png` + `ref_metaphor_object.png`, plus compat alias `ref_world_map_4k.png` and `world_map_preview_1080p.png` for CP-1 inspection.
- **Lossless Zoom Budget:** Zoom strictly **`<= 2.42×`** (`WorldDistrictRecord.zoom_scale` default `2.42`, hard schema cap `2.75`, safely below the `2.83×` native `5440×3060 -> 1920×1080` ceiling).
- **Zero Text / Zero Chapter Leaks:** Prompt enforces zero baked letters/numbers/signs; every rendered district pin uses timeless domain naming (`"Alignment Plaza"`, `"Measure Foundry"` — NEVER `"Chapter 4"`).
- **Gate B.5 & CP-1 Sign-Off Rule:** Requires `0` OCR text tokens, `post_gamut_share >= 0.82`, `post_mean_luma <= 0.34`, and `5/5` binary cohesion flags. Dense 4K maps scoring `[3.5, 4.0)` with `5/5` binary flags are marked `cp1_review_ready` for human CP-1 approval via `world_map_preview_1080p.png` instead of burning `$0.19` retries.

### 1.3 Lean, Unmuscled 6-Pose Obsidian Silhouette RGBA Kit (`visual_bible/poses/`)

- Generated from a programmatic dark 3×2 alignment-grid PNG + `ref_human_silhouette.png` via NB3 (`image_size="2K"`, `aspect_ratio="3:2"`, `background="transparent"`, `~$0.08–$0.12` once/book) using `SILHOUETTE_SHEET_PROMPT_LOCK`:
  - **Locked Proportions:** Lean, slim, unmuscled, gender-neutral abstract architectural obsidian mannequin (`#161B22`) with ultra-thin colored rim lighting. **HARD BAN:** zero sculpted pectorals, superhero deltoids, muscular anatomy, armored plating, facial features, eyes, skin texture, grid lines, or text.
- **6 Distinct Poses (`SILHOUETTE_POSE_ORDER`):**
  1. `pose_1_curious.png` (`#58C4DD` cyan rim): slight inquisitive head tilt + single raised open palm.
  2. `pose_2_skeptical.png` (`#FFFF00` amber rim): arms tightly folded across torso, angled slightly back.
  3. `pose_3_conflicted.png` (`#FC6255` coral rim): asymmetric palms-up shrug, opposing shoulder tilt.
  4. `pose_4_focused.png` (`#5CD0B3` teal rim): gentle forward lean holding a minimalist slate/stylus posture.
  5. `pose_5_eureka.png` (`#58C4DD` cyan-amber rim): dynamic forward lean with one upright raised index gesture beside a tiny floating cyan geometric spark *(sharply distinct at small scale from `aligned`)*.
  6. `pose_6_aligned.png` (`#83C167` emerald rim): calm, centered, symmetric, grounded upright posture with relaxed arms.
- **Deterministic Tight-Alpha-BBox Cell Slicer (Pure Pillow + NumPy):** Splits `W×H` sheet into 6 `(W//3, H//2)` cells, shaves an `8 px` inner border guard, cleans alpha fringe (`alpha < 8 -> 0`), computes tight alpha bounds (`alpha >= 16`), and scales each pose onto a uniform **`768×768` RGBA** canvas with **locked bottom-baseline alignment (`y_bottom = 0.90 * 768`)** and `>= 10%` side/top transparent padding — guaranteeing zero clipping and zero vertical pop on posture swaps (`min_alpha == 0`, `0.02 <= opaque_fraction <= 0.70`).
- **Editorial Restraint Rule:** Cap silhouette appearances to **`3–5` beats per 20-minute lecture**, strictly reserved for **Muller Refutation objections, multi-actor conflicts, and Pause & Ponder prompts** (maintaining classic single-narrator `whiteboard-peer` dignity — zero Pi-creature chatter).

---

## 2. 60-Second Cold Open, `world_map_flyin.html` & Standalone Visual Outro

### 2.1 60-Second *Tension -> World Zoom -> Micro-Stake* Cold Open
- **`0:00–0:15` (In-World Concrete Paradox):** Open immediately on a visual paradox matching the title/thumbnail (e.g., 3 silhouettes disagreeing `PASS / FAIL / PASS` inside Alignment Plaza).
- **`0:15–0:26` (`5–7s` `world_map_flyin.html`, `direction: "zoom_in"`):** Smooth cubic-bezier CSS `translate3d` + `scale` zoom (`1.0× -> <= 2.42×`) from the 4K discipline map into the active domain district (Ausubel advance organizer; domain-named pins ONLY).
- **`0:26–0:41` (Micro-Stakes & 3-Question Contract):** Crisp subject stakes + 3 essential questions (defer multi-sentence company case studies to Scene 2 so they get `>= 2–3` unpacked sentences!).
- **`0:41–0:60` (Running Case Live):** Land the full-bleed concrete running case live before `0:45`.

### 2.2 `world_map_flyin.html` Zero-Collision Contract
- Consumes `world_map_4k.png` over `https://ctl.local/**` and `BookMemory.world_bible.districts` via `window.__ctlData`; exports `window.__ctlWidget` + `[data-aspect="portrait"]` reflow.
- **BANNED:** Straight-segment cross-map SVG `<polyline>` elements slicing diagonally across buildings and pin text!
- **Two Legal Route Modes (`spec.route_mode`):**
  1. `"district_beacons"` *(default)*: Pulsing isometric elliptical halos on `completed -> active` districts with clean dark-glass `.pin` callouts (zero geometry slicing, zero pin collision).
  2. `"skyway_bezier"` *(opt-in)*: Smooth cubic-bezier SVG paths strictly following `district.skyway_waypoints` rendered beneath `.pin` callouts and verified by DOM Gate C (`<= 925px` caption safe, zero pin-over-path collisions).

### 2.3 Standalone Visual-Outro Skyway Tease (`L11` Purity Preserved)
- On the final beat of Act 7, `world_map_flyin.html` (`direction: "zoom_out"`) glides smoothly out from the emerald completed district while luminous artifact packets travel along the skyway to illuminate the neighboring domain district foundation ring.
- **100% Standalone Audio Lock (`L11a–e`):** Spoken narration closes all promises on subject mastery and poses only a domain-level curiosity horizon (*"...which opens the next engineering puzzle: calibrating an automated judge at scale"*). **ZERO** `"Chapter 5"`, `"next video"`, `"click here"`, or `"Further Reading"` banners or voice lines!

---

## 3. Stateful Diegetic Prop Evolution (`genmedia_assets.py`)

Reuse recurring running-case props (e.g., the Real-Estate Investor Duplex) across scenes and chapters via `BookMemory.world_bible.recurring_case_props[world_prop_id]`:

```json
{
  "asset_id": "duplex_state_calibrated",
  "producer": "editorial_plate",
  "spec": {
    "world_prop_id": "real_estate_duplex",
    "evolution_mode": "reference_lock",
    "base_state": "canonical",
    "target_state": "calibrated",
    "mask_path": null,
    "prompt": "Keep the exact 30-degree isometric Investor Duplex walls and furniture from continuity_ref_1. Slice a translucent cyan (#58C4DD) holographic rubric plane down the center divider..."
  }
}
```

| `evolution_mode` | Mechanism & Guarantees | When to Use |
|---|---|---|
| **`reference_lock`** *(default)* | Auto-injects `canonical_plate` (or `state_plates[base_state]`) into NB3 `extra_reference_paths` (capped `<= 14` refs) alongside Bible style plates. Anchor directly to State 0 (never >3-hop `A->B->C->D` drift chains!). Pair with a `0.7–1.0s` wipe/`FadeTransform` or `omni_video` morph. | Whole-prop state/lighting/overlay transitions across scenes or chapters. |
| **`hard_mask`** | Passes a binary white=edit / black=locked `mask_path` PNG with NB3 `image_metadata` (`base_image` + `mask`). | Surgical localized edits where unmasked background pixels must stay mathematically locked. |
| **`stateful_chain`** | Persists `interaction_id` (`store=True`) into `<asset_id>.qa.json` & `book_memory.json` and chains via `previous_interaction_id` within NB3's **55-day Paid retention window** (`NB3_STATEFUL_RETENTION_DAYS = 55`); auto-falls back to `reference_lock` + cached PNG once expired. **MUST run on Standard Interactions (NEVER stateless `generateContent` Batch).** | Rapid multi-step prop evolutions within the same book build. |

- **Cold-Outsider Continuity Rule (Patrick Winston Test):** Returning series viewers enjoy recognizing the recurring prop, while narration ALWAYS introduces the scenario freshly in 1 crisp sentence without saying *"remember from Chapter 4"*.

---

## 4. `gemini-omni-1.2-flash` Video Producer (`producer: "omni_video"`)

`render_omni_video_asset()` (`genmedia_assets.py`) produces state-locked volumetric motion clips from Gate-B.5-approved NB3 plates:

| `spec.omni_mode` | `duration_s` Bounds | Inputs & Use Case |
|---|---|---|
| **`first_last_interp`** | `3.0–10.0s` | `first_frame_asset` + `last_frame_asset` -> state-locked volumetric morph between two approved NB3 states (`~$0.22` @ `3s 720p`). |
| **`image_to_video`** | `3.0–15.0s` | `first_frame_asset` -> animates one approved hero plate (`~$0.28` @ `4s 720p`). |
| **`ambient_loop`** | `3.0–10.0s` | Same plate as start & end frame -> seamless living diorama loop. |

- **Resolution & Aspect Pad:** Default `resolution: "720p"` (`$0.070/s`, optimal for `60–75%` stage viewports); reserve `resolution: "1080p"` (`$0.104/s`, auto-downloads via `delivery="uri"`) strictly for full-bleed `1920×1080` cold opens. Non-16:9 plates auto-letterbox onto `#06090F` before calling Omni so geometry never stretches.
- **Content-Addressed SHA-256 Cache:** `compute_omni_video_cache_key()` hashes `(first_frame_sha256, last_frame_sha256, prompt, duration_s, resolution, omni_mode)` so Omni's lack of a `seed` never causes duplicate re-billing (`$0.00` cache hits).
- **Omni Gate B.5 QA (`run_omni_video_qa`):**
  1. Free NumPy endpoint check: `frame0_mae <= 0.05` (plus `lastframe_mae <= 0.05` for `first_last_interp`/`ambient_loop`).
  2. Single `gemini_qa.run_decision_triage()` (`gemini-decision-2`, `~$0.0003`) pass over MP4 + `style_contact_sheet.png` checking 5 parallel `noul` checks (`single_continuous_shot_no_cuts`, `zero_hallucinated_text`, `architectural_continuity`, `obsidian_palette_cohesion`, `smooth_artifact_free_motion`, threshold `>= 0.75`).
  3. Max `1` retry; on failure, missing key, or `--no-genmedia`, deterministically renders a **`$0` cyan scanline-wipe / Ken Burns fallback MP4** (`fallback_used: true`).
- **Native Audio Hygiene (`strip_audio=True` Default & `L16d`):**
  - `VideoOverlaySpec.strip_audio` defaults to **`True`** (`-an` stripped under all narration; Omni audio is not D-minor pitch-locked).
  - Opt-in `strip_audio: false` is permitted **ONLY** in silent cold-open/stinger pockets with **`0.0s` spoken-narration overlap** (enforced by `lint_storyboard.py` `L16d` AND runtime guards in `LectureScene.mount_video_slot()` / `assemble.py`). Extracts `<asset_id>_ambient.wav` (`48 kHz` stereo) logged into `sfx_events.json` `ambient_clips[]` so every scene MP4 stays `has_audio: false` (preserving lossless `-c:v copy` concat).

---

## 5. Book-Level `33×33×33` `.cube` 3D LUT (`book_unifier.cube` & Step-4 `lut3d`)

Eliminates colorimetric black-floor and highlight seams between `omni_video` clips (`[4, 10, 13]`, `0.882` peaks) and ManimCE / `WebScene` obsidian surfaces:

- **Compiler (`compile_book_unifier_cube()` in `genmedia_assets.py`, invoked by `visual_bible.py --init-world`):** Pure NumPy (`$0`, `< 0.3s`), writes `<BOOK_DIR>/visual_bible/book_unifier.cube` (`33×33×33 = 35,937` float32 triplets, **R fastest axis**, Adobe/IRIDAS `.cube` spec) applying:
  1. Black-floor toe smoothstep lifting crushed voids cleanly onto `#06090F` / calibrated obsidian edge floor (`<= 2` RGB seam delta).
  2. Soft `tanh` peak luma ceiling clamping highlights `<= 0.86`.
  3. Gentle `0.25` canonical `_C` accent hue pull (leaving dark neutral slate untouched).
  *(Omits spatial vignette & `1 / saturation_boost` pre-comp because Step 4 composites overlays AFTER Manim's `1.30×` `eq=saturation`!)*
- **Step-4 FFmpeg Integration (`render_scene.py`):** `LectureScene.mount_video_slot()` auto-sets `VideoOverlaySpec.apply_book_lut = True` for `omni_video` (`False` for `html_motion` / `WebScene` to preserve exact CSS tokens). `build_step4_filtergraph()` inserts `lut3d=file='<escaped_path>':interp=tetrahedral` (with automatic `lutrgb` fallback if a stripped FFmpeg lacks `lut3d`; advisory `doctor.py --full` check `OPTIONAL_V5_FFMPEG_FILTERS = ("lut3d",)`). Hashed into Node `N4` (`book_lut_sha256`) ONLY when active.

---

## 6. Camera-Space 3D Surface Normals & `$0`/Frame Virtual Spotlight Relighting

- **Normal Extraction (`generate_surface_normals()` in `genmedia_assets.py`):** Set `"generate_normals": true` on any `editorial_plate` spec -> calls NB3 (`1K`, `thinking_level="medium"`, `~$0.05–$0.06`, cached by `(base_plate_sha256, "surface_normals")`) encoding camera-space normals `R=(1-nx)/2, G=(1+ny)/2, B=(1+nz)/2` into `<asset_id>_normals.png` (registered at `AssetAnchorsManifest.layers["normals"]`).
- **Two `$0`/Frame Deterministic Relighters:**
  1. **`templates/web_scenes/normal_relight_stage.html`:** Ultra-fast 2D `<canvas>` (`uses_webgl: false` for full 4-worker sharding!) decoding `N = normalize(1 - 2R, 2G - 1, 2B - 1)` with Lambertian + Blinn-Phong specular spotlights keyframed to `window.__ctlAnchors`, native 1080p DOM/KaTeX overlays, zero AI flicker, and `window.__ctlWidget` interactive light controls.
  2. **Pure-NumPy Offline Relighter (`render_normal_relight_frame()` / `producer: "normal_relight"`):** Renders matching 30fps `bt709` MP4 clips for Manim `mount_video_slot(..., bezel=False)` slots.
- **Locked Relighting & Isometric Depth Guardrails:**
  - **Ambient Floor `>= 0.78` (`NORMAL_RELIGHT_MIN_AMBIENT = 0.78`):** Strictly clamped in both `normal_relight_stage.html` and `render_normal_relight_frame()` so dark obsidian shadows never crush below legibility.
  - **HARD BAN `abs(depth_parallax_px) > 6` (`MAX_ISOMETRIC_DEPTH_PARALLAX_PX = 6`):** Enforced by `validate_depth_parallax_px()` in `genmedia_assets.py` AND `CTL021` in `lint_scene.py`. Monocular metric-depth warps `> ±6px` bend straight isometric walls into rubbery curves; keep metric depth strictly to `<= ±6px` subtle breathing or depth-of-field blur, and use 3–4 layer NB3 RGBA `ParallaxDiorama` for camera pans!

---

## 7. Phase-Locked 1-Stem-Per-Turn Vertical `lyria-4` Scoring (`music_bed.py`)

Replaces abrupt inter-act crossfades with bar-locked vertical arrangement layers at the exact same `$0.40` once-per-book spend (`$0.00` per chapter reuse):

```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/music_bed.py" \
    --workspace "<CHAPTER_DIR>" \
    --mode vertical
```

*(CLI aliases: `--mode` / `--music-mode` accepts `vertical` / `vertical_stems` or `legacy` / `legacy_crossfade` [default]; optional `--book-dir`, `--vertical-cache-dir`, `--no-music`, `--force-regenerate`, `--dry-run`. Persisted via `ProjectConfig.music_mode`; cache directories are resolved strictly inside Python — never shell-expand `$PLUGIN_DATA/music`!)*

- **Strictly 1-Stem-Per-Turn Generation Chain (Validated by `validate_single_stem_turn_edit()`):**
  1. `full_arrangement.wav` (`$0.10`, Turn 0, `store=True`): 4-min D minor @ 80 BPM master (felt acoustic piano + distant warm cello + warm marimba pulse; strictly instrumental).
  2. `stem_derivation.wav` (`$0.10`, Turn 1, `previous_interaction_id=master_id`): removes **ONLY** the marimba pulse.
  3. `stem_pause_bed.wav` (`$0.10`, Turn 2, `previous_interaction_id=master_id`): isolates **ONLY** the solo felt piano.
  4. `stem_tension.wav` (`$0.10`, Turn 3, `previous_interaction_id=master_id`): swaps **ONLY** the marimba pulse for low pizzicato bass.
- **Pure-NumPy FFT Onset Cross-Correlation Verifier (`verify_and_align_vertical_stems()`, ZERO `scipy`!):**
  - Computes `10 ms` (`480`-sample) hop half-wave rectified spectral-flux + RMS onset envelopes and normalized circular cross-correlation over `±500 ms` strictly via **`np.fft.rfft` / `np.fft.irfft`** with `< 1 ms` fine lag refinement, recording `onset_lag_samples` & `onset_correlation` in `vertical_manifest.json`.
  - **Phase-Locked vs. Fallback Stitching:**
    - `onset_correlation >= 0.70`: applies exact integer-sample lag alignment and renders `03_audio/music_bed_48k.wav` (`total_frames * 1600` samples, `48 kHz` stereo `pcm_s24le`) using `0.5–1.5s` equal-power (`cos/sin`) vertical transitions (`pause_and_ponder=True` -> `stem_pause_bed`, `act4_formalism_reveal` -> `stem_derivation`, `act6_caveats_misconceptions`/tension -> `stem_tension`, cold open & climax -> `full_arrangement`).
    - `onset_correlation < 0.70`: logs a clear diagnostic warning in `vertical_manifest.json` and falls back automatically to beat-synced `5.0s` equal-power `acrossfade` (zero broken builds, zero phase smearing).
