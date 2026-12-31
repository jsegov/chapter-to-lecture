# Changelog

All notable changes to `chapter-to-lecture` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

#### Tier 1 (`deterministic_pro` — `$0` Visual Polish & `CinemaKit` v2)
- **Bundled Obsidian Ambient Mood Canvases (`assets/backgrounds/`):** 4 deterministically generated `1920×1080` matte-obsidian radial-vignette + 3.5% dot-matrix canvases (`obsidian_{curiosity,build,derivation,resolution}.png`) loaded automatically via `LectureScene.setup()` (`CTL_AMBIENT_CANVAS`, `CTL_SCENE_MOOD`, `CTL_RENDER_QUALITY`; opt-out via `--no-ambient-canvas` or `enable_ambient_canvas=False`).
- **96 Curated ISC Lucide Vector Icons (`assets/icons/lucide_paths.json`):** Zero-SVG-load `SafeIcon(name, ...)` / `list_icons()` pure Manim `VMobject`s (`CTL006`-safe) plus matching Jinja `{{ icon(...) }}` macro inside HTML card and motion templates (with `assets/icons/LICENSE-Lucide-ISC.txt` and `THIRD_PARTY_NOTICES.md` attribution).
- **`CinemaKit` v2 Components & Kinetic Motion (`lecture_kit.py`):** `StageGlow`, `GlassCard`, `MetricStatCard`, `CalloutBanner`, `HeaderBar`, `EditorialFrame` (with pixel-registered `overlay_layer(...)` auto-exempt from overlap QA), `Ease.*` curves (`out_cubic`, `in_cubic`, `out_expo`, `out_back`, `in_out_cubic`, `snap`), `enter`, `exit_mob`, `stagger_enter`, and `LectureScene` helpers `swap_header`, `wait_to`, `camera_push`, `camera_reset`, `load_editorial_frame`, `is_asset_fallback`, `mount_video_slot`, and `sfx`.
- **Upgraded HTML Cards & Matplotlib Charts:** Inset-only `#card-root` dark-glass shadows in `templates/_base_card.html`, plus dark-obsidian `ctl_dark_viridis` colormap and `masked_hatch` heatmap support in `render_assets.py`.
- **Single-Pass Step 4 Post-Production (`render_scene.py`):** Applies `eq=saturation`, opt-in `final`-only planar-RGB (`gbrp`) soft optical bloom (`--enable-bloom`, zero YUV purple black-floor shift), untouched `1.00×` `video_overlays.json` compositing, and obsidian `#030509` edge dip fades (`--edge-dip-s` / `--edge-fade-in` / `--edge-fade-out`, default `0.30s`) while preserving lossless `-c:v copy` stream parity.
- **D-Minor Studio Micro-SFX Bus (`assets/sfx/`, `assemble.py`):** 8 deterministically synthesized `48 kHz` D-minor cues (`whoosh_in`, `whoosh_out`, `tick_soft`, `pop_reveal`, `bloom_formula`, `chime_ponder` [D5+A5], `thud_alert`, `lock_click`) + D5+A5 Pause & Ponder chime pre-mixed in NumPy before `-14 LUFS` mastering (`450 ms` refractory spacing, `<= 12 cues/min` cap, `--no-sfx` override).
- **Visual-Cadence Linter (`lint_storyboard.py` `L12`) & AST Parity (`lint_scene.py`):** Warning-only `L12a`–`L12c` anti-box-spam / static-freeze / monotone text-wall checks, `L11` scanning of `html_motion` and `editorial_plate`/`icon_emblem` `fallback_card` text, and `CTL005`/`CTL012`/`CTL014`/`CTL015`/`CTL016` support for all `CinemaKit` v2 constructors.

#### Tier 2 (`editorial_standard` — `BookVisualBible`, Native `gemini-nano-banana-3` & Playwright `html_motion`)
- **Book-Level Style Lock (`visual_bible.py` & `BookVisualBible`):** One-time per-book 4-plate `obsidian_isometric_minimal` reference pack (`ref_world_isometric`, `ref_metaphor_object`, `ref_human_silhouette`, deterministic `ref_backdrop_texture`) + CP-1 `style_contact_sheet.png`, `--init-book` / `--approve` / `--regenerate` / `--dry-run`, linked via `book_memory.json.visual_bible_ref`.
- **Native `gemini-nano-banana-3` Editorial Plates & Gate B.5 QA (`genmedia_assets.py`, `render_assets.py`):** Single RGBA and 2–3 layer pixel-registered `editorial_plate` / `icon_emblem` synthesis via `GEMINI_API_KEY` (`v1beta`, zero GCP/MCP, `--batch` 50% `flex` tier, `--no-genmedia` `$0` fallback), 5-stage deterministic unification baker (pre-baking `1 / saturation_boost`), and Gate B.5 automated QA (`0` OCR words, NumPy gamut/luma/black-floor telemetry, side-by-side `gemini-3.8-flash` VLM cohesion `>= 4.0/5.0`, max 2 retries -> deterministic `GlassCard` fallback).
- **Playwright `html_motion` Deterministic Clips (`templates/motion/`):** `$0` local CDP virtual-clock (`window.__ctlSetTime`) capture for `act_stinger.html` and `animated_code_diff.html` into `30fps` CFR H.264/bt709 MP4 + RGBA keyframes, mounted via `mount_video_slot(...)` and `video_overlays.json`.
- **Schemas, Docs & Manifest Hygiene:** Added `BookVisualBible`, `VideoOverlayManifest`, `SfxEventManifest`, V4 `ProjectConfig` fields (`visual_tier`, `enable_ambient_canvas`, `enable_bloom`, `enable_sfx`, `scene_edge_fade_s`), progressive-disclosure guide `skills/chapter-to-lecture/references/visual_craft_and_genmedia.md`, `build_tier1_assets.py`, updated `AGENTS.md` (`< 10,000` bytes), `SKILL.md`, reference docs, `.gitignore`, CI WAV allowlist, and expanded `tests/test_plugin_manifests.py`.

## [0.1.0] - 2026-12-31

First public open-source release of **Chapter-to-Lecture** — a native Antigravity Plugin that converts textbook chapter photos or PDFs into standalone 18–26 minute 3Blue1Brown-style YouTube lecture videos 100% locally.

### Added

#### Native Antigravity Plugin Packaging & Diagnostics
- Native plugin manifests (`plugin.json` and `.claude-plugin/plugin.json`), root `hooks.json`, `rules/AGENTS.md` always-on guardrails (`< 10,000` bytes), and progressive-disclosure playbook (`skills/chapter-to-lecture/SKILL.md` + `references/`).
- Zero standalone CLI (`[tool.uv] package = false`), zero Docker, and zero TeX Live: helper scripts execute via `uv run` inside an upgrade-safe persistent cache venv (`UV_PROJECT_ENVIRONMENT`) outside `$PLUGIN_ROOT`.
- Environment diagnostics (`doctor.py`) with 100% stdlib `--preflight`, offline-safe `--full --allow-missing-api-key` for Stages 0–2, and automatic Chrome / Microsoft Edge / Playwright `chromium-headless-shell` detection.

#### TeX-Free ManimCE `v0.22.1` + Typst Engine (`lecture_kit.py`)
- `Formula` and `morph_formula` powered by `manim[typst]==0.22.1` and `tex2typst` with labeled `{{ expr : label }}` semantic coloring and smooth part-by-part morphing.
- All 10 TeX-free `Safe*` wrappers (`SafeAxes`, `SafeNumberLine`, `SafeBarChart`, `SafeDecimal`, `SafeInteger`, `SafeVariable`, `SafeMatrix`, `SafeBraceLabel`, `SafeTitle`, `SafeBullets`, `SafeLabeledDot`, `SafeGraph`, `SafeSampleSpace`) plus `DARK_INK` (`#010101`) contrast guard.
- `AnchorOverlayCard.trace_route(...)` for arc-length-parameterized orthogonal D2 route tracing (`UpdateFromAlphaFunc(..., introducer=True)`), preserving exact 90° corners with zero chamfering and pixel-locked leading dot sync.
- `AudioTimeline`, `StageManager`, `SafeZone` layout zones, and automatic per-beat bounding-box geometry auditing (`geometry_report.json`).

#### Architecture B Hybrid Asset Compiler (`render_assets.py`)
- Playwright browser renderer (reusing local Chrome or Edge) compiling 5 dark-mode HTML card templates (`trace_review_card`, `rubric_diff_card`, `code_card`, `ui_mockup_card`, `comparison_card`) with optional muted `.card-citation` footers.
- `d2lang` TALA swimlane diagrams and 300 DPI Matplotlib/Seaborn dark charts compiled into SHA-256 cached 3× transparent RGBA PNGs + normalized `anchors.json` and `routes`.

#### Audio-First Narration, QA, Alignment & Cached Music (`tts_align.py`, `music_bed.py`)
- Gemini 3.8 Flash TTS (`gemini-3.8-flash-tts`) with automatic book-wide **`Whiteboard Peer Educator`** Voice Design (`whiteboard-peer` persisted in `voice_config.json`; offline fallback `Sadaltager`) and multi-beat Goldilocks chunking.
- 5-point Audio QA with Check #4b acoustic boundary-speech guard (`<= 0.60s`), `<= -36 dBFS` adaptive RMS silence-valley beat splitting, and frame-quantized (`30fps`) word alignment.
- Persistent one-time cached `lyria-4` ambient mood stems (`curiosity`, `build`, `derivation`, `resolution`) reused across lectures at `$0` (or `--no-music`).

#### Standalone YouTube V3.1 Pedagogy & Deterministic Guardrails
- End-to-end Stage 0–6 HITL workflow (`prep_photos.py`, `$0` host native vision Stage 1, mandatory CP-1 outline review, optional CP-2 `480p15` draft + 3×3 contact sheets, CP-3 delivery & surgical single-scene edits).
- Storyboard linter (`lint_storyboard.py`, `L01`–`L11`) enforcing 18–26 min standalone lectures, Closure Principle, 4-Beat Causal Link Law, Formula -> Plain-Intuition Double-Read, Operational Scale Calibration, No Unpacked Name-Drops, anti-slide-deck caps, and zero spoken book credits or `"Further Reading"` end cards.
- Deterministic 100% stdlib `PostToolUse` scene AST hook (`lint_scene.py`, `CTL001`–`CTL016`):
  - `CTL001`–`CTL012`: ManimGL bans, hidden TeX bans, raw-string LaTeX, `LANCZOS` ban, `ImageMobject` grouping/morphing, `SVGMobject` ban, sandbox safety, `DARK_INK`, audio manifest & asset/route parity.
  - `CTL013`: Orthogonal D2 route `TracedPath` corner-chamfer ban (enforces `card.trace_route(...)`).
  - `CTL014`: CMU Serif Greek Unicode glyph guard.
  - `CTL015`: Filled-container `Indicate(...)` dark-glass washout guard.
  - `CTL016`: On-screen visual standalone self-containment leak guard.

#### Lossless Mastering, Caching & Open-Source Hygiene
- Isolated `draft_480p15` / `final_1080p30` render caches (`render_scene.py`), SHA-256 DAG surgical rebuilds, lossless `-c:v copy` concat (`assemble.py`), two-pass `-14 LUFS` loudness mastering, `.srt`/`.vtt` captions, and embedded `FFMETADATA1` YouTube chapters.
- Pure MIT `LICENSE` (for clean GitHub license detection), dedicated `THIRD_PARTY_NOTICES.md` for bundled static SIL OFL-1.1 fonts (`CMU Serif`, `Inter`, `JetBrains Mono NL`), and contributor guide (`CONTRIBUTING.md`).
