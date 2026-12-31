# Changelog

All notable changes to `chapter-to-lecture` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-12-31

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
