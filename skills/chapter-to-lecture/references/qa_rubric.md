# Three-Gate Quality Assurance Rubric & Repair Decision Tree

Load this reference during **Stage 5 (Draft Visual QA)** and **Stage 6 (Final Master Audit)**. A lecture ships only when **Gate A**, **Gate B**, and **Gate C** all pass.

---

## Gate A — Pedagogy, Pacing & Schema Audit (Stage 2)

**Command:**
```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/lint_storyboard.py" \
    --workspace "<CHAPTER_DIR>" --strict --json
```
**Report:** `02_pedagogy/storyboard_lint_report.json`

| Criterion | Pass Condition |
|---|---|
| Schema & provenance (`L01`) | `DirectorStoryboard` valid (`extra="forbid"`), 100% `source_grounding` IDs exist in `chapter_knowledge.json` |
| Empirical pacing (`L02`) | Overall WPM `165–185` warn / `150–200` error; active WPM `185–200` warn / `165–220` error; silence ratio `10–15%` (`10–18%` when `dense_math_mode: true`; `8–25%` error); `pause_and_ponder` beats require `visual_hold_s >= 3.0` |
| Spoken hygiene (`L03`, `L04`) | `0` raw LaTeX/Unicode math/SSML/`<long pause>` in `spoken_text`; `0` leaked tags in `caption_text`; `0` condescending phrases |
| Cognitive load (`L05`, `L06`) | `>= 150` spoken words/new term; first 150w of `act1_hook` jargon-free; `0` Act-1 equations; formalism arrival `>= 30%`; monotonic acts |
| Goldilocks chunks (`L07`) | Every `tts_chunk_id` contiguous, uniform `style_cue`, `75–150` words, total chunks `<= 90` (`<= 35` for single full chapter), trailing `?` hold guard |
| Parity & math (`L08`–`L10`) | 100% `<anchor/>` <-> `anchor:` parity, valid `asset_refs`/`target_anchor`, `<= 4` colors, `RESERVED_EMPTY` caption zone, `redraw_first`, 100% `tex2typst` + `typst.compile()` dry-run pass |

---

## Gate B — Visual, Geometry & VLM Contact-Sheet Audit (Stage 5)

### Layer 1: Static AST Gate (`lint_scene.py`)
- `error_count == 0` across `CTL001`–`CTL012` (enforced automatically by `hooks.json` `PostToolUse` hook and again as pre-flight inside `render_scene.py`).

### Layer 2: Programmatic Bounding-Box Gate (`04_scenes/<scene_id>/geometry_report.json`)
Emitted automatically on every `LectureScene` render (`verify_frame` at beat starts, beat ends, and `scene_end`):
- `passed == true` and `error_count == 0`:
  - **`0` `EDGE_OVERFLOW`:** All visible mobjects inside `SAFE_FRAME` (`x ∈ [-6.60, 6.60]`, `y ∈ [-2.85, 3.55]`).
  - **`0` `CAPTION_ZONE_INTRUSION`:** Zero mobjects with bottom `y < -2.90` (`BOTTOM_CAPTION_SAFE`).
  - **`0` `MOBJECT_OVERLAP`:** Zero unintended pairwise collisions (`IoU > 0.08` or `IoMin > 0.15`; dim masks, spotlights, and parent-card callouts auto-excluded).
  - **`0` `IMAGE_BUDGET_EXCEEDED`:** `<= 5` simultaneous `ImageMobject`s in frame.
- Review any `LEGIBILITY_FLOOR_WARNING` (glyph height `< 0.22` Manim units) and split dense layouts across beats.

### Layer 3: Host Agent VLM Inspection of `qa_contact_sheet.png`
Inspect `04_scenes/<scene_id>/qa_contact_sheet.png` (plus `qa_contact_sheet_2.png` if >9 beats) via `view_file`. Each `1920×1080` sheet renders up to 9 beat-climax tiles (`640×360`) overlaid with:
- A subtle `2.0`-unit **Code2Video coordinate ruler grid** (`x = -6..+6`, `y = -2..+2`) for exact coordinate fixes.
- A dashed cyan **`SAFE_FRAME`** box and a red hatched **`CAPTION SAFE`** bottom strip.
- A top tile status bar: `[#k] <beat_id> | t=<sec> | GEO: OK` (or red error count).

**Visual Pass Checklist (all 6 must pass per scene):**
1. **Legibility & Hierarchy:** All prose, card text, axis ticks, and formula subscripts cleanly readable (`>= 26pt` equivalent at 1080p); `<= 25` display words outside rich cards.
2. **Safe-Zone & Caption Hygiene:** Nothing clips cyan `SAFE_FRAME` or dips into the red `CAPTION SAFE` strip.
3. **Zero Unintended Overlap:** Arrows, braces, labels, and formulas never collide with card text or each other.
4. **Palette Discipline:** Pure `#000000` background, `<= 4` active semantic `_C` hues, consistent with `symbol_palette`, zero pure-black invisible text on dark cards or flipped white text on bright pills.
5. **Anchor & Spotlight Precision:** Every `anchor_rect`, `spotlight`, `arrow_to`, and `route_mobject` aligns flush with its target box/path on the card or D2 diagram.
6. **Pedagogical Clarity:** Each tile visually reinforces the beat's narration (no blank/stale frames lingering past their cue).

### Repair Decision Tree (Max **3 Iterations** Per Scene)
1. **Traceback (`AttributeError` / `TypeError` / `NameError`):** Read `docstring_hint` from `render_scene.py --json` + RITL-DOC recipes in `references/lecture_kit_api.md` -> patch `scene.py` -> re-render draft.
2. **Geometry / VLM coordinate bug:** Use the `2.0`-unit contact-sheet ruler grid to compute exact `.shift()` / zone move / `stage.clear_except()` -> patch `scene.py` -> re-render draft.
3. **Card text overflow or missing anchor (`CardOverflowError` / `MissingAnchorError`):** Tighten text or adjust `width_px` in `director_storyboard.json` `assets[]` -> re-run `render_assets.py --scenes <scene_id>` -> re-render draft.
4. **Beat timing overrun (`actual_beat_offsets.json` `overrun_s > 0.15s`):** Bind animation `run_time` to `self.timeline.span()` / `self.timeline.remaining_until()` -> re-render draft.
5. **Still failing after 3 iterations:** Stop looping and present the contact sheet + `geometry_report.json` to the user at HITL CP-2 for simplification guidance.

---

## Gate C — Audio QA, Stream Parity & Final Master Audit (Stages 3 & 6)

### Stage 3 Per-Chunk 5-Point Audio QA (`03_audio/<scene_id>/<short_hash>.qa.json`)
Automatic in `tts_align.py` (retries bad takes up to 3× before flagging):
1. **Acoustics & Clipping:** Speech RMS `>= -45.0 dBFS`, no severe digital clipping, clean silence trim.
2. **WPM Anomaly Bound:** `chunk_wpm` within `[100, 225]` and `active_wpm` within `[120, 235]`.
3. **Transcript Fidelity:** Normalized Levenshtein WER `<= 8.0%` via `gemini-transcribe-1`.
4. **Hallucination / Trailing Repeat Guard:** Zero looped trailing phrases or hallucinated suffixes.
5. **Spoken-Tag Leak Guard:** Zero vocal/anchor tags read aloud (`"short pause"`, `"anchor id"`).

### Stage 6 Master Verification (`05_output/assembly_report.json` & `ffprobe`)
Audit every field of `05_output/assembly_report.json` after `assemble.py --workspace "<CHAPTER_DIR>" --quality final`:

| Metric | Pass Threshold |
|---|---|
| Lossless concat (`used_stream_copy`) | `true` (`fallback_reasons == []`; all scene `final_1080p30.mp4` clips match `h264 High@4.1`, `1920×1080`, `30.000 fps` CFR, `yuv420p`, `bt709`, `timescale 30000`, `has_audio: false`) |
| Loudness (`loudness`) | Integrated `-14.0 ± 1.0 LUFS` (`±0.5` target), True Peak `<= -1.0 dBTP` (`<= -0.9` tolerance), two-pass linear `loudnorm` |
| Audio format (`probe`) | `48 kHz` stereo AAC (`192k` final), sample-exact `adelay=<start_frame * 1600>S:all=1` |
| A/V Sync & Overruns (`probe`, `overrun_audit`) | `|video_dur - audio_dur| <= 0.10 s`; zero severe unresolved overruns (`> 1.5s/beat` or `> 2.0s` total) |
| Chapters & Captions | `chapters_count == len(scenes)`, embedded `FFMETADATA1` chapters (`-map_chapters 2`), `-movflags +faststart`; `.srt` & `.vtt` clean (`<= 42` chars/line, `<= 2` lines, zero scene-cut straddling, zero raw tags) |
| Cost & Repo Hygiene | Total API spend logged in `project.json` (`< $1.00` full chapter; `$0.00` music after first cached generation); `git status` clean with zero private scans or `lectures/` tracked |
