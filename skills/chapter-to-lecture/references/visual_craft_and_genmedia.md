# Visual Craft, `CinemaKit` v2 & GenMedia Authoring Guide (V4 `editorial_standard`)

Load this reference during **Stage 2 (CP-1 Book Visual Bible)**, **Stage 4 (`editorial_plate` / `icon_emblem` / `html_motion` & Gate B.5)**, and **Stage 5 (`CinemaKit` v2 & micro-SFX)**. It is the canonical authoring manual for V4 **Option 2 (`editorial_standard`)** and its `$0` deterministic baseline (**`deterministic_pro`**).

---

## 1. Visual Tiers, Cost Guardrails & Modality Red Lines

| Visual Tier (`project.config.visual_tier`) | Visual API Cost | What Runs | When to Use |
|---|---|---|---|
| **`editorial_standard`** *(V4 default)* | **`~$0.45–$0.85`** / chapter + **`~$0.20`** one-time Book Visual Bible | All Tier 1 (`CinemaKit` v2, obsidian mood canvases, 96 Lucide `SafeIcon`s, Playwright `html_motion`, D-minor SFX, opt-in `gbrp` bloom) **plus** style-locked `gemini-nano-banana-3` RGBA single-plate & multi-layer `editorial_plate` / `icon_emblem` assets + Gate B.5 QA | Default when `GEMINI_API_KEY` is exported and `--no-genmedia` is not set |
| **`deterministic_pro`** *(offline / `$0` mode)* | **`$0.00`** visual API spend | Full Tier 1 (`CinemaKit` v2, obsidian canvases, 96 `SafeIcon`s, Playwright `html_motion`, `ctl_dark_viridis`, D-minor SFX, opt-in `gbrp` bloom); `editorial_plate` / `icon_emblem` degrade cleanly to deterministic `GlassCard + SafeIcon` fallbacks | Offline runs, `--no-genmedia`, `--visual-tier deterministic_pro`, or budget-locked drafts |

### Hard Modality Red Lines
- **100% Deterministic (NEVER GenMedia):** Equations (`Formula` / `morph_formula`), number lines/rulers (`SafeNumberLine`), axes/plots (`SafeAxes`, `mpl_chart`), matrices (`SafeMatrix`), probability squares (`SafeSampleSpace`), D2 workflow swimlanes (`d2_diagram`), HTML rubric/code/trace cards (`html_card`), kinetic title/code-diff stingers (`html_motion`), and **ALL readable text or numbers**.
- **Native `gemini-nano-banana-3` ONLY (`editorial_plate` / `icon_emblem`):** Zero-text architectural/isometric metaphors, concrete domain cutaways, geometric human silhouettes, and transparent object emblems.
- **Zero-GCP / Zero-MCP / Zero-External-SVG Invariant:** All GenMedia calls go straight through `google-genai` (`v1beta`) with `GEMINI_API_KEY` — zero `mcp-genmedia-go`, zero Vertex/GCP setup, zero Docker, zero TeX Live, and zero external `SVGMobject` loading.
- **Chapter Budget Discipline:** Cap editorial plates at **`<= 6` plates per chapter** and **`<= 1` plate per 90s** of runtime; reuse recurring chapter plates across scenes by identical spec hash (`$0` extra generation). Pass `--batch` (`service_tier="flex"`) to `render_assets.py` for **50% off** GenMedia calls when turnaround is non-interactive.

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
- **Surfaces:** 30° isometric matte dark-obsidian architecture (`#06090F`, `#0B111C`, `#0D1117`, `#161B22`) with crisp `1px` specular bevel highlights (`#30363D`).
- **Human figures:** Sleek geometric dark-slate silhouettes with subtle shoulder rim light — **zero uncanny photoreal faces**.
- **Color restraint:** Accents locked exclusively to canonical `_C` hues (`#58C4DD` BLUE, `#83C167` GREEN, `#FFFF00` YELLOW, `#FC6255` RED, `#5CD0B3` TEAL, `#9A72AC` PURPLE).
- **Zero baked typography:** Every prompt appends `STRICT_ZERO_TEXT_CLAUSE` (*"HARD BAN: zero text, zero letters, zero numbers, zero typography, zero labels, zero captions, zero logos, zero watermarks."*).

### `visual_bible.py` CLI Workflow (CP-1 Integration)
```bash
# 1. Bootstrap once per book (~$0.18-$0.20: 3x 2K NB3 plates + $0 deterministic backdrop)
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
*(Other flags: `--workspace <CHAPTER_DIR>` infers `--book-dir` as parent; `--book-id <slug>`; `--force` regenerates all 4 plates; `--dry-run` emits planned prompts & cost at `$0`.)*

---

## 3. Native `gemini-nano-banana-3` Recipes & 5-Stage Unification Baker

All GenMedia synthesis lives in `skills/chapter-to-lecture/scripts/genmedia_assets.py` (invoked by `render_assets.py` for `producer: "editorial_plate"` and `producer: "icon_emblem"`).

### Verified `google-genai` (`v1beta`) Rules
- **Client:** `genai.Client(http_options={"api_version": "v1beta", "timeout": 300_000})`, model `gemini-nano-banana-3`.
- **Banned parameters:** NEVER pass `seed`, `temperature`, `top_p`, or `top_k` (causes HTTP 400 on NB3).
- **Reference conditioning:** Up to `14` reference images (`MAX_NB3_REFERENCE_IMAGES`); by default passes the 3 generated bible plates (`ref_world_isometric`, `ref_metaphor_object`, `ref_human_silhouette`) plus any scene-specific continuity references.
- **Standard sizes & pricing (`NB3_IMAGE_COST_USD`):** `"512"` (`$0.0168`), `"1K"` (`$0.0336`), `"2K"` (`$0.0504`, default), `"4K"` (`$0.1134`), `"8K"` (`$0.3402`), plus `~$0.01` thinking overhead. `--batch` (`service_tier="flex"`) cuts image API cost by **50%**.
- **Custom pixel dimensions:** If using explicit `WIDTHxHEIGHT` (e.g. `"1920x1080"`), route via `generation_config={"image_config": {"image_size": "1920x1080"}}` and omit `aspect_ratio` / `image_size` from `response_format`.

### Recipe A — Single Transparent RGBA Plate / Emblem (`layers: 1`)
- Used for `icon_emblem` (`aspect_ratio: "1:1"`, `image_size: "1K"|"2K"`) or single-plate `editorial_plate` (`aspect_ratio: "4:3"|"16:9"`, `image_size: "2K"`).
- Passes `response_format={"type": "image", "mime_type": "image/png", "background": "transparent", ...}` with `thinking_level="high"`.

### Recipe B — Multi-Layer Pixel-Registered Reveal (`layers: 2..3`)
- Declare `spec.layers` (list of layer descriptions or count `2`–`3`) on an `editorial_plate`.
- Calls NB3 with `mime_type="image/png"` (omitting `"background": "transparent"` so multi-step decomposition works cleanly), iterates `interaction.steps` (`type == "model_output"`), and writes pixel-registered `<asset_id>_layer_0.png .. <asset_id>_layer_N.png` plus flattened `<asset_id>.png` and tight alpha bounding boxes (`alpha >= 16`) into `AssetAnchorsManifest.layers` & `.anchors`.
- **Billing note:** Each returned layer bills separately (`N × $0.0504` at 2K, 50% off with `--batch`) and is logged under `project.json` `telemetry.genmedia_layers_billed`.
- **Scene mounting:** Load base `layer_0` via `frame = self.load_editorial_frame(asset_id, zone=LEFT_ZONE, layer="layer_0", ...)` and reveal subsequent layers pixel-registered via `ov = frame.overlay_layer("layer_1")` (automatically sets `_ctl_parent_card` and `_ctl_ignore_overlap = True` so `verify_frame()` never flags `IoU = 1.00`).

### 5-Stage Deterministic Unification Baker (`genmedia_assets.py`)
Every generated PNG passes through a deterministic NumPy/Pillow baker before Gate B.5 QA and caching:
1. **Black-floor toe clamp & edge cleanup:** Deep near-black background pixels (`RGB < 14`) clamp cleanly to obsidian `#06090F`, stripping gray matte fog and alpha fringe halos.
2. **Luminance ceiling compression:** Ensures highlights stay dark-studio balanced (`peak <= 0.86`, `mean <= 0.34`).
3. **Canonical `_C` hue pull:** Gently pulls accent hues (`25%` blend) toward the nearest canonical `_C` accent hue (`CANONICAL_ACCENT_HUES_DEG`) for palette unity across plates.
4. **Pre-baked inverse saturation compensation (`1.0 / saturation_boost`):** Because `render_scene.py` Step 4 applies `eq=saturation=1.30` (default `project.config.saturation_boost`) to the Manim canvas, pre-compensating baked plates by `1 / 1.30` keeps them **exact `1.00×` true color** in the final video! Both `visual_bible_sha256` and `saturation_boost` are hashed into Node N3c (`compute_asset_spec_hash`) so changing either triggers an automatic rebuild.
5. **Tight alpha bbox extraction:** Computes normalized `[0, 1]` bounding boxes (`alpha >= 16`) into `<asset_id>.anchors.json`.

### `editorial_plate` / `icon_emblem` Storyboard `spec` Shape
```json
{
  "asset_id": "llm_collusion_prism",
  "producer": "editorial_plate",
  "template": null,
  "spec": {
    "prompt": "30-degree isometric dark-obsidian cutaway of two frosted reviewer booths...",
    "aspect_ratio": "4:3",
    "image_size": "2K",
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

## 4. Gate B.5 Automated Cohesion QA & Deterministic Fallback

Every `editorial_plate` and `icon_emblem` runs through **Gate B.5** inside `genmedia_assets.py` (up to **2 critique-guided retries** before clean fallback):

1. **Deterministic NumPy Telemetry (Always On — even with `--skip-vlm-qa`):**
   - Pre-bake sanity: gamut share `>= 0.65`, mean luma `<= 0.62`, RGBA opaque coverage within `[0.02, 0.92]` for transparent cutouts.
   - Post-bake thresholds: canonical `_C` / obsidian gamut share **`>= 0.82`** (`GATE_B5_POST_GAMUT_MIN`), mean luminance **`<= 0.34`** (`GATE_B5_POST_LUMA_MAX`), peak luminance **`<= 0.86`** (`GATE_B5_POST_PEAK_MAX`), and black-floor median **`<= 0.045`** (`GATE_B5_BLACK_FLOOR_MAX`).
2. **Zero-Baked-Text OCR & Side-by-Side VLM Cohesion Audit (`gemini-3.8-flash`, `~$0.002`/call):**
   - Verifies **`0` readable words or numbers** baked into generated pixels (hard fail if any text appears).
   - Compares the candidate side-by-side against `<BOOK_DIR>/visual_bible/style_contact_sheet.png` across 5 binary rubric flags (`bas_obsidian_palette_match`, `bas_accent_restraint`, `bas_no_uncanny_faces`, `dsg_subject_matches_prompt`, `gqm_clean_edges_no_artifacts`) and requires overall **cohesion score `>= 4.0 / 5.0`** (`GATE_B5_COHESION_MIN`).
3. **Critique Retry & Clean Fallback Contract:**
   - On failure, appends the VLM/telemetry critique to the prompt and retries up to 2 times.
   - If still failing — or when `--no-genmedia` / `visual_tier="deterministic_pro"` is active — writes `fallback_used: true` into `<asset_id>.anchors.json`. Inside `scene.py`, `self.load_editorial_frame(asset_id, ...)` checks `self.is_asset_fallback(asset_id)` and renders a crisp deterministic `GlassCard` (zero blank placeholder ever hits the screen).

---

## 5. `CinemaKit` v2, Obsidian Canvases, `SafeIcon` & Kinetic Motion

### 5.1 Obsidian Ambient Mood Canvases (`assets/backgrounds/`)
Four deterministically baked `1920×1080` matte-obsidian radial-vignette + 3.5% dot-matrix canvases ship under `assets/backgrounds/`:
- `obsidian_curiosity.png` | `obsidian_build.png` | `obsidian_derivation.png` | `obsidian_resolution.png`
- `render_scene.py` passes `CTL_AMBIENT_CANVAS=1|0` (default from `project.config.enable_ambient_canvas`), `CTL_SCENE_MOOD=<scene.music_mood>`, and `CTL_RENDER_QUALITY=draft|final`.
- `LectureScene.setup()` loads the matching backdrop via `self.camera.background_image` (tagged `_ctl_is_backdrop = True`, exempt from `IMAGE_BUDGET_EXCEEDED` and `MOBJECT_OVERLAP`). Disable globally via `enable_ambient_canvas=False` or per run via `render_scene.py --no-ambient-canvas`.

### 5.2 Bundled Lucide `SafeIcon` (`96` Curated ISC Icons)
- `SafeIcon(name, *, color="#FFFFFF", size=0.42, stroke_width=2.4, opacity=1.0) -> VGroup`: builds pure Manim `VMobject` paths from `assets/icons/lucide_paths.json` (**96** stroke-only ISC icons — zero external `SVGMobject` loading, `CTL006`-safe!).
- Call `list_icons()` to inspect all 96 supported icon names (including `users`, `building-2`, `scale`, `shield-check`, `bot`, `alert-triangle`, `file-check`, `database`, `book-open`, `monitor`, `anchor`, `git-commit-horizontal`, `message-square-warning`, `git-compare`, `target`, `help-circle`, etc.).
- Inside HTML & motion templates, use the matching Jinja macro: `{{ icon("shield-check", color="#83C167", size=24, stroke_width=2.0) }}`.

### 5.3 Dark-Glass Containers, `EditorialFrame` & Kinetic Easing
- **`StageGlow(radius=2.6, color="#58C4DD", peak_opacity=0.14, rings=5, z_index=-10.0)`**: subtle radial ambient halo behind focal subjects (`_ctl_ignore_overlap = True`).
- **`GlassCard(title, body=None, *, icon=None, eyebrow=None, accent_color="#58C4DD", width=3.8, accent_edge="top", ...)`**: muted `#30363D` structural border with a single semantic accent edge (`"top"` | `"left"` | `"none"`), preventing neon wireframe box-spam.
- **`MetricStatCard(value, label="", *, eyebrow=None, delta=None, icon=None, accent_color="#FFFF00", ...)`**: high-impact metric readout card (supports static string or numeric `SafeDecimal` display).
- **`CalloutBanner(text, *, icon=None, eyebrow=None, subtitle=None, accent_color="#FFFF00", ...)`**: horizontal callout / Pause & Ponder prompt banner.
- **`HeaderBar(title, *, act_label=None, step_index=None, step_total=None, accent_color="#58C4DD", badge_text=None)`** & **`self.swap_header(title, ..., sfx="whoosh_in")`**: consistent top-stage navigation chrome auto-fitted into `TOP_HEADER`.
- **`self.load_editorial_frame(asset_id, *, zone=LEFT_ZONE, layer="layer_0", accent_color="#58C4DD", eyebrow=None, caption=None, fallback_title=None, fallback_subtitle=None, fallback_icon=None)`**: mounts an `EditorialFrame` (dark-glass bezel + optional `StageGlow`) or automatic `GlassCard` fallback when `is_asset_fallback(asset_id)` is true; call `frame.overlay_layer("layer_1")` for pixel-registered multi-layer reveals.
- **Filled-container highlight rule (`CTL015`):** Always highlight `GlassCard`, `MetricStatCard`, `CalloutBanner`, and `EditorialFrame` via border-only `Circumscribe(card.border, fade_out=True)` — never `Indicate(card)`.
- **Kinetic Motion Helpers:**
  - `Ease.out_cubic`, `Ease.in_cubic`, `Ease.out_expo`, `Ease.out_back`, `Ease.in_out_cubic`, `Ease.snap`.
  - `enter(mob, direction=..., scale=0.97, run_time=0.45, rate_func=Ease.out_cubic)`, `exit_mob(mob, ...)`, `stagger_enter(mobs, lag_ratio=0.12, ...)`.
  - `self.wait_to(t_s)`: fast-forwards to an absolute scene timestamp without drift.
  - `self.camera_push(scale=0.92, target=None, caption_safe_bias=True)` & `self.camera_reset()`: subtle caption-safe camera framing moves.

---

## 6. Playwright `html_motion` & Single-Pass `video_overlays.json` Compositing

For crisp deterministic kinetic typography and animated diffs at **`$0` API cost** (zero Node.js / zero Remotion):
- **Templates (`skills/chapter-to-lecture/templates/motion/`):**
  - `act_stinger.html` (`1.6–2.4s`, default `1.8s`): kinetic act title opener (`spec`: `title`, `act_label`, `subtitle?`, `icon?`, `accent_color?`, `duration_s?`, `keyframe_t_s?`; anchors: `stinger_card`, `act_kicker`, `stinger_title`, `icon_badge`).
  - `animated_code_diff.html` (`3.0–5.0s`): smooth line-by-line code/rubric diff animation (`spec`: `title`, `subtitle?`, `language?`, `before_badge?`, `after_badge?`, `before_text`/`after_text` or `hunks[]`, `icon?`, `duration_s?`; anchors: `diff_root`, `header_badge`, `removed_block`, `added_block`).
- **Deterministic Virtual Clock:** `render_assets.py` drives `window.__ctlSetTime(t_s)` frame-by-frame via Playwright CDP JPEG capture into a `30fps` CFR `-an` H.264/bt709 `<asset_id>.mp4` plus a crisp RGBA `<asset_id>.png` keyframe.
- **Draft vs. Final Mounting (`self.mount_video_slot(...)`):**
  - In `draft` (`480p15`), displays the static RGBA keyframe card with subtle framing so draft renders stay fast and `qa_contact_sheet.png` previews the exact slot.
  - In `final` (`1080p30`), records a `VideoOverlaySpec` into `04_scenes/<scene_id>/video_overlays.json`.
- **Single-Pass Step 4 FFmpeg Post-Production (`render_scene.py`):**
  1. `eq=saturation=<saturation_boost>` (Manim canvas only; default `1.30`).
  2. Opt-in `final`-only **planar-RGB (`gbrp`) soft optical bloom** (`--enable-bloom` / `project.config.enable_bloom=True`) — strictly in `gbrp` so YUV chroma never shifts black toward purple!
  3. **`video_overlays.json` compositing** at untouched `1.00×` saturation with rounded-corner alpha feathering (`corner_radius_px`) and smooth fade-in/out frames.
  4. **Obsidian `#030509` edge dip fades** (`--edge-dip-s` / `--edge-fade-in` / `--edge-fade-out`, default `project.config.scene_edge_fade_s = 0.30s`) + canonical `bt709` `yuv420p` H.264 normalization.

---

## 7. D-Minor Studio Micro-SFX Bus (`self.sfx(...)` & `sfx_events.json`)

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
- Emit cues inside `scene.py` via `self.sfx("pop_reveal", offset_s=0.0, volume_db=0.0, beat_id="s01_b05")`. `LectureScene.tear_down()` writes `04_scenes/<scene_id>/sfx_events.json` (`SfxEventManifest`).
- `assemble.py` pre-mixes all SFX cues in NumPy **before** two-pass `-14 LUFS` mastering — preserving `0.000 ms` A/V drift and lossless `-c:v copy` video concat.
- **Built-in Anti-Spam Protection:** Enforces a **`450 ms` refractory spacing** (`SFX_REFRACTORY_MS`; higher-priority cues may replace within `100 ms`), caps non-ponder density at **`<= 12 cues/min`** (`SFX_MAX_EVENTS_PER_MIN`), and deduplicates explicit `chime_ponder` cues within `1.0s` of `assemble.py`'s Pause & Ponder chime (also tuned to **D5 + A5**).
- Disable globally via `project.config.enable_sfx = False` or per assembly via `assemble.py --no-sfx`.
