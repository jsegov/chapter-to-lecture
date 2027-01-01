# Visual Craft, `CinemaKit` v2, V5 Motion & GenMedia Authoring Guide

Load this reference during **Stage 2 (CP-1 Book Visual Bible)**, **Stage 4 (`editorial_plate` / `icon_emblem` / `html_motion` & 3-Stage Gate B.5)**, and **Stage 5 (`ParallaxDiorama`, `CinemaKit` v2 & micro-SFX)**. Pair with [`references/web_scene_api.md`](./web_scene_api.md) for co-equal `WebScene` authoring.

---

## 1. Visual Tiers, Cost Guardrails & Modality Red Lines

| Visual Tier (`project.config.visual_tier`) | Visual API Cost | What Runs | When to Use |
|---|---|---|---|
| **`editorial_standard`** *(default)* | **`~$0.30–$0.70`** / chapter + **`~$0.20`** one-time Book Visual Bible | All `$0` deterministic craft (`ParallaxDiorama`, `CinemaKit` v2, obsidian mood canvases, 96 Lucide `SafeIcon`s, co-equal `WebScene`, Playwright `html_motion`, D-minor SFX, opt-in `gbrp` bloom) **plus** style-locked `gemini-nano-banana-3` (`1..6` layers, `medium` thinking) + 3-stage Gate B.5 (`gemini-decision-2` + `gemini-helium`) | Default when `GEMINI_API_KEY` is exported and `--no-genmedia` is not set |
| **`deterministic_pro`** *(offline / `$0` mode)* | **`$0.00`** visual API spend | Full `$0` ManimCE + `WebScene` stack; `editorial_plate` / `icon_emblem` degrade cleanly to deterministic `GlassCard + SafeIcon` fallbacks | Offline runs, `--no-genmedia`, `--visual-tier deterministic_pro`, or budget-locked drafts |

### Hard Modality Red Lines
- **100% Deterministic (NEVER GenMedia):** Equations (`Formula` / `morph_formula`), number lines/rulers (`SafeNumberLine`), axes/plots (`SafeAxes`, `mpl_chart`), matrices (`SafeMatrix`), probability squares (`SafeSampleSpace`), D2 workflow swimlanes (`d2_diagram`), HTML rubric/code/trace cards (`html_card`), kinetic stingers / co-equal `WebScene`s (`html_motion` / `web_scene`), and **ALL readable text or numbers**.
- **Native `gemini-nano-banana-3` ONLY (`editorial_plate` / `icon_emblem`):** Zero-text architectural/isometric metaphors, concrete domain cutaways, geometric human silhouettes, and transparent object emblems.
- **Zero-GCP / Zero-MCP / Zero-External-SVG Invariant:** All GenMedia & QA calls go straight through `google-genai` (`v1beta`, `gemini_qa.py`) with `GEMINI_API_KEY` — zero `mcp-genmedia-go`, zero Vertex/GCP setup, zero Docker, zero TeX Live, zero Node.js, and zero external `SVGMobject` loading.
- **Chapter Budget Discipline:** Cap editorial plates at **`<= 6` plates per chapter** and **`<= 1` plate per 90s** of runtime; reuse recurring chapter plates across scenes by identical spec hash (`$0` extra generation). Pass `--batch` to `render_assets.py` to route stateless single-turn (`layers == 1`) plates through **50%-off `generateContent` JSONL Batch API** (multi-layer `2..6` plates & chained `previous_interaction_id` edits stay Standard — **NEVER pass `service_tier="flex"` to `gemini-nano-banana-3`**, which raises `ValueError`!).

---

## 2. `BookVisualBible` (`visual_bible.py` & `<BOOK_DIR>/visual_bible.json`)

Every book locks its visual DNA **once** at the book level (`./lectures/<book_id>/visual_bible.json`), linked via `book_memory.json.visual_bible_ref = "visual_bible.json"` and reused across every chapter at `$0`:

```text
lectures/<book_id>/
├── book_memory.json
├── voice_config.json
├── visual_bible.json                         # BookVisualBible (SHA-256 visual_bible_sha256)
└── visual_bible/
    ├── ref_world_isometric.png               # 2K 30° isometric dark-obsidian scene anchor
    ├── ref_metaphor_object.png               # 2K RGBA transparent dark-glass metaphor object
    ├── ref_human_silhouette.png              # 2K RGBA transparent geometric dark-slate silhouettes
    ├── ref_backdrop_texture.png              # Deterministic 1920x1080 obsidian canvas ($0)
    └── style_contact_sheet.png               # 2x2 labeled CP-1 approval sheet
```

### Locked Aesthetic Preset: `obsidian_isometric_minimal`
- **Surfaces:** 30° isometric matte dark-obsidian architecture (`#06090F`, `#0B111C`, `#0D1117`, `#161B22`) with crisp `1px` specular bevel highlights (`#30363D`), synced 1:1 to `skills/chapter-to-lecture/assets/ctl_tokens.json`.
- **Human figures:** Sleek geometric dark-slate silhouettes with subtle shoulder rim light — **zero uncanny photoreal faces**.
- **Color restraint:** Accents locked exclusively to canonical `_C` hues (`#58C4DD` BLUE, `#83C167` GREEN, `#FFFF00` YELLOW, `#FC6255` RED, `#5CD0B3` TEAL, `#9A72AC` PURPLE).
- **Zero baked typography:** Every prompt appends `STRICT_ZERO_TEXT_CLAUSE` (*"HARD BAN: zero text, zero letters, zero numbers, zero typography, zero labels, zero captions, zero logos, zero watermarks."*).

### `visual_bible.py` CLI Workflow (CP-1 Integration)
```bash
# 1. Bootstrap once per book (~$0.18-$0.21: 3x 2K NB3 plates at default thinking_level="medium" + $0 backdrop)
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
    --book-dir "<BOOK_DIR>" --init-book --json

# 2. Inspect <BOOK_DIR>/visual_bible/style_contact_sheet.png via view_file at HITL CP-1.
#    If one plate needs a tweak, regenerate only that plate:
uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
  --book-dir "<BOOK_DIR>" --regenerate ref_human_silhouette --json

# 3. Lock after CP-1 user sign-off ($0; preserves visual_bible_sha256):
uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/visual_bible.py" \
  --book-dir "<BOOK_DIR>" --approve --json
```
*(Other flags: `--workspace <CHAPTER_DIR>` infers `--book-dir` as parent; `--book-id <slug>`; `--thinking-level minimal|medium|high` [default `medium`]; `--force` regenerates all 4 plates; `--dry-run` emits planned prompts & cost at `$0`.)*

---

## 3. Native `gemini-nano-banana-3` Recipes (2027 Pricing), Real Billing & 5-Stage Baker

All GenMedia synthesis lives in `skills/chapter-to-lecture/scripts/genmedia_assets.py` (invoked by `render_assets.py`) backed by the shared Seam C SDK client & rate ledger in `skills/chapter-to-lecture/scripts/gemini_qa.py`.

### Verified `google-genai` (`v1beta`) Rules & 2027 Modality-Split Billing
- **Client:** `gemini_qa.make_v1beta_client(timeout_ms=300_000)` -> `genai.Client(http_options={"api_version": "v1beta", "timeout": 300_000})`, model `gemini-nano-banana-3`.
- **Banned parameters:** NEVER pass `seed`, `temperature`, `top_p`, `top_k`, or **`service_tier="flex"`** on NB3 Interactions (`build_nb3_request_kwargs(..., service_tier="flex")` raises `ValueError`; NB3 supports Standard Interactions or stateless `generateContent` JSONL Batch, NOT Flex!).
- **Default thinking level:** **`DEFAULT_NB3_THINKING_LEVEL = "medium"`** (`"minimal" | "medium" | "high"` via `spec.thinking_level` or `visual_bible.py --thinking-level`), eliminating V4's `2×–7×` `"high"` thinking-token overhead.
- **Reference conditioning:** Up to `14` reference images (`MAX_NB3_REFERENCE_IMAGES`); by default passes the 3 generated bible plates plus scene continuity refs.
- **2027 Modality-Split Rates (`gemini_qa.MODEL_RATES_2027_USD_PER_1M`) & Post-Call Accounting:**
  - `gemini-nano-banana-3`: `input $1.50/1M`, `text+thought output $7.50/1M`, `image output $30.00/1M` (`1K` `$0.0336`, `2K` `$0.0504`, `4K` `$0.1134`) — **50% off all three modalities** in stateless `generateContent` JSONL Batch (`$0.0168` 1K, `$0.0252` 2K, `$3.75/1M` thought, `$0.75/1M` input).
  - `gemini-decision-2`: `input $0.10/1M`, `output $0.00` (0 output tokens).
  - `gemini-helium`: `input $1.50/1M`, `cached input $0.075/1M` (95% off), `output+thoughts $7.50/1M`.
  - After every call, `gemini_qa.extract_usage_telemetry()` extracts real `interaction.usage` (`total_input_tokens`, `total_thought_tokens`, `output_tokens_by_modality`) or `response.usage_metadata` (`prompt_token_count`, `thoughts_token_count`, `candidates_token_count`) and logs `nb3_input_tokens`, `nb3_thought_tokens`, `nb3_image_output_tokens`, `actual_api_cost_usd`, and `cost_source: "usage_metadata" | "estimate"` (fallback estimate: `minimal $0.004`, `medium $0.018`, `high $0.045`, halved in Batch).
- **Custom pixel dimensions:** Explicit `WIDTHxHEIGHT` (e.g. `"1920x1080"`) omits `aspect_ratio` and sets `image_size: "1920x1080"`.

### Recipe A — Single Transparent RGBA Plate / Emblem (`layers: 1`) + Stateless Batch Path
- Used for `icon_emblem` (`aspect_ratio: "1:1"`, `image_size: "1K"|"2K"`) or single-plate `editorial_plate` (`aspect_ratio: "4:3"|"16:9"`, `image_size: "2K"`).
- **Standard mode:** Calls `interactions.create()` with `response_format={"type": "image", "mime_type": "image/png", "background": "transparent"|"opaque", ...}` and `thinking_level="medium"`.
- **`--batch` mode (50% off):** `render_assets.py` groups all pending stateless `layers == 1` plates with `previous_interaction_id is None` into ONE `submit_nb3_batch_job()` (`build_nb3_generate_content_request()` JSONL -> `client.batches.create()` -> `poll_and_collect_nb3_batch_job()`), then runs the 5-stage baker + Gate B.5 on each returned PNG. Retries needing `previous_interaction_id` OCR-erase fall back automatically to Standard Interactions.

### Recipe B — Multi-Layer Pixel-Registered Diorama (`layers: 2..6`, `MAX_NB3_LAYERS = 6`)
- Declare `spec.layers` (list of `2..6` layer descriptions or integer `2..6`) on an `editorial_plate`.
- Routes to Standard `interactions.create()` omitting `response_format["background"]` so Layer 0 stays opaque obsidian while Layers `1..N-1` return full-canvas transparent RGBA cutouts via `interaction.steps` (`<asset_id>_layer_0.png .. <asset_id>_layer_{N-1}.png` + flattened `<asset_id>.png` + tight alpha bboxes).
- **Scene mounting:** Mount multi-layer plates (`layers >= 2`) via unboxed full-bleed **`diorama = self.load_diorama(asset_id)`** (`ParallaxDiorama`; `CTL017` flags caging multi-layer plates in `load_editorial_frame(..., zone=LEFT_ZONE)`!) and reveal upper layers via `diorama.reveal_layer("layer_1", scrim_opacity=0.48, parallax_mode="registered"|"spatial")`.

### 5-Stage Deterministic Unification Baker (`genmedia_assets.py`)
Every generated PNG passes through a deterministic NumPy/Pillow baker before Gate B.5 QA and caching:
1. **Black-floor toe clamp & edge cleanup:** Deep near-black background pixels (`RGB < 14`) clamp cleanly to obsidian `#06090F`, stripping gray matte fog and alpha fringe halos.
2. **Luminance ceiling compression:** Ensures highlights stay dark-studio balanced (`peak <= 0.86`, `mean <= 0.34`).
3. **Canonical `_C` hue pull:** Gently pulls accent hues (`25%` blend) toward the nearest canonical `_C` accent hue (`CANONICAL_ACCENT_HUES_DEG`) for palette unity across plates.
4. **Pre-baked inverse saturation compensation (`1.0 / saturation_boost`):** Because `render_scene.py` Step 4 applies `eq=saturation=1.30` (default `project.config.saturation_boost`) to the Manim canvas, pre-compensating baked plates by `1 / 1.30` keeps them **exact `1.00×` true color** in the final video! Both `visual_bible_sha256` and `saturation_boost` are hashed into Node N3c (`compute_asset_spec_hash`).
5. **Tight alpha bbox extraction:** Computes normalized `[0, 1]` bounding boxes (`alpha >= 16`) into `<asset_id>.anchors.json`.

### `editorial_plate` / `icon_emblem` Storyboard `spec` Shape
```json
{
  "asset_id": "llm_collusion_prism",
  "producer": "editorial_plate",
  "template": null,
  "spec": {
    "prompt": "30-degree isometric dark-obsidian cutaway of two frosted reviewer booths...",
    "aspect_ratio": "16:9",
    "image_size": "2K",
    "thinking_level": "medium",
    "layers": [
      "Base: two dark-slate human silhouettes in separate matte-obsidian booths at cyan desks",
      "Overlay: luminous coral-purple mirrored prism lighting up behind the smoked glass connecting both desks"
    ],
    "fallback_card": {
      "title": "Synthetic-Annotator Collusion",
      "subtitle": "Two booths secretly querying the exact same LLM",
      "icon": "alert-triangle",
      "accent_color": "#FC6255"
    }
  },
  "expected_anchors": ["subject_bbox"],
  "expected_routes": []
}
```
*(Always supply `spec.fallback_card` so `--no-genmedia` or a Gate B.5 exhaustion degrades seamlessly to a styled `GlassCard + SafeIcon` — and note `lint_storyboard.py` scans `fallback_card.{title,subtitle}` under `L11a`–`L11e`.)*

---

## 4. 3-Stage Gate B.5 Automated Cohesion & OCR Audit (`gemini-decision-2` + `gemini-helium`)

Every `editorial_plate` and `icon_emblem` runs through **3-stage Gate B.5** inside `genmedia_assets.py` (up to **2 critique-guided retries** before clean fallback):

1. **Stage 1 — Free Deterministic NumPy Telemetry (`$0.00`, always on even with `--skip-vlm-qa`):**
   - Pre-bake sanity: gamut share `>= 0.65`, mean luma `<= 0.62`, RGBA opaque coverage within `[0.02, 0.92]` for transparent cutouts.
   - Post-bake thresholds: canonical `_C` / obsidian gamut share **`>= 0.82`**, mean luminance **`<= 0.34`**, peak luminance **`<= 0.86`**, black-floor median **`<= 0.045`**, and expected layer count matched.
2. **Stage 2 — Fast Zero-Output Typed Triage (`gemini-decision-2`, `~$0.0003`/plate via `gemini_qa.run_decision_triage()`):**
   - Single `client.decisions.create()` pass over `[contact_sheet_part, candidate_part, subject_prompt]` evaluating **7 parallel isolated questions**: `has_visible_text` (`noul`), `bas_obsidian_palette_match`, `bas_accent_restraint`, `bas_no_uncanny_faces`, `dsg_subject_matches_prompt`, `gqm_clean_edges_no_artifacts`, and `cohesion_score` (`1..5` ordered legend).
   - **Auto-Accept Fast Path:** If `has_visible_text <= 0.20` (`conf >= 0.80`), all 5 binary checks `>= 0.75` (`conf >= 0.70`), AND expected `cohesion_score >= 4.0` -> **PASS immediately (`decision_qa_calls=1`, `helium_qa_calls=0`, ~10× cheaper than V4!)**.
3. **Stage 3 — Escalated Critique & Exact OCR Erase (`gemini-helium`, `thinking_level="low"`, 95% implicit cache):**
   - Triggered **ONLY** when Stage 2 flags text (`> 0.20`), low confidence, or cohesion failure (or legacy mocks lacking `.decisions`).
   - Calls `run_ocr_hygiene_check(..., model_id="gemini-helium")` to extract exact `detected_tokens[]` for `previous_interaction_id` surgical text erase, and/or `run_vlm_cohesion_check(..., model_id="gemini-helium")` for concrete retry `critique` + verified cohesion `>= 4.0 / 5.0`.
   - If still failing after 2 retries (or under `--no-genmedia` / `deterministic_pro`), writes `fallback_used: true` so `load_diorama()` / `load_editorial_frame()` renders a crisp deterministic `GlassCard + SafeIcon`.

---

## 5. `CinemaKit` v2, Unboxed `ParallaxDiorama`, `SafeIcon` & Kinetic Motion

### 5.1 Obsidian Ambient Mood Canvases (`assets/backgrounds/`)
Four deterministically baked `1920×1080` matte-obsidian radial-vignette + 3.5% dot-matrix canvases ship under `assets/backgrounds/`:
- `obsidian_curiosity.png` | `obsidian_build.png` | `obsidian_derivation.png` | `obsidian_resolution.png`
- `render_scene.py` passes `CTL_AMBIENT_CANVAS=1|0` (default from `project.config.enable_ambient_canvas`), `CTL_SCENE_MOOD=<scene.music_mood>`, and `CTL_RENDER_QUALITY=draft|final`.
- `LectureScene.setup()` loads the matching backdrop via `self.camera.background_image` (`_ctl_plane = "backdrop"`, exempt from `IMAGE_BUDGET_EXCEEDED` and `MOBJECT_OVERLAP`). Disable globally via `enable_ambient_canvas=False` or per run via `render_scene.py --no-ambient-canvas`.

### 5.2 Bundled Lucide `SafeIcon` (`96` Curated ISC Icons)
- `SafeIcon(name, *, color="#FFFFFF", size=0.42, stroke_width=2.4, opacity=1.0) -> VGroup`: builds pure Manim `VMobject` paths from `assets/icons/lucide_paths.json` (**96** stroke-only ISC icons — zero external `SVGMobject` loading, `CTL006`-safe!).
- Call `list_icons()` to inspect all 96 supported icon names; inside HTML & `WebScene` templates, use `{{ icon("shield-check", color="#83C167", size=24, stroke_width=2.0) }}`.

### 5.3 Unboxed `ParallaxDiorama`, HUD-Pinned `HeaderBar` & Dark-Glass Containers
- **`self.load_diorama(asset_id, *, overscan=1.06, scrim_color="#05080E", ...)` (`ParallaxDiorama`):** Full-bleed unboxed multi-layer (`1..6`) diorama with built-in rack-focus scrim (`z=1.0`, `_ctl_plane="scrim"`), calibrated parallax (`-0.045/+0.035` registered wireframe `layer_1`, `-0.14/+0.08` spatial `layer_2..5`, `-0.16` HUD callouts), `.dolly_to()`, `.pan_to()`, `.reveal_layer()`, `.set_scrim()`, `.add_hud_callout()` (`_ctl_plane="hud"`, `z=5.0`), and diorama-only `.start_micro_drift()` / `.stop_micro_drift()` (stop before math per `CTL018`!).
- **`HeaderBar(..., hud_pinned=True)`**, **`self.swap_header(..., hud_pinned=True)`**, **`self.pin_to_hud()`**, & **`self.hide_header()`**: keeps top chrome rock-steady inside `SAFE_FRAME` during zooms (`CTL019`) and clears cleanly for full-bleed cinema shots.
- **`StageManager` V5 continuity:** `self.stage.dock(...)` (shrink-to-dock), `self.stage.rack_focus(*keep, scrim_opacity=0.52)`, `self.stage.handoff(old_name, new_mob, style="morph"|"match")`.
- **Dark-glass components:** `StageGlow`, `GlassCard` (muted `#30363D` border + single semantic accent edge), `MetricStatCard`, `CalloutBanner`, and `EditorialFrame` (single-layer editorial insets). Highlight filled containers strictly via border-only `Circumscribe(card.border, fade_out=True)` (`CTL015`).
- **Kinetic Motion & Word/Apex Sync:** `Ease.*`, `enter`/`exit_mob`/`stagger_enter`, `self.wait_to(t_s)`, `self.camera_push`/`camera_reset`, `self.timeline.word_time()`/`wait_until_word()`, and `self.sfx(..., align="apex", anim_run_time=...)`.

---

## 6. Playwright `html_motion`, Co-Equal `WebScene` & Single-Pass `video_overlays.json` Compositing

For crisp deterministic kinetic motion, 3D WebGL2 orbits, KaTeX/Flubber morphs, `@xterm/xterm` terminal replays, and streaming traces at **`$0` API cost** (zero Node.js / zero CDN / pure-MIT/ISC vendor pack):
- **Full `WebScene` Reference:** See [`references/web_scene_api.md`](./web_scene_api.md) for `ctl_tokens.json`, offline `https://ctl.local/**`, Seam B (`__ctlMode`/`__ctlTokens`/`__ctlData`/`__ctlAnchors`/`__ctlWidget`), all 6 Tier-A `templates/web_scenes/*.html` archetypes + Tier-B `scene.html`, 4-worker 2D sharding vs 1-worker WebGL2 SwiftShader guard, `WCTL001`–`WCTL008`, and DOM Gate C.
- **`html_motion` Overlay Slots (`MOTION_MAX_DURATION_S = 45.0`):**
  - Legacy `templates/motion/` (`act_stinger.html`, `animated_code_diff.html`) AND upgraded full-bleed `templates/web_scenes/act_stinger_v2.html` + Tier-A archetypes compile via async `await Promise.resolve(window.__ctlSetTime(t_s))` over `https://ctl.local/**` to `30fps` CFR `-an` H.264/bt709 MP4 + RGBA keyframe.
- **Draft vs. Final Mounting (`self.mount_video_slot(..., bezel=None)`):**
  - For full-bleed stingers (`act_stinger_v2`), pass **`zone=FULL_BLEED, bezel=False`** (automatic when `zone == FULL_BLEED`): omits glass bezel/eyebrow/caption (`[0, 0, 1920, 1080]`, `corner_radius_px=0`, `_ctl_plane="diorama"`) so Step 4 composites mask-free at untouched `1.00×` saturation with **zero double-bezel** (`CTL017`)!
  - In `draft` (`480p15`), displays the static RGBA keyframe cleanly; in `final` (`1080p30`), records `VideoOverlaySpec` into `04_scenes/<scene_id>/video_overlays.json`.
- **Single-Pass Step 4 FFmpeg Post-Production (`render_scene.py`):**
  1. ManimCE `eq=saturation=<saturation_boost>` (default `1.30`); `WebScene` runs **`saturation=1.00`** for exact `ctl_tokens.json` hex parity.
  2. Opt-in `final`-only **planar-RGB (`gbrp`) soft optical bloom** (`--enable-bloom` / `project.config.enable_bloom=True`).
  3. **`video_overlays.json` compositing** at untouched `1.00×` saturation (mask-free direct pass-through when `corner_radius_px == 0` and full-frame; rounded-corner alpha feathering otherwise).
  4. **Obsidian `#030509` edge dip fades** (`--edge-dip-s` / `--edge-fade-in` / `--edge-fade-out`, default `0.30s`) + canonical `bt709` `yuv420p` `libx264 High@4.1` `timescale=30000` normalization.

---

## 7. D-Minor Studio Micro-SFX Bus (`self.sfx(...)`, `ctl.sfx(...)` & `sfx_events.json`)

All 8 bundled `48 kHz` mono WAV cues under `assets/sfx/` (`~263 KB` total, deterministically synthesized by `build_tier1_assets.py`) are tuned to **D minor** to blend seamlessly with `lyria-4` ambient stems:

| Cue (`SfxCueName`) | Musical / Acoustic Role | Typical Trigger |
|---|---|---|
| `whoosh_in` | Soft filtered air-swish entrance | Header swap, major card/plate arrival |
| `whoosh_out` | Soft downward dismissal sweep | Stage clear / card exit |
| `tick_soft` | Crisp subtle mechanical tick | Staggered bullet, metric step, scale tick |
| `pop_reveal` | Warm muted harmonic pop | Layer reveal (`layer_1`), spotlight unlock |
| `bloom_formula` | D-minor shimmer chord swell | Major `Formula` / `morph_formula` arrival |
| `chime_ponder` | **D5 + A5** open-fifth gentle chime | `pause_and_ponder` hold onset (`assemble.py` dedupes within `1.0s` of auto-chime) |
| `thud_alert` | Low damped percussive thud | Trap reveal, contradiction, `FAIL` / `✗` slam |
| `lock_click` | Tight studio detent click | Criterion lock, verdict flip, final alignment |

### Authoring & Mixing Guardrails (`assemble.py`)
- Emit cues inside Manim `scene.py` via `self.sfx("pop_reveal", offset_s=0.0, volume_db=0.0, beat_id="s01_b05", align="apex", anim_run_time=0.6)` or inside `WebScene` via `ctl.sfx("pop_reveal", offsetS, 0.0, "s01_b05")` (collected into `04_scenes/<scene_id>/sfx_events.json`).
- `assemble.py` pre-mixes all SFX cues in NumPy **before** two-pass `-14 LUFS` mastering — preserving `0.000 ms` A/V drift and lossless `-c:v copy` video concat across mixed Manim + `WebScene` chapters.
- **Built-in Anti-Spam Protection:** Enforces a **`450 ms` refractory spacing** (`SFX_REFRACTORY_MS`; higher-priority cues may replace within `100 ms`), caps non-ponder density at **`<= 12 cues/min`** (`SFX_MAX_EVENTS_PER_MIN`), and deduplicates explicit `chime_ponder` cues within `1.0s` of `assemble.py`'s Pause & Ponder chime (also tuned to **D5 + A5**).
- Disable globally via `project.config.enable_sfx = False` or per assembly via `assemble.py --no-sfx`.
