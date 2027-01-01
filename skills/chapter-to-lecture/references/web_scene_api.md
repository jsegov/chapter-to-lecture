# Co-Equal `WebScene` Engine, V6 3-Theme Tokens & DOM Gate C Reference

Load this reference during **Stage 2 (Storyboard Scene Engine Selection)**, **Stage 4 (`html_motion` & Vendor/Token Asset Pre-Pass)**, and **Stage 5 (`scene_engine: "web"` Authoring, Sharded Rendering & DOM Gate C Repair)**. Every path, global, vendor version, and lint rule below is locked 1:1 to `skills/chapter-to-lecture/assets/themes/*.json`, `skills/chapter-to-lecture/assets/ctl_tokens.json`, `skills/chapter-to-lecture/assets/vendor/manifest.json`, `scripts/ctl_tokens.py`, `scripts/render_assets.py`, `scripts/lint_web_scene.py`, `scripts/render_scene.py`, and `templates/web_scenes/*.html`.

---

## 1. Single Source of Truth: `assets/themes/*.json`, `ctl_tokens.json` v2.0 & `ctl_tokens.py`

Both ManimCE (`lecture_kit._C` via `apply_theme()`) and browser `WebScene`s compile dynamically from the **3 locked V6 `ThemeManifest` JSONs** (`skills/chapter-to-lecture/assets/themes/{warm_chalkboard,engineering_vellum,editorial_broadsheet}.json`, with compiled `warm_chalkboard` default at `skills/chapter-to-lecture/assets/ctl_tokens.json`, `schema_version: "2.0"`), loaded via 100%-stdlib `skills/chapter-to-lecture/scripts/ctl_tokens.py`:

| Section | Canonical Keys (`warm_chalkboard` Default / Light-Paper Variants) | Canonical CSS Variables (`https://ctl.local/tokens.css`) |
|---|---|---|
| **`surfaces`** | `canvas_bg` (`#19231F` / `#F3EFE6` / `#F6F3EC`), `canvas_center`, `canvas_edge`, `surface` (`#202D28` / `#EAE4D7` / `#EDE8DC`), `surface_elevated` (`#25342E` / `#F9F6F0` / `#FAF8F3`), `surface_code` (`#131B18` / `dark_inset` `#1C2126` / `#EFEBE1`), `border`, `border_soft`, `surface_code_border`, `scrim` (`#111815` / `#EAE4D7` / `#EDE8DC`), `text_primary` (`#F2EDE2` / `#1A222D` / `#1B1917`), `code_ink`, `text_muted` (`#BCC2B7` / `#525C6B` / `#5C564D`), `text_on_accent`, `dark_ink` (`#010101`), `thumb_glow_{center,edge}` | `--ctl-bg-canvas`, `--ctl-bg-center`, `--ctl-bg-edge`, `--ctl-surface`, `--ctl-surface-elevated`, `--ctl-surface-code`, `--ctl-border`, `--ctl-border-soft`, `--ctl-border-code`, `--ctl-scrim`, `--ctl-dark-ink`, `--ctl-text-primary`, `--ctl-code-ink`, `--ctl-text-muted`, `--ctl-text-on-accent`, `--ctl-card-bg`, `--ctl-card-bg-elevated`, `--ctl-card-border`, `--ctl-thumb-glow-{center,edge}` |
| **`accents` & `palette`** | 1:1 parity with active-theme `lecture_kit._C` (`warm_chalkboard`: `primary`/`BLUE` `#93D2EC`, `secondary`/`TEAL` `#7AD8C5`, `positive`/`GREEN` `#8DD4A0`, `warning_ink`/`YELLOW` `#F2CF6D`, `negative`/`RED` `#FAA99B`, `tertiary`/`PURPLE` `#CBB3EB`, `orange` `#F5B878`, `pink` `#EFA9CE`; `engineering_vellum`: `#1C4D87`/`#1A6070`/`#1B6B4A`/`#825600` [fill `#E5B72E`]/`#AC2B21`/`#783554`; `editorial_broadsheet`: `#1E4D7B`/`#1B6068`/`#236B48`/`#885404` [fill `#E8BB4A`]/`#B53626`/`#6D3F6B`) | `--ctl-accent-{primary,secondary,positive,warning,warning-fill,negative,tertiary,orange,pink}` + short aliases `--ctl-{blue,yellow,teal,green,red,orange,gold,purple,pink,grey-a..e}` + `--ctl-syntax-*` |
| **`typography`** | `display` / `serif` (`Source Serif 4` / `IBM Plex Sans`), `sans` (`Inter` / `IBM Plex Sans`), `mono` (`JetBrainsMonoNL` / `IBMPlexMono`), `min_body_px_1080p: 24`, `min_mono_px_1080p: 17`, `card_radius_px: 2` | `--ctl-font-display`, `--ctl-font-serif`, `--ctl-font-sans`, `--ctl-font-mono`, `--ctl-min-body-px`, `--ctl-min-mono-px`, `--ctl-card-radius`, `--ctl-polarity`, `--ctl-compositing-mode` |
| **`safe_zones_1080p`** | `width_px: 1920`, `height_px: 1080`, `safe_frame: {x: 69, y: 61, w: 1782, h: 864}`, `caption_safe_y_px: 925` *(matches Manim `SAFE_FRAME.y_min = -2.85` -> `924.75px`, strictly above 14% bottom caption reserve)* | `--ctl-safe-x`, `--ctl-safe-y`, `--ctl-safe-w`, `--ctl-safe-h`, `--ctl-caption-safe-y` |
| **`easings`** | `in_out_cubic`, `out_cubic`, `in_cubic`, `out_expo`, `out_back` cubic-bezier tuples matching `lecture_kit.Ease` | `--ctl-ease-in-out-cubic`, `--ctl-ease-out-cubic`, `--ctl-ease-in-cubic`, `--ctl-ease-out-expo`, `--ctl-ease-out-back` |

**Polarity-Native Plate Blending (`tokens.css`):** Emits `[data-polarity="light_paper"] .ctl-plate-art { mix-blend-mode: multiply; }` (`0.00`-seam paper blending on `engineering_vellum` & `editorial_broadsheet`) and `[data-polarity="dark_matte"] .ctl-plate-art { mix-blend-mode: normal; }` (`chalk_key` RGBA overlays on `warm_chalkboard`).

**Stdlib Helpers (`ctl_tokens.py`):** `load_theme_dict()`, `resolve_theme_id()`, `resolve_theme_dict()`, `theme_sha256()`, `validate_theme_photometry()`, `ttf_has_fvar_table()`, `recommend_theme_for_domain()`, `compile_tokens_dict()`, `load_ctl_tokens()`, `render_css_variables()`, `all_token_hex_colors()`, `tokens_sha256()`, `load_vendor_manifest()`, `vendor_sha256()`, `web_kit_sha256()`, `verify_vendor_manifest()`.

---

## 2. Offline Virtual Origin (`https://ctl.local/**`) & Zero-Network Guarantee

`PlaywrightCardRenderer._install_ctl_virtual_route()` intercepts every browser request in `render_motion()`, `render_web_scene()`, `render_web_scene_sharded()`, and `render_static_viewport()` with **zero open TCP port** and **strict path-traversal checks** (`resolved.is_relative_to(root)`):

| Virtual URL | Backing Local Source | Notes |
|---|---|---|
| `https://ctl.local/index.html` | Rendered HTML string in memory | Fixes `file://` ESM CORS for `three.module.js` |
| `https://ctl.local/tokens.json` | Compiled active theme tokens JSON | Active V6 theme tokens (`warm_chalkboard` default) |
| `https://ctl.local/tokens.css` | `ctl_tokens.render_css_variables(theme)` | Dynamic `:root { --ctl-*: ...; }` + polarity blend rules |
| `https://ctl.local/fonts/<file>` | `<PLUGIN_ROOT>/assets/fonts/<file>` | **25** bundled static SIL OFL `.ttf` fonts (`CMU Serif`, `Inter` incl. `Inter-Black`, `JetBrainsMonoNL`, `Source Serif 4`, `IBM Plex Sans`, `IBM Plex Mono`; zero `fvar` / zero CJK `.ttf`) |
| `https://ctl.local/vendor/<subpath>` | `<PLUGIN_ROOT>/skills/chapter-to-lecture/assets/vendor/<subpath>` | Pure-MIT/ISC offline JS/CSS/KaTeX `.woff2` bundles |
| `https://ctl.local/icons/<file>` | `<PLUGIN_ROOT>/assets/icons/<file>` | Bundled Lucide ISC icon definitions (`96` icons) |
| `https://ctl.local/backgrounds/<file>` | `<PLUGIN_ROOT>/assets/backgrounds/<file>` | **12** themed ambient mood canvases (`{warm_chalkboard,engineering_vellum,editorial_broadsheet}_{curiosity,build,derivation,resolution}.png`) |
| `https://ctl.local/scene/<subpath>` | `<scene_dir>/<subpath>` | Per-scene compiled PNG/assets (when `scene_dir` set) |
| `https://ctl.local/workspace/<subpath>` | `<workspace_dir>/<subpath>` | Workspace JSON/visual bible reads (enables Stage 2b `experiments/<id>.json`) |
| **Any other host / origin** | **`route.abort()`** | Hard offline guarantee — zero external CDN, font, or API traffic |

*(Static `html_card` captures via `render_card()` remain 100% backward-compatible with transparent rounded-corner `omit_background=True` capture: `_base_card.html` enforces `border-radius: max(var(--ctl-card-radius), 2px)` so pixel `(0, 0)` always retains `alpha == 0` at `dpr >= 2`.)*

---

## 3. Pure-MIT/ISC Offline Vendor Pack (`skills/chapter-to-lecture/assets/vendor/`)

- **License & Size Invariant:** **100% OSI-approved MIT & ISC only** (`allowed_licenses = ["MIT", "ISC"]`), **`~2.31 MiB` total** (`<= 3.0 MiB` hard CI & `doctor.py --full` cap), **zero GSAP** (non-OSI Webflow Standard License banned), **zero CDN**, and **zero Node.js / npm required on user machines**.
- Every file is checked into `skills/chapter-to-lecture/assets/vendor/` alongside upstream `LICENSE.txt` files and SHA-256 checksums in `manifest.json` (audited by CI, `doctor.py --full` `bundled_v5_webscene_assets`, and `tests/test_plugin_manifests.py`).

| Subdir | Package & Pinned Version | License | Included Runtime Files |
|---|---|---|---|
| `d3/` | `d3` `7.9.2` | **ISC** | `d3.min.js`, `LICENSE.txt` |
| `observable-plot/` | `@observablehq/plot` `0.6.19` | **ISC** | `plot.umd.min.js`, `LICENSE.txt` |
| `flubber/` | `flubber` `0.4.2` | **MIT** | `flubber.min.js`, `LICENSE.txt` |
| `katex/` | `katex` `0.19.6` | **MIT** | `katex.min.js`, `katex.min.css`, `fonts/*.woff2` (`.woff2` only), `LICENSE.txt` |
| `roughjs/` | `roughjs` `4.6.6` | **MIT** | `rough.js`, `LICENSE.txt` |
| `xterm/` | `@xterm/xterm` `6.0.0` | **MIT** | `xterm.js`, `xterm.css`, `LICENSE.txt` |
| `three/` | `three` `0.188.0` | **MIT** | Self-contained ESM `three.module.js`, `LICENSE.txt` |
| `ctl/` | `chapter-to-lecture/web_lecture_kit` `1.0.0` | **MIT** | First-party `web_lecture_kit.js`, `LICENSE.txt` |

---

## 4. `WebLectureKit` (`web_lecture_kit.js`) & Seam B Dual-Mode Contract

Include `<script src="https://ctl.local/vendor/ctl/web_lecture_kit.js"></script>` (auto-loaded by `_base_web_scene.html`). It exposes `window.WebLectureKit` and alias `window.ctl`.

### 4.1 Seam B Frozen Globals (Injected via `page.add_init_script` Before `<script>`)
- **`window.__ctlMode`:** `"render"` during Playwright MP4 rendering, or `"interactive"` inside Stage 6b `05_output/explorable.html` widgets.
- **`window.__ctlTokens`:** Frozen compiled active-theme tokens object (`ctl.tokens()`, `ctl.color("PRIMARY")`, `ctl.color("BLUE")`, `ctl.themeId()`, `ctl.isLight()`).
- **`window.__ctlData`:** Frozen scene data payload resolved from `web_scene_spec` (`spec["data"]` / `spec["data_ref"]` / `experiment_ref`; accessed via `ctl.data()`). Zero hardcoded domain numbers in templates!
- **`window.__ctlAnchors`:** Scene `03_audio/<scene_id>_audio_manifest.json` cues, beats, `total_scene_duration_s`, and `words[]` (`ctl.anchors()`, `ctl.at(cueId, fallbackS?)`, `ctl.wordTime(phrase, beatIdOrOpts?, occurrence?, edge?, fallbackS?)`, `ctl.beatRange(beatId)`, `ctl.duration()`).

### 4.2 Virtual Clock, Sidecars & Reusable Widget Interface
- **Async Virtual Clock:** Playwright drives every frame via:
  ```js
  await Promise.resolve(window.__ctlSetTime(t_s));
  ```
  Templates using `@xterm/xterm` (`term.write(..., cb)`) or multi-pass DOM updates return a Promise ending in `await ctl.flush()` (2× `requestAnimationFrame` settle) so captures never race paint.
- **Sidecar Parity (`assemble.py`):**
  - `ctl.sfx(cueName, offsetS, volumeDb=0.0, beatId=null)` schedules any of the 8 bundled D-minor SFX cues (`450 ms` refractory spacing, priority bypass for `chime_ponder`/`bloom_formula`/`thud_alert`); Playwright collects `window.__ctlCollectSfx()` into `04_scenes/<scene_id>/sfx_events.json`.
  - `window.__ctlBeatOffsets()` emits exact planned durations from `window.__ctlAnchors` (`has_overrun: false`) into `04_scenes/<scene_id>/actual_beat_offsets.json`.
- **Reusable Dual-Mode Widget Registry (`window.__ctlWidget`):**
  - Interactive-eligible templates (`data_morph_katex.html`, `trace_stream_panel.html`, `eval_harness_replay.html`, `sim_playground_canvas.html`, `world_map_flyin.html`, `normal_relight_stage.html`) register:
    ```js
    ctl.registerWidget({
      id: "data_morph_katex",
      renderState(containerEl, state, tokens) { ... },
      setTime(t, data, anchors) { ... },
      mountInteractive(containerEl, opts) { ... },
    });
    ```
  - Enables Stage 2b Computed-Truth replays (`renderState`) and Stage 6b standalone `explorable.html` (`mountInteractive`) with zero adapter rewrites.
- **Deterministic Helpers:** `ctl.ease` (`linear`, `in_out_cubic`, `out_cubic`, `in_cubic`, `out_expo`, `out_back`, `snap`), `ctl.clamp`/`clamp01`/`lerp`/`invLerp`/`smoothstep`, `ctl.progress(t, startS, endS, ease)`, `ctl.segment(t, startS, durS, ease)`, `ctl.createTimeline()` (`.add()` / `.to()` / `.seek(t)`), `ctl.mulberry32(seed)` (deterministic PRNG), `ctl.roughSvg(svgEl, seed)` (forces explicit integer `{ seed }`), `ctl.renderMath(el, tex, opts)` / `ctl.renderMathToString(tex, opts)`.

---

## 5. Ten Theme-Native Tier-A Archetypes + Tier-B Freeform `scene.html`

All 10 bundled templates live in `skills/chapter-to-lecture/templates/web_scenes/`. Every child extends `_base_web_scene.html`, consumes active-theme CSS variables (`--ctl-*`, zero hardcoded dark-void hexes), stamps `[data-no-overlap]` on all titles/callouts/HUD panels, and binds `window.__ctlData` / `window.__ctlAnchors`:

| # | Archetype (`web_scene_template`) | Vendored Stack | Render Policy | Key `window.__ctlData` / `spec` Fields & Theme Polarity Behavior |
|---:|---|---|---|---|
| **1** | `_base_web_scene.html` *(base)* | `ctl/web_lecture_kit.js`, `tokens.css`, 25 static `.ttf` | Base layout | Mounts `#scene-root[data-theme][data-polarity]`, theme substrate (green-slate patina / 5mm vellum grid / cotton tooth), `16:9` / `9:16` / interactive scaling, `__ctlSetTime` & SFX hooks |
| **2** | `world_3d_orbit.html` | `three.module.js` (WebGL2) + `ShaderMaterial` (`uIsLight`) | **1-worker** (`uses_webgl=true`); opaque 720p AA canvas + 1080p DOM HUD (`~3.56 fps`) | `mode_3d`/`scene_mode`, `surface`, `nodes[]`, `pins[]`, `azimuth_*`, `elevation_*`, `radius_*`, `metric_*`; reads `threejs_bg_hex`/`threejs_fog_hex` & `uIsLight` (`1.0` for `mix` blend on light paper vs `0.0` additive grid on `warm_chalkboard`) |
| **3** | `data_morph_katex.html` *(widget)* | `d3.min.js`, `plot.umd.min.js`, `flubber.min.js`, `katex.min.js`, seeded `rough.js` | **4-worker 2D sharded** (`~29 fps`) | `bars[]`, `samples[]`, `bands[]` (parameterized calibration rail), `rail_min`/`rail_max`, `value_start`/`end`, `formula_tex`, `formula_note`, `rough_seed` |
| **4** | `terminal_notebook_replay.html` | `@xterm/xterm 6.0.0`, Pygments HTML | **4-worker 2D sharded**; async `await __ctlSetTime` + `ctl.flush()` | `cell_title`, `language`, `diff_lines`, `terminal_lines[]` (`>= 17px` mono, `<= 66×24`), `confusion_matrix`, `kpis[]`; styled purely from `--ctl-surface-code` + `--ctl-code-ink` (supporting `engineering_vellum` `dark_inset` `#1C2126`!) |
| **5** | `trace_stream_panel.html` *(widget)* | `d3.min.js`, `katex.min.js`, Lucide inline SVG | **4-worker 2D sharded** (`~25–29 fps`) | `traces[]` (`PASS`/`FAIL`/`SPLIT` + quote highlights), `metric_name`, `metric_caption`, `formula_tex`, `icon` |
| **6** | `act_stinger_v2.html` | `ctl/web_lecture_kit.js`, Lucide inline SVG | **1-worker** (`1.8–4.0s`) | Full-bleed (`bezel=False`, zero double-bezel!) kinetic act opener: `act_label`, `kicker`, `title`, `subtitle`, `icon`, `accent_hex`, `duration_s` |
| **7** | `eval_harness_replay.html` *(widget)* | `d3.min.js`, `katex.min.js` | **4-worker 2D sharded** | Rolling 3-row trace log above `925px`, live 2×2 confusion matrix, data-bound `scale_bands` gauge, quote-clash spotlight |
| **8** | `sim_playground_canvas.html` *(widget)* | `<canvas>`/`SVG`, `katex.min.js` | **4-worker 2D sharded** | Deterministic parameter-sweep playground (`series`, `metrics`, `parameters`) with interactive slider in `explorable.html` |
| **9** | `world_map_flyin.html` *(widget)* | `ctl/web_lecture_kit.js`, CSS `translate3d`/`scale` | **4-worker 2D sharded** | 4K Campus Map fly-in/fly-out (`zoom <= 2.42×`), `.ctl-plate-art` (`multiply` on light paper / `normal` on chalk), `district_beacons` / `skyway_bezier` |
| **10** | `normal_relight_stage.html` *(widget)* | 2D `<canvas>` (`uses_webgl: false`) | **4-worker 2D sharded** | `$0`/frame matte studio normal relighting (`ambient >= 0.84` chalk / `>= 0.90` light paper, `specular 0.08`/`0.04`) |
| **Tier B** | `04_scenes/<scene_id>/scene.html` *(workspace)* | Extends `_base_web_scene.html` or standalone offline HTML | Auto-sharded 2D or 1w WebGL2 | Bespoke chapter hero scenes authored in workspace; gated strictly by polarity-aware `WCTL001`–`WCTL008` + DOM Gate C |

### Storyboard Declaration (`scene_engine: "web"`)
```json
{
  "scene_id": "scene_08_calibration_and_replay",
  "scene_index": 8,
  "act": "act5_scale_nuance",
  "scene_engine": "web",
  "visual_modality": "web_scene",
  "web_scene_template": "data_morph_katex",
  "web_scene_spec": {
    "kicker": "OPERATIONAL SCALE",
    "title": "From Pairwise Verdicts to Calibrated Reliability",
    "data": {
      "value_start": 0.48,
      "value_end": 0.78,
      "rail_min": 0.0,
      "rail_max": 1.0,
      "bands": [
        {"label": "Rough Draft", "lo": 0.0, "hi": 0.4, "color": "#FAA99B"},
        {"label": "Moderate", "lo": 0.4, "hi": 0.6, "color": "#F5B878"},
        {"label": "Judge-Ready", "lo": 0.7, "hi": 1.0, "color": "#8DD4A0"}
      ],
      "formula_tex": "\\kappa = \\frac{P_o - P_e}{1 - P_e}",
      "rough_seed": 42
    }
  },
  "explorable_widget": "data_morph_katex"
}
```
*(Tier-A scenes compile automatically into `04_scenes/<scene_id>/.web_build/index.html` during `render_scene.py`; Tier-B scenes live directly at `04_scenes/<scene_id>/scene.html`.)*

---

## 6. Sharding Policy, WebGL2 SwiftShader Guard & Step-4 Stream Parity

- **Duration Caps (`render_assets.py`):** `MOTION_MAX_DURATION_S = 45.0` for `html_motion` overlay slots (`0.5s..45.0s`); full `WebScene`s rendered via `render_web_scene()` / `render_web_scene_sharded()` support up to **`600.0s`**.
- **2D Sharding vs. 1-Worker WebGL2 Guard (`render_web_scene_sharded()`):**
  - **WebGL2 (`uses_webgl == True`**, detected via archetype metadata, `data-webgl="true"`, `WebGLRenderer`, or `getContext('webgl2')`): **forced to `workers = 1`**. SwiftShader Vulkan already saturates 4 vCPUs; multi-worker spawning incurs 4× shader compilation overhead. Render WebGL into an **opaque 720p AA canvas** (`alpha: false`) CSS-upscaled to `1920×1080` beneath crisp native 1080p DOM HUD pins (`~3.56 fps`, `4.3×` faster than native 1080p transparent WebGL).
  - **2D scenes (`duration_s > 10.0` and `max_workers > 1`):** spawns `W = min(max_workers, os.cpu_count() or 1, max(1, total_frames // 90))` processes (default `project.config.web_scene_workers = 4`) via top-level picklable `_render_web_shard_worker` (macOS `spawn` + Linux safe), capturing contiguous frame slices `[f_start, f_end)` to `crf=14, preset=ultrafast, g=30` shard MP4s and concatenating losslessly before Step 4 (~`29 fps` on 4 vCPUs).
  - **Short 2D scenes (`<= 10.0s`) or `workers == 1`:** direct single-process CDP → FFmpeg pipe.
- **Step-4 Normalization & Lossless `-c:v copy` Parity (`render_scene.py`):**
  - `_resolve_scene_engine()` dispatches `scene_engine == "web"` (or `scene.html` when `scene.py` is absent) through static `WCTL001`–`WCTL008`, N4 cache check (`scene_engine="web"`, `theme_sha256`, `web_kit_sha256`, `tokens_sha256`, `data_payload_sha256`), Playwright capture + runtime DOM Gate C, and Step-4 FFmpeg normalization at **`saturation=1.00`** (preserving exact active-theme hex fidelity), **Bloom OFF (`enable_bloom=False`)**, theme-matched `0.25s` edge dip fades (`#19231F` / `#F3EFE6` / `#F6F3EC`), and canonical `bt709` `yuv420p` `libx264 High@4.1` `timescale=30000`.
  - Mixed Manim CE + `WebScene` chapters pass `assemble.py` `check_stream_parity()` with **`used_stream_copy == true`**!

---

## 7. Dual-Stage Web Gate C (`lint_web_scene.py`)

### Stage 1 — Static WebScene Linter (`WCTL001`–`WCTL008`, 100% Stdlib Top-Level!)
Runs standalone (`uv run --no-project python "$SCRIPTS/lint_web_scene.py" "<scene.html>" [--audio-manifest <path>] [--theme <theme_id>] [--json]`) AND automatically via `hooks.json` (`lint_scene.py --hook` delegates `04_scenes/<scene_id>/scene.html` directly to `lint_web_scene.lint_web_file()`):

| Rule | Severity | Enforced Static Check |
|---|---|---|
| **`WCTL001`** | `ERROR` | Ban non-deterministic JS (`Math.random()`, `Date.now()`, `new Date()`, `performance.now()`, `crypto.getRandomValues()`, `crypto.randomUUID()`) and unseeded `rough.*` calls (must pass explicit integer `{ seed: <int> }` or use `ctl.roughSvg(svg, seed)`). |
| **`WCTL002`** | `ERROR` | Ban external network URLs (`http://`, `https://`, protocol-relative `//`) outside `https://ctl.local/` and W3C XML/SVG/MathML namespaces; ban `fetch()`, `XMLHttpRequest`, `WebSocket`, `EventSource` to non-`ctl.local` origins. |
| **`WCTL003`** | `ERROR` | Ban wall-clock timers & implicit animations (`requestAnimationFrame` loops outside `ctl.flush()`, `setInterval`, `setTimeout`, CSS `@keyframes`/`animation:`/`transition:`, `d3.transition()`). |
| **`WCTL004`** | `ERROR` | Require `window.__ctlSetTime` definition, root `#scene-root` or `#motion-root`, and active V6 `ctl_tokens` inclusion (`https://ctl.local/tokens.css` or `--ctl-bg-canvas`); hard-ban removed legacy CSS custom properties and legacy dark-void hexes! |
| **`WCTL005`** | `ERROR` *(off-palette hex: `WARNING`)* | **Polarity- & selector-aware background/contrast guard:** bans remote web fonts (`@import`/`@font-face` outside `ctl.local`); on `dark_matte` (`warm_chalkboard`) rejects pure-white `#FFFFFF` glare background overrides; on `light_paper` (`engineering_vellum`/`editorial_broadsheet`) accepts `#F3EFE6`/`#F6F3EC` paper canvases while rejecting dark-void backgrounds (explicitly permitting recessed `.code-frame`/`#xterm-container` `dark_inset` `#1C2126` panels); warns on hardcoded hex literals outside the active theme palette. |
| **`WCTL006`** | `ERROR` | Standalone & ASCII typography hygiene (`L11`/`CTL016`/`CTL020` parity): ban `"Chapter N"`, `"page N"`, `"Figure N"`, `"Further Reading"`, `"study sheet"`, and raw ASCII `<=`, `>=`, `!=`, `->`, `<-`, `<->`, `=>` inside visible non-`<code>`/`<pre>` text nodes (use Unicode `≤`, `≥`, `≠`, `→`, `←`, `↔`, `⇒` or KaTeX). |
| **`WCTL007`** | `ERROR` | Validate every `ctl.at("cue_id", ...)` / `WebLectureKit.at("cue_id", ...)` and `data-cue="cue_id"` against `03_audio/<scene_id>_audio_manifest.json` cues (when manifest is present). |
| **`WCTL008`** | `ERROR` | WebGL2 SwiftShader guard: ban `new THREE.WebGLRenderer({ ... alpha: true ... })` and ban `UnrealBloomPass` (must use opaque 720p AA canvas + 1080p DOM HUD; bloom is permanently disabled in V6). |

### Stage 2 — Runtime DOM Geometry & Seek Determinism Audit (`run_dom_gate_c()`)
Runs inside Playwright before closing the page (`04_scenes/<scene_id>/web_gate_c_report.json` + mirrored `geometry_report.json`; lazy-imports `numpy`/`PIL` inside the function only):
1. **Sampled Timestamps:** `t = 0.0`, every `cue_s + 0.35`, `0.5 * duration_s`, and `max(0.0, duration_s - 0.1)`.
2. **`DOM_OVERFLOW`:** `root.scrollWidth <= root.clientWidth + 1` and `root.scrollHeight <= root.clientHeight + 1`.
3. **`CAPTION_ZONE_INTRUSION`:** Every visible `[data-no-overlap], [data-hud], [data-callout], h1, h2, .katex-display` satisfies `rect.bottom <= (925 / 1080) * height_px` (`<= 925px` at `1080p`).
4. **`DOM_OVERLAP`:** Pairwise visible `[data-no-overlap]` elements (excluding ancestor/descendant pairs) satisfy **`IoU <= 0.02`** and **`IoMin <= 0.05`**.
5. **`TYPOGRAPHY_FLOOR`:** Computed `fontSize >= 24px` (scaled by `height_px / 1080`) on body text (`.ctl-body`, `p`, `.callout-label`) and **`>= 17px`** on monospace (`.xterm`, `code`, `pre`).
6. **`SEEK_NONDETERMINISM`:** Two-pass scrub `0.0 -> 0.9 * duration_s -> 0.5 * duration_s` (PNG A) vs identical repeat (PNG B): asserts **`p99.9 pixel diff <= 2`** and **`mean pixel diff <= 0.15`**.

---

## 8. WebScene RITL-DOC Repair Recipes

1. **`WCTL001` (`Math.random` / unseeded `rough.*`):** Replace `Math.random()` with `const rng = ctl.mulberry32(42)` and wrap SVG sketching with `ctl.roughSvg(svgEl, 42)` (or pass explicit integer `{ seed: 42 }`).
2. **`WCTL003` (CSS `transition` / `d3.transition()`):** Drive all positions, opacities, and SVG path morphs deterministically from `t` inside `window.__ctlSetTime(t)` using `ctl.progress(...)` / `ctl.createTimeline()` + `flubber.interpolate(...)`.
3. **`CAPTION_ZONE_INTRUSION` (`rect.bottom > 925px`):** Constrain `#scene-root` inner content padding (`padding-bottom >= 160px` at 1080p) so every visible HUD, formula, and callout stays cleanly above `y = 925px`.
4. **`DOM_OVERLAP` (`IoU > 0.02` on `[data-no-overlap]`):** Separate projected 3D pins or callout labels with explicit layout slots / clamping boxes, and verify `rough.js` highlight rings do not collide with calibration rail labels.
5. **`SEEK_NONDETERMINISM` (`p99.9 diff > 2`):** Never accumulate state across calls to `__ctlSetTime(t)` (`x += dx`); always compute full scene state as a pure function of `t` (for `@xterm/xterm`, call `term.reset()` and replay lines `<= t`, then `await ctl.flush()`).
6. **`WCTL008` (WebGL2 SwiftShader slowness or error):** Construct `new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, preserveDrawingBuffer: true })` at `1280×720` (`style="width:1920px;height:1080px"`), set `scene.background = new THREE.Color(ctl.tokens().sub_engines.threejs_bg_hex)` (`#19231F` / `#F3EFE6` / `#F6F3EC`), pass `uIsLight` for ground grid blending, and omit `UnrealBloomPass`.
