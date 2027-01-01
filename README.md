<p align="center">
  <img src="assets/logo.svg" alt="Chapter-to-Lecture Logo" width="112" height="112" />
</p>

<h1 align="center">Chapter-to-Lecture</h1>

<p align="center">
  <strong>Turn textbook chapter photos or PDFs into standalone 18–26 minute 3Blue1Brown-style YouTube lecture videos — 100% locally as a native Antigravity Plugin.</strong>
</p>

<p align="center">
  <a href="https://github.com/jsegov/chapter-to-lecture/actions/workflows/ci.yml"><img src="https://github.com/jsegov/chapter-to-lecture/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%E2%80%933.14-3776AB.svg" alt="Python 3.11-3.14" />
  <img src="https://img.shields.io/badge/ManimCE-0.22.1%20(TeX--free%20Typst)-58C4DD.svg" alt="ManimCE 0.22.1 TeX-free" />
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/Antigravity%20Plugin-v0.1.0-83C167.svg" alt="Antigravity Plugin v0.1.0" /></a>
</p>

---

## Why Chapter-to-Lecture?

- **Plugin-Native, Zero Separate CLI, Zero MCP:** Install straight into Antigravity (`agy plugin install`). Internal helper scripts run transparently via `uv run` (`[tool.uv] package = false`, `12` lightweight Python deps) inside a persistent cache venv outside `$PLUGIN_ROOT`.
- **100% Local, Zero Docker, Zero TeX Live:** Uses `manim[typst]==0.22.1` + `tex2typst` instead of a 2.5–4.5 GB TeX Live installation (~240–310 MB total Python footprint when reusing local Chrome or Edge).
- **Host Agent Native Vision (`$0` OCR) & Single-Key Gemini Integration:** Stage 1 reads normalized textbook pages directly via Antigravity's native `view_file` vision. A single `GEMINI_API_KEY` (zero GCP/Vertex, zero MCP) powers Stage 3 audio (`gemini-3.8-flash-tts` with automatic book-wide **`Whiteboard Peer Educator`** Voice Design, `gemini-transcribe-1` alignment/QA, and cached legacy or phase-locked 1-stem-per-turn vertical `lyria-4` stems), optional Stage 2b LLM experiments (`run_experiments.py`), optional Stage 4 **`editorial_standard`** visual plates (`gemini-nano-banana-3` `1..6` layers, stateful prop evolution, 3D surface normals, `gemini-omni-1.2-flash` `omni_video` clips, and Gate 1 H6–calibrated `gemini-decision-2` -> `gemini-helium` Gate B.5 conditioned on a book-wide `BookVisualBible` & Story World Kit), and the Stage 3.5 / 4.5 / 6 Multimodal Critic Loop (`critic_audit.py`; offline `$0` `deterministic_pro` mode works anytime via `--no-genmedia`).
- **Stage 2b Computed-Truth Lab & Standalone YouTube Pedagogy:** Runs portable local Python/NumPy/`sqlite3`/`ast`/`dis` or budgeted Gemini experiments *after* CP-1 and *before* storyboard compilation (`run_experiments.py`, [`computed_truth_lab.md`](skills/chapter-to-lecture/references/computed_truth_lab.md)), freezing SHA-256 `ExperimentArtifact` JSONs that drive both Manim (`load_experiment()`) and `WebScene` (`data_ref`) at `$0` on re-renders — paired with self-contained **18–26 minute** (`6–9` scene) lectures, 60s Story World cold opens, standalone visual-outro skyway teases, causal 4-beat progression, mandatory Formula Double-Reads, concrete scale calibration, crisp pacing (`165–185` WPM), and deterministic **`L01`–`L17`** linting (zero spoken book plugs or `"Further Reading"` end cards, `<= 20%` split-stage cap, `>= 40%` carry-morph continuity, `L16a–d` epistemic honesty & Omni audio hygiene, and `L17` Concept-Named Deixis accessibility; see [`SKILL.md`](skills/chapter-to-lecture/SKILL.md) and [`3b1b_style_spec.md`](skills/chapter-to-lecture/references/3b1b_style_spec.md)).
- **V6 3-Theme Non-Sci-Fi Visual Engine & `$0` CP-0.5 Theme Picker:** Choose between three WCAG/APCA-verified `ThemeManifest` aesthetics (`assets/themes/*.json`) before any GenMedia spend via `visual_bible.py --recommend-theme --preview-sheet` (`theme_picker_sheet.png`, `$0.00`): **`warm_chalkboard`** *(Primary Default: `#19231F` matte heritage green-slate + powdery Hagoromo pastel chalk, exterior-aware `chalk_key` RGBA compositing)*, **`engineering_vellum`** *(`#F3EFE6` 5mm drafting vellum, iron-gall Rotring pen, recessed `dark_inset` `#1C2126` code panels, `0.00`-seam `multiply` compositing)*, and **`editorial_broadsheet`** *(`#F6F3EC` archival cotton broadsheet, `Source Serif 4`, flat matte mineral gouache, `0.00`-seam `multiply`)*.
- **Dual-Engine Visual Architecture + Persistent Story World & State-Locked GenMedia:** ManimCE `v0.22.1` master stage ([`lecture_kit_api.md`](skills/chapter-to-lecture/references/lecture_kit_api.md) & [`story_world_and_genmedia.md`](skills/chapter-to-lecture/references/story_world_and_genmedia.md)) featuring dynamic `_C` / `apply_theme()`, unboxed `ParallaxDiorama`, HUD-pinned `HeaderBar`, plane-aware geometry QA, book-wide 4K Discipline Campus Maps + diverse expressive 6-pose human editorial cast (`cast_poses_rgba.png` -> `768×768` `poses/`, zero cyborgs/mannequins) + polarity-aware `33×33×33` `book_unifier.cube` Step-4 `lut3d`, **96** ISC Lucide `SafeIcon`s, dynamic `d2lang` TALA swimlanes (`build_d2_preamble`, `card.trace_route(...)`), and dynamic `ctl_{theme_id}_seq` Matplotlib charts — paired with a co-equal offline Playwright **`WebScene`** engine ([`web_scene_api.md`](skills/chapter-to-lecture/references/web_scene_api.md)) running **10** pure-MIT/ISC archetypes (`eval_harness_replay`, `sim_playground_canvas`, `world_map_flyin`, `normal_relight_stage` + 6 Phase 1 templates; zero GSAP/CDN/Node.js) over `https://ctl.local/**` synced via active theme tokens and guarded live by a 100% stdlib `PostToolUse` hook (`CTL001`–`CTL022` + polarity-aware `WCTL001`–`WCTL008` + DOM Gate C).
- **Multimodal Critic Loop, Bloom-OFF Cinema Mastering, D-Minor Micro-SFX & Surgical Edits:** Pre-render Stage 3.5 Audio-Only Ear Check + Stage 4.5 tiered `480p15` Draft Screening (`$0` `check_inline_preview_0_8s_frames()` `t=0:00–0:08` inline preview probe + `gemini-decision-2` 13-check Tier 0 incl. `inline_preview_0_8s_clean` + fixed-`thinking_level` cached `gemini-helium` Watch-Notes / Closed-Book Student Quiz / 3-Persona Visual Honesty + AST `STATIC HIGH 2fps` zooms + 4 Neuro-Symbolic & Anti-Goodhart guardrails feeding a `<= 45`-line 90-second `critic_cp2_digest.md`; [`critic_loop_guide.md`](skills/chapter-to-lecture/references/critic_loop_guide.md)), single-pass Step 4 post-production (**Bloom permanently OFF**, theme-calibrated saturation `1.04`/`1.02`, `book_unifier.cube` `lut3d`, full-bleed mask-free pass-through, theme-matched `0.25s` edge dips `#19231F`/`#F3EFE6`/`#F6F3EC`, and mixed Manim/`WebScene` `bt709` parity), 8 bundled D-minor micro-SFX cues + two-pass `-14 LUFS` mastering and lossless `-c:v copy` concat into `05_output/lecture_final.mp4` (`1920×1080 @ 30fps`) with embedded `FFMETADATA1` chapters, CJK-safe sidecar `.srt`/`.vtt` captions (never burned on 16:9), opt-in lossless `--youtube-endscreen` 15s visual coda, Stage 6 `final-sanity`, and `05_output/youtube_publish_pack.md`.
- **Optional Stage 6b Multi-Format Distribution & Accessibility (V6 Creator Studio):** Compiles the exact same semantic source into 3 orthogonal **4-Layout High-CTR `1920×1080` / `--uhd` `3840×2160` 4K (`< 10 MB`) Thumbnails** (`big_number_poster`, `full_bleed_paradox` [`0w` unlocked], `magnified_anomaly` w/ vendored `rough.js`, `split_reality`, `0–3w` zero-jargon copy, dual `#0F0F0F`+`#FFFFFF` feed preview, `$0` photometry, Dual Curiosity `>= 0.70` × Prestige `>= 0.65` + Math VLM Gate, `t=0:00–0:08` inline preview check + `$0` `--locales`; `thumbnails.py`), 2–3 full-bleed `1080×1920` 9:16 YouTube Shorts with theme-native `chalk_key`/`multiply` compositing, `840×960` safe-box QA, `4×4` box-blur `SHORT_ART_COVERAGE` & burned word-synced karaoke (`compile_shorts.py`), a zero-dependency single-file `05_output/explorable.html` reusing dual-mode `WebScene` widgets + theme switcher presets + SHA-256 `ExperimentArtifact` JSON + `youtu.be/<ID>?t=<sec>` deep-links (`export_explorable.py`), and Same-Voice Cross-Lingual MLA dubs (`gemini-3.8-flash-tts` Batch default, `<= 1.12×` isochronic `atempo`, CJK-safe sidecars) + gap-aligned YouTube Studio Descriptive Audio (`dub_lecture.py --descriptive-audio`; see [`multiformat_distribution.md`](skills/chapter-to-lecture/references/multiformat_distribution.md)).

---

## One-Time System Prerequisites

TeX Live (`latex`/`pdflatex`) is **NOT** required. Install only `uv`, `ffmpeg`/`ffprobe`, and native Cairo/Pango build prerequisites (macOS/Linux):

| OS | One-Time Install Command | Local Browser |
| :--- | :--- | :--- |
| **macOS** | `brew install uv cairo pango pkg-config ffmpeg` *(plus `xcode-select --install` if needed for `pycairo`)* | Reuses `/Applications/Google Chrome.app` (`0 MB` download) |
| **Ubuntu / Debian / WSL** | `curl -LsSf https://astral.sh/uv/install.sh \| sh` *(then open a new shell or `source ~/.local/bin/env`)* <br> `sudo apt-get update && sudo apt-get install -y build-essential libcairo2-dev libpango1.0-dev pkg-config ffmpeg` | Reuses system `google-chrome` / non-Snap `chromium` |
| **Windows (PowerShell)** | `winget install astral-sh.uv` <br> `winget install Gyan.FFmpeg` | Reuses Chrome or Edge (`pycairo`/`manimpango` ship binary wheels) |

*(If Chrome/Edge is unavailable, `doctor.py` prints the exact minimal `playwright install chromium-headless-shell` fallback.)*

---

## Installation

### Install as an Antigravity Plugin
```bash
agy plugin install https://github.com/jsegov/chapter-to-lecture
```

### Local Development / Contributor Install
```bash
git clone https://github.com/jsegov/chapter-to-lecture.git
cd chapter-to-lecture
agy plugin validate --json .
agy plugin install .
```

For zero-copy live editing without reinstalling, point `~/.gemini/config/plugins.json` at the **parent directory** of your clone:
```json
{
  "entries": [
    {
      "path": "/absolute/path/to/parent-directory-of-clone",
      "include_only": ["chapter-to-lecture"]
    }
  ]
}
```

### Configure `GEMINI_API_KEY` (Stage 3 Audio & Optional Stage 4 Editorial Plates)
Stage 0 (capture prep), Stage 0.5 (theme picker), Stage 1 (host native vision ingestion), and Stage 2 (pedagogical outline & storyboard linting) run **100% offline without an API key**. Before Stage 3 narration synthesis (and optional Stage 2b LLM experiments, Stage 4 `editorial_standard` GenMedia, or Stage 3.5/4.5/6 critic QA), export a **Paid-tier Google AI Studio key** (no training on uploaded content; supports Voice Design and production TTS volume; zero GCP/MCP required):

```bash
# macOS / Linux
export GEMINI_API_KEY="<your-paid-tier-google-ai-studio-key>"
```
```powershell
# Windows PowerShell
$env:GEMINI_API_KEY = "<your-paid-tier-google-ai-studio-key>"
```

---

## Verify Your Setup (`doctor.py`)

- **If installed via `agy plugin install`:** Open Antigravity and ask:
  > *"Check my local environment setup for chapter-to-lecture"*
  *(Antigravity binds `$PLUGIN_ROOT` and runs `doctor.py` automatically.)*
- **From a cloned repository:** Run both checks directly from the repo root.

1. **Bootstrap-safe stdlib preflight** (creates zero `.venv`):
   ```bash
   uv run --no-project python skills/chapter-to-lecture/scripts/doctor.py --preflight --json
   ```

2. **Full runtime verification** (syncs `uv.lock` into the persistent cache venv outside the repo; add `--allow-missing-api-key` to verify Stages 0–2 offline before exporting `GEMINI_API_KEY`):

   ```bash
   # macOS / Linux (offline Stages 0-2 check; omit --allow-missing-api-key once GEMINI_API_KEY is exported)
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project . python skills/chapter-to-lecture/scripts/doctor.py --full --allow-missing-api-key --json
   ```
   ```powershell
   # Windows PowerShell (offline Stages 0-2 check; omit --allow-missing-api-key once GEMINI_API_KEY is set)
   $env:UV_PROJECT_ENVIRONMENT = Join-Path $env:LOCALAPPDATA "chapter-to-lecture\venv"
   uv run --project . python skills/chapter-to-lecture/scripts/doctor.py --full --allow-missing-api-key --json
   ```

---

## Quickstart Walkthrough & Output Layout

1. **Upload & Prompt:** Drop textbook chapter photos (`.jpg`/`.heic`/`.png`, single pages or 2-page spreads) or a `.pdf` into Antigravity and say:
   > *"Turn these textbook chapter photos into a 3Blue1Brown-style lecture video"*
2. **Capture Check (CP-0) -> `$0` 3-Theme Picker (CP-0.5) -> Native Vision Ingestion (Stage 1):** `prep_photos.py` deskews pages, splits 2-page spreads, and flags blur/glare; `visual_bible.py --recommend-theme --preview-sheet` generates a `$0.00` `theme_picker_sheet.png` for choosing `warm_chalkboard` (default), `engineering_vellum`, or `editorial_broadsheet`; Antigravity then reads normalized PNGs directly via `view_file` at `$0` OCR cost.
3. **Outline, Visual Bible / Story World Sign-Off (CP-1 — Mandatory Stop) & Stage 2b Lab:** Review the Subject Title, Empowerment Promise, 18–26 min runtime budget, Standalone Scope & Silent-Omission table, planned experiments, running example, Manim/`WebScene` engine plan, locked V6 theme, and (once per book) `<BOOK_DIR>/visual_bible/{style_contact_sheet,world_map_preview_1080p}.png` **before spending TTS/GenMedia budget**; then freeze Stage 2b `ExperimentArtifact` JSONs (`run_experiments.py`) before compiling `director_storyboard.json` (`L01`–`L17`).
4. **Audio, Ear Check, Assets & Stage 4.5 Draft Screening (Stages 3–5 / CP-2):** `tts_align.py` synthesizes narration + `music_bed.py --mode vertical` aligns 4-stem `lyria-4` layers + `critic_audit.py --stage ear-check` catches voice defects pre-render; `render_assets.py` builds theme-native 3× RGBA cards/diagrams/charts, `html_motion`, matte 3D normal maps, and Dual-Polarity Gate B.5–audited `editorial_plate`/`omni_video` assets; `render_scene.py` renders `480p15` drafts (`CTL001`–`CTL022`, `WCTL001`–`WCTL008`, DOM Gate C) and `critic_audit.py --stage draft-screen` runs `$0` `t=0:00–0:08` inline preview checks + emits a 90-second `critic_cp2_digest.md` for CP-2 review before committing CPU to `1080p30`.
5. **Final Delivery, Optional Stage 6b Distribution & Surgical Revisions (Stage 6 / 6b / CP-3):** Receive `lecture_final.mp4` (with optional lossless `--youtube-endscreen` 15s coda), CJK-safe sidecar `.srt`/`.vtt` captions, `final_sanity_report.json`, and ready-to-paste `05_output/youtube_publish_pack.md` — optionally run Stage 6b (`thumbnails.py` 4-layout `1080p`/`--uhd 4K`, `compile_shorts.py`, `export_explorable.py`, `dub_lecture.py`), then iterate on any scene, theme, or experiment with SHA-256 cache-preserving rebuilds.

### Stage-by-Stage HITL Pipeline

| Stage | What Happens | Checkpoint |
| :--- | :--- | :--- |
| **Stage 0** | `doctor.py` preflight & `--full` (verifies `bundled_fonts` [25 static OFL `.ttf`], `bundled_v4_assets` [12 themed canvases], `bundled_v5_webscene_assets`, `bundled_v6_themes`, and advisory `lut3d`/`atempo`) + `prep_photos.py` (EXIF orient, 2-page spread split, blur/glare check, PDF->PNG) | **CP-0:** Capture sanity check |
| **Stage 0.5** | `visual_bible.py --recommend-theme --preview-sheet` renders `$0.00` `theme_picker_sheet.png` comparing `warm_chalkboard` (default), `engineering_vellum`, and `editorial_broadsheet` | **CP-0.5:** Pick V6 visual theme (`$0.00`) |
| **Stage 1** | Host agent reads normalized pages via `view_file` -> validated `01_ingested/chapter_knowledge.json` | — |
| **Stage 2 & 2b** | Subject-First outline + 3-Tier Closure Triage + 5-Gate Experiment Rubric + optional `visual_bible.py --theme <id> --init-book` (`PLATE_ORDER`) & `--init-world` (4K campus map, diverse 6-pose `cast_poses_rgba.png`, polarity-aware `book_unifier.cube` LUT) -> **Stage 2b `run_experiments.py`** (frozen SHA-256 `ExperimentArtifact` JSONs, zero `scipy`) -> `director_storyboard.json` + `lint_storyboard.py` (`L01`–`L17`) | **CP-1 (Mandatory Stop):** Approve outline, experiments, theme palette & `BookVisualBible` (`--approve`) before Stage 2b/TTS/GenMedia spend |
| **Stage 3 & 3.5** | `tts_align.py` (`Whiteboard Peer Educator` Voice Design + Goldilocks `gemini-3.8-flash-tts` + 5-point Audio QA w/ Check #4b & `<= -36 dBFS` valley splits + 30fps `words[]`) + `music_bed.py --mode vertical` (phase-locked 1-stem-per-turn `lyria-4` pure-NumPy FFT sync or `--no-music`) + **Stage 3.5 `critic_audit.py --stage ear-check`** (`03_audio/ear_check_report.json`) | — |
| **Stage 4** | `render_assets.py` compiles theme-native HTML cards, dynamic D2 TALA diagrams (`build_d2_preamble`), dynamic `ctl_{theme_id}_seq` Matplotlib charts, Playwright `html_motion` (`data_ref` -> `__ctlData`/`__ctlAnchors`), matte 3D surface normals (`ambient >= 0.84/0.90`, `<= ±6px` depth guard), stateful `editorial_plate`s (Dual-Polarity Baker + Gate B.5 `bas_theme_palette_match`), and `omni_video` clips (`chalk_sweep`/`ink_wipe`/`paper_dissolve` fallbacks, `strip_audio=True` default, `L16d`) | — |
| **Stage 5 & 4.5** | Author ManimCE `scene.py` (`apply_theme()`, `load_experiment()`, `ParallaxDiorama`, `CTL001`–`CTL022`) and/or co-equal `WebScene` (10 MIT/ISC Tier-A templates or Tier-B `scene.html`, polarity-aware `WCTL001`–`WCTL008` + DOM Gate C) -> `render_scene.py` draft `480p15` -> **Stage 4.5 `critic_audit.py --stage draft-screen`** (`$0` `t=0:00–0:08` inline preview check + Tier 0/1/2 + AST zooms + 4 guardrails) -> final `1080p30` (Bloom OFF, Step-4 `book_unifier.cube` `lut3d`, theme-matched edge dips + stream parity) | **CP-2:** Review 90-second `critic_cp2_digest.md` (`<= 45` lines) + contact sheets before `1080p30` render |
| **Stage 6** | `assemble.py` NumPy D-minor micro-SFX + `ambient_clips[]` bus + `-14 LUFS` mastering + lossless `-c:v copy` concat across mixed Manim/`WebScene` clips + opt-in `--youtube-endscreen` 15s coda + CJK-safe sidecar captions (`--caption-locale`, never burned on 16:9) + chapters + `youtube_publish_pack.md` + optional `critic_audit.py --stage final-sanity` + `../book_memory.json` (`theme_id`, `world_bible`) update | **CP-3:** Delivery, grounded Q&A & surgical single-scene edits |
| **Stage 6b *(Optional)*** | Multi-Format Distribution & Accessibility (`multiformat_distribution.md`): `thumbnails.py` (3 orthogonal 4-layout `1080p`/`--uhd 4K` `< 10 MB` thumbnails + dual `#0F0F0F`/`#FFFFFF` feed preview + Dual Curiosity×Prestige VLM + `$0` `--locales`), `compile_shorts.py` (2–3 full-bleed 9:16 Shorts w/ `840×960` safe-box QA, `4×4` box-blur `SHORT_ART_COVERAGE` & karaoke), `export_explorable.py` (zero-dep `explorable.html` + theme presets + `youtu.be` deep-links), `dub_lecture.py` (same-voice MLA dubs + `--descriptive-audio` AD track) | Optional packaging & Studio handoff review |

### Generated Workspace Output Tree (Strictly Gitignored)

```text
lectures/<book_id>/
├── book_memory.json                # Shared multi-chapter concept memory, theme_id, voice, visual bible & world_bible
├── voice_config.json               # Book-wide Whiteboard Peer Educator Voice Design lock
├── visual_bible.json               # Book-wide 3-theme style lock + optional WorldKitRecord
├── visual_bible/                   # theme_picker_sheet.png, 4 PLATE_ORDER plates, style_contact_sheet.png, world_map_4k.png, cast_poses_rgba.png, poses/, book_unifier.cube
└── <chapter_id>/
    ├── project.json                # SHA-256 DAG cache (theme-reactive) & modality-split API cost ledger
    ├── inputs/normalized/          # Deskewed, split PNG pages + prep_report.json
    ├── 01_ingested/                # chapter_knowledge.json + chapter.md
    ├── 02_pedagogy/                # lesson_outline.md, experiments/<exp_id>.{py,json}, director_storyboard.json, lint report
    ├── 03_audio/                   # Per-scene WAV chunks, QA JSON, 30fps audio manifests & ear_check_report.json
    ├── 04_scenes/<scene_id>/       # scene.py or scene.html, assets + anchors, experiment_refs.json, overlays/sfx, web_gate_c_report.json, QA sheet
    └── 05_output/
        ├── lecture_final.mp4       # 1920x1080 @ 30fps H.264/AAC (-14 LUFS) w/ embedded chapters (+ opt-in 15s end-screen coda)
        ├── captions.srt            # SubRip sidecar captions (never burned on 16:9)
        ├── captions.vtt            # WebVTT sidecar captions (CJK-safe wrapping)
        ├── critic_audit_report.json # Stage 4.5 tiered multimodal critic audit
        ├── critic_cp2_digest.md    # <= 45-line 90-second HITL CP-2 executive digest
        ├── final_sanity_report.json # Optional Stage 6 master regression sanity report
        ├── youtube_publish_pack.md # Ready-to-paste YouTube titles, 00:00 chapters, attribution, pinned comment & Stage 6b links
        ├── assembly_report.json    # Gate C sync, loudness, micro-SFX & stream-copy audit
        ├── thumbnails/             # Optional 3A: thumb_{A,B,C}_*.png (1080p/4K <10MB), dual-mode youtube_feed_mockup.png, packaging_qa_report.json, localized/
        ├── shorts/                 # Optional 3B: short_0{1..3}_*.{mp4,vtt}, *_safezone_qa.png, shorts_manifest.json, shorts_upload_notes.md
        ├── explorable.html         # Optional 3C: zero-CDN single-file interactive lab (<= 2.5 MB) + explorable_preview.png
        ├── dubs/<lang>/            # Optional 3D: dub_<lang>.m4a, captions_<lang>.{vtt,srt}, youtube_metadata_<lang>.json, dub_report_<lang>.json
        └── accessibility/          # Optional 3D: audio_description_en.m4a (Charon/Iapetus) & ad_script_en.json
```

---

## Troubleshooting

1. **Chrome / Ubuntu Snap Chromium / Playwright fallback:** Ubuntu's Snap-packaged Chromium runs inside a confined sandbox that breaks Playwright IPC. Install non-Snap Google Chrome, or install Playwright's minimal fallback inside the cache venv:
   ```bash
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project . playwright install chromium-headless-shell
   # Minimal Linux containers lacking browser shared libs:
   UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
     uv run --project . playwright install-deps chromium-headless-shell
   ```
   On Windows, `doctor.py` and `render_assets.py` automatically reuse system Chrome or Microsoft Edge.
2. **Missing `ffmpeg`, Cairo/Pango headers, or C compiler (`pycairo` / `manimpango` build errors):** On Linux/WSL, both `pycairo` and `manimpango` compile from source wheels, so install `build-essential` alongside Cairo/Pango (`sudo apt-get install -y build-essential libcairo2-dev libpango1.0-dev pkg-config ffmpeg`). On macOS, run `brew install uv cairo pango pkg-config ffmpeg` and ensure Xcode Command Line Tools (`xcode-select --install`) are present. On Windows, install `uv` and `ffmpeg` in two separate `winget install` commands (`winget install astral-sh.uv`, then `winget install Gyan.FFmpeg`).
3. **`GEMINI_API_KEY` Paid vs Free Tier & Offline Stages 0–2:** Stages 0–2 (including CP-0.5 theme preview) need no API key — pass `--allow-missing-api-key` to `doctor.py --full` to validate your local toolchain offline. Stage 3 (and optional Stage 2b LLM experiments, Stage 4 `editorial_standard` GenMedia, or Stage 3.5/4.5/6 critic QA; omit GenMedia anytime via `--no-genmedia`) requires a **Paid-tier** Google AI Studio key for zero-training data handling, Voice Design provisioning (`whiteboard-peer`), and production TTS daily request quotas.
4. **`UV_PROJECT_ENVIRONMENT` Cache Location & Clean Reset:** The virtual environment intentionally lives outside `$PLUGIN_ROOT` (`~/.cache/chapter-to-lecture/venv` on macOS/Linux; `%LOCALAPPDATA%\chapter-to-lecture\venv` on Windows) so plugin upgrades stay clean and `.venv/` never pollutes the repo. Override `UV_PROJECT_ENVIRONMENT` to any writable path on custom filesystems, or delete that cache directory (`rm -rf "${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv"`) to perform a clean rebuild without touching plugin files.
5. **Zero-Cost Single-Scene Surgical Re-Renders:** Every chunk, experiment artifact, asset, and scene is SHA-256 cached in `project.json`. Visual edits in `04_scenes/<scene_id>/scene.py` (or `scene.html`) re-render only that scene (`$0` TTS, `0` asset rebuilds) and re-stitch via lossless `-c:v copy`. Switching `--theme` invalidates visual assets & renders via `theme_sha256` while preserving Stage 3 TTS audio at `$0`.

---

## Copyright, Privacy & Open-Source Hygiene

- **Private Workspaces Stay Local:** All chapter captures and rendered outputs live under `./lectures/<book_id>/<chapter_id>/`, which is strictly `.gitignore`d alongside raw photos (`*.jpg`, `*.heic`), `*.pdf`, `*.mp4`, `*.m4a`, `*.wav` (except the 8 original bundled studio micro-SFX WAVs in `assets/sfx/`), `*.cube`, `.env`, `theme_picker_sheet.png`, `voice_config.json`, `visual_bible.json`, `experiment_refs.json`, `ear_check_report.json`, `critic_audit_report.json`, `critic_cp2_digest.md`, `final_sanity_report.json`, `web_gate_c_report.json`, `youtube_publish_pack.md`, `explorable.html`, `explorable_preview.png`, `youtube_feed_mockup.png`, `packaging_qa_report.json`, `shorts_manifest.json`, `.venv/`, and `.manim_media/`.
- **Redraw-First Policy:** `figure_policy: "redraw_first"` is enforced by default — every diagram, table, code listing, and plot is redrawn natively in original theme-native styling (`warm_chalkboard`, `engineering_vellum`, or `editorial_broadsheet`) rather than pasting copyrighted textbook scans.
- **Clean IP & Licensing:** Zero 3Blue1Brown Pi creatures, zero bundled third-party music (background music uses your own `GEMINI_API_KEY` via `lyria-4` cached locally or `--no-music`), pure-MIT/ISC offline WebScene vendor pack (zero GSAP, zero CDN, zero Node.js), zero bundled CJK `.ttf` binaries or `fvar` variable fonts (localized CJK thumbnails use OS system font fallback + Playwright glyph-tofu verification), pure NumPy audio/LUT/normal processing (zero `scipy`), and Apache/BSD `pypdfium2` (zero AGPL dependencies).

---

## Development & Offline Test Suite

All unit and integration tests synthesize fixtures inside pytest `tmp_path` and run 100% offline without TeX Live or API spend (see [`CONTRIBUTING.md`](CONTRIBUTING.md) for all required pre-PR gates):

```bash
# macOS / Linux
export UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv"
uv sync --locked --group dev
uv run --project . --group dev ruff check .
uv run --project . --group dev ruff format --check .
uv run --project . --group dev pytest -v -m "not live_gemini"
```

```powershell
# Windows PowerShell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $env:LOCALAPPDATA "chapter-to-lecture\venv"
uv sync --locked --group dev
uv run --project . --group dev ruff check .
uv run --project . --group dev ruff format --check .
uv run --project . --group dev pytest -v -m "not live_gemini"
```

*(Opt-in live Gemini smoke test: `uv run --project . --group dev pytest -v -m live_gemini tests/test_live_gemini_tts.py` with `GEMINI_API_KEY` set.)*

---

## Release Notes, Contributing & Licensing

- **Release Notes:** See [`CHANGELOG.md`](CHANGELOG.md).
- **Contributing:** See [`CONTRIBUTING.md`](CONTRIBUTING.md).
- **Code, Templates, Design Tokens, `WebLectureKit`, Theme Canvases & Micro-SFX:** Licensed under the [MIT License](LICENSE).
- **Bundled Static Fonts (`assets/fonts/`):** 25 static TrueType font files across **Computer Modern Unicode Serif**, **Inter** (incl. `Inter-Black`), **JetBrains Mono NL**, **Source Serif 4**, **IBM Plex Sans**, and **IBM Plex Mono** (zero variable `fvar` fonts) are licensed under the **SIL Open Font License 1.1 (OFL-1.1)** — see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and the full license texts in `assets/fonts/OFL-*.txt`.
- **Bundled Vector Icon Paths (`assets/icons/`):** Curated stroke-only icon path definitions (`96` Lucide icons in `assets/icons/lucide_paths.json`) are licensed under the **ISC License** — see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and `assets/icons/LICENSE-Lucide-ISC.txt`.
- **Bundled Offline `WebScene` Libraries (`skills/chapter-to-lecture/assets/vendor/`):** Seven pinned OSI-approved **MIT/ISC** libraries (`d3`, `@observablehq/plot`, `flubber`, `katex`, `roughjs`, `@xterm/xterm`, `three`) plus first-party `web_lecture_kit.js`, SHA-256 verified via `manifest.json` — see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and each library's bundled `LICENSE.txt`.
