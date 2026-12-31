# `lecture_kit.py` API, Asset Compiler Specs & RITL-DOC Repair Guide

Load this reference during **Stage 4 (Asset Pre-Pass)** and **Stage 5 (ManimCE `v0.22.1` Scene Authoring & Repair)**. Every signature and payload key below is locked 1:1 to `skills/chapter-to-lecture/scripts/lecture_kit.py`, `render_assets.py`, `lint_scene.py`, and `templates/*`.

---

## 1. `lecture_kit.py` Python API Reference

Import directly inside `04_scenes/<scene_id>/scene.py` (`render_scene.py` injects `PYTHONPATH=$PLUGIN_ROOT/skills/chapter-to-lecture/scripts`):

```python
from lecture_kit import (
    _C,
    PALETTE,
    DARK_INK,
    SAFE_FRAME,
    TOP_HEADER,
    MAIN_STAGE,
    LEFT_ZONE,
    RIGHT_ZONE,
    EQUATION_DOCK,
    LOWER_STAGE,
    BOTTOM_CAPTION_SAFE,
    LectureScene,
    AudioTimeline,
    StageManager,
    fit_in_zone,
    stage_clear_except,
    ProseText,
    MonoText,
    SafeTypstProse,
    Formula,
    morph_formula,
    SafeDecimal,
    SafeInteger,
    SafeNumberLine,
    SafeAxes,
    SafeVariable,
    SafeMatrix,
    SafeBraceLabel,
    SafeBarChart,
    SafeSampleSpace,
    SafeTitle,
    SafeBullets,
    SafeLabeledDot,
    SafeGraph,
    AnchorOverlayCard,
    card_group,
    swap_cards,
    load_symbol_palette,
)
```

### 1.1 Theme, Typography & Layout Zones
- **`_C` / `PALETTE`:** Canonical hex tokens (`BLACK`, `CANVAS_BG`, `CARD_BG`, `CARD_BG_ELEVATED`, `CARD_BORDER`, `DARK_INK="#010101"`, `BLUE`, `YELLOW`, `TEAL`, `GREEN`, `RED`, `ORANGE`, `GOLD`, `PURPLE`, `PINK`, `WHITE`, `GREY_A`..`GREY_E`).
- **`load_symbol_palette(storyboard_or_path) -> dict[str, str]`:** Extracts `{symbol: hex}` from `director_storyboard.json`.
- **`ProseText(text, font_size=34, color=WHITE, font="CMU Serif", backstroke=False, backstroke_width=4.0, **kwargs) -> Text`**
- **`MonoText(text, font_size=26, color=WHITE, **kwargs) -> Text`** (pinned to bundled `JetBrains Mono NL`, avoiding ManimPango Issue `#3237`).
- **`SafeTypstProse(markup, width_pt=360.0, font_size_pt=14.0, color=WHITE, font="CMU Serif", **kwargs) -> Typst`** (auto-rewrites `#000000`/`black` -> `DARK_INK="#010101"`).
- **Named `SafeZone` constants (`x_min, x_max, y_min, y_max`):**
  - `SAFE_FRAME` (`-6.60, 6.60, -2.85, 3.55`) | `TOP_HEADER` (`-6.50, 6.50, 2.95, 3.60`)
  - `MAIN_STAGE` (`-6.40, 6.40, -2.75, 2.75`) | `LEFT_ZONE` (`-6.40, -0.25, -2.75, 2.75`) | `RIGHT_ZONE` (`0.25, 6.40, -2.75, 2.75`)
  - `EQUATION_DOCK` (`-6.40, 6.40, 1.80, 2.85`) | `LOWER_STAGE` (`-6.40, 6.40, -2.75, 1.65`)
  - `BOTTOM_CAPTION_SAFE` (`-7.11, 7.11, -4.00, -2.90`) — **reserved empty for captions**.
- **`fit_in_zone(mobj, zone, buff=0.15, min_height_floor=0.22, allow_upscale=False, strict=False, scene=None) -> Mobject`:** Uniformly scales & centers `mobj` inside `zone`; logs `LEGIBILITY_FLOOR_WARNING` (or raises `LayoutLegibilityError` if `strict=True`) when glyphs shrink `< 0.22`.
- **`StageManager` (`self.stage`):**
  - `.register(name, mobj, zone=None, ignore_overlap=False) -> Mobject`
  - `.clear_except(*keep, run_time=0.5) -> AnimationGroup | None` (also `stage_clear_except(scene, *keep)`)
  - `.dim_except(*focus, opacity=0.25, run_time=0.4) -> AnimationGroup | None`
  - `.badge(text, color=YELLOW_C, corner=UR) -> VGroup`

### 1.2 TeX-Free Math & All 10 `Safe*` Wrappers (Zero TeX Live Required)
- **`Formula(expr, color_map=None, engine=None, font_size=44, backstroke=False, color=WHITE, **kwargs) -> MathTypst | MathTex`:**
  - Accepts raw LaTeX (`r"\kappa = \frac{{{ P_o - P_e : num }}}{{{ 1 - P_e : den }}}"`) or Typst math. Preserves `{{ expr : label }}` groups through `tex2typst` and colors named groups via `color_map={"num": _C.BLUE}` or `.select("num").set_color(...)`. Defaults to `engine="typst"` (`CTL_MATH_ENGINE` env override; opt-in `engine="latex"`).
- **`morph_formula(eq1, eq2, key_map=None, path_arc=-0.17, lag_ratio=0.03, run_time=1.2) -> Animation`:** Part-by-part morph over matching `{{ expr : label }}` groups (fallback: `TransformMatchingShapes`).
- **`SafeDecimal(number=0.0, num_decimal_places=2, unit=None, font_size=36, color=WHITE)`** & **`SafeInteger(number=0, unit=None, font_size=36, color=WHITE)`**: exposes `.get_value()`, `.set_value(x)`.
- **`SafeNumberLine(x_range=None, length=10.0, include_numbers=True, font_size=28, color=GREY_B)`**: adds **`.add_band(a, b, color, label=None, opacity=0.35, height=0.28) -> VGroup`** (for interval bands like Landis & Koch).
- **`SafeAxes(x_range=None, y_range=None, x_length=9.0, y_length=4.6, tips=False)`**: TeX-free `.get_x_axis_label`, `.get_y_axis_label`, `.get_graph_label`, `.get_T_label` (accepting `is_math=True|False`).
- **`SafeVariable(var, label, num_decimal_places=2, is_math=True, color=YELLOW_C, label_color=WHITE, font_size=36)`**: exposes `.tracker` (`ValueTracker`), `.value` (`SafeDecimal`), `.label`.
- **`SafeMatrix(entries, h_buff=1.0, v_buff=0.7, bracket_color=GREY_A, is_math=False, font_size=32, color=WHITE)`**: pure Cairo brackets + `.get_entry(r, c)`, `.get_entries()`, `.cell_rect(r, c, color=YELLOW_C, buff=0.12)`.
- **`SafeBraceLabel(mobj, label, direction=DOWN, is_math=False, color=WHITE, buff=0.12, font_size=30)`**
- **`SafeBarChart(values, bar_names=None, y_range=None, x_length=8.0, y_length=4.2, bar_colors=None)`** + TeX-free `.get_bar_labels(...)`.
- **`SafeSampleSpace(height=4.0, width=4.0)`**: TeX-free `.add_title`, `.get_division_along_dimension`, `.get_subdivision_braces_and_labels(..., is_math=False)`.
- **`SafeTitle(text, color=WHITE, font_size=36, underline_color=GREY_D)`** (auto-fits `TOP_HEADER`).
- **`SafeBullets(*items, font_size=28, color=WHITE, bullet="•", buff=0.28)`** (keep `<= 4` concise items).
- **`SafeLabeledDot(label, radius=0.32, color=BLUE_C, label_color=DARK_INK, font_size=24)`**
- **`SafeGraph(vertices, edges, layout="spring", vertex_color=BLUE_C, edge_color=GREY_B, label_color=DARK_INK)`** (for `<= 5` nodes; use D2 for larger diagrams).

### 1.3 `AnchorOverlayCard(ImageMobject)` & Safe Grouping
Always load compiled assets via `card = self.load_card(asset_id, zone=MAIN_STAGE, register_as=None, buff=0.15)` (uses `BICUBIC` resampling and raises `ValueError` if `LANCZOS`/`ANTIALIAS` is passed):
- `.point_at(u, v) -> np.ndarray`: exact 4-corner affine projection from normalized `[0, 1]^2` (top-left origin) surviving `.scale()`, `.shift()`, `.to_edge()`, and `.rotate()`.
- `.anchor_rect(name, buff=0.04, color=YELLOW_C, stroke_width=3.0, corner_radius=0.06, fill_opacity=0.0) -> RoundedRectangle`
- `.spotlight(name: str | list[str], color=YELLOW_C, dim_opacity=0.65, buff=0.04, border_width=3.0, z_index=5.0) -> VGroup` (4-quadrant `#000000` dim mask + highlight border; exempt from overlap QA).
- `.arrow_to(anchor_name, target_mobj, side=RIGHT, target_side=LEFT, color=BLUE_C, curved=True, angle=-0.35, buff=0.12) -> VMobject`
- `.camera_zoom_to(anchor_name, camera_frame, pad_factor=1.35, min_frame_width=3.2) -> Animation` (pass `self.camera.frame`).
- `.route_mobject(edge_id, color=YELLOW_C, stroke_width=4.0) -> VMobject`: projects a static D2 / Matplotlib `routes[edge_id]` polyline into world space (use for static highlights or non-dot overlays).
- `.trace_route(edge_id, *, color=YELLOW_C, dot_color=None, stroke_width=4.5, dot_radius=0.10, run_time=1.5, rate_func=linear, z_index=None) -> tuple[VMobject, Dot, AnimationGroup]`: **Pixel-Perfect Orthogonal D2 Route Tracing Law** — returns `(route, dot, anim)` ready for `self.play(anim)`. Uses arc-length-parameterized `UpdateFromAlphaFunc(..., introducer=True)` so the stroke hugs every 90° corner vertex with zero chamfering, the leading dot stays locked to the stroke tip (`0.000` error across unequal segments), and both `route` and `dot` remain in `self.mobjects` after `self.play(anim)` (tagged `_ctl_ignore_overlap = True` and `_ctl_parent_card = self`, layered cleanly above the card via `z_index`). **NEVER use `TracedPath(dot.get_center)`** (30fps sampling chamfers 90° corners, caught by `CTL013`) **or naive `Create(route)` + `MoveAlongPath(dot, route)`** (mutates `route` in place causing `alpha^2` dot lag and curve-index vs arc-length desync on L-shaped routes in ManimCE `v0.22.1`).
- **`card_group(*mobs) -> Group`** (NEVER `VGroup`!) and **`swap_cards(old_card, new_card, run_time=0.8) -> FadeTransform`** (NEVER `Transform`!).

### 1.4 `AudioTimeline` & `LectureScene(MovingCameraScene)`
`LectureScene.setup()` initializes pure-black canvas, bundled fonts, `self.stage`, and `self.timeline` (auto-loading `../../03_audio/<scene_id>_audio_manifest.json` or `CTL_AUDIO_MANIFEST`):
- `self.timeline.begin_beat(beat_id)` (runs `self.verify_frame(f"{beat_id}:beat_start")`)
- `self.timeline.wait_until(cue_id, min_wait=0.0) -> float`
- `self.timeline.span(start_cue, end_cue, min_run_time=0.3, max_run_time=None) -> float`
- `self.timeline.remaining_until(cue_id, min_run_time=0.3) -> float`
- `self.timeline.visual_hold(duration_s=None) -> float`
- `self.timeline.finish_beat(beat_id)` (runs `self.verify_frame(f"{beat_id}:beat_end")` and pads to `timeline_end_s`)
- `self.verify_frame(label)` — checks `EDGE_OVERFLOW`, `CAPTION_ZONE_INTRUSION`, `IMAGE_BUDGET_EXCEEDED` (`>5`), and `MOBJECT_OVERLAP` (`IoU > 0.08` or `IoMin > 0.15`).
- `tear_down()` automatically writes `actual_beat_offsets.json` and `geometry_report.json`.

---

## 2. `render_assets.py` Payload Contracts (`scenes[].assets[]`)

Every `AssetSpec` declares `{asset_id, producer, template, spec, expected_anchors, expected_routes, width_px (default 1200), dpr (default 3)}`.

### Producer 1: `producer: "html_card"` (Playwright Chrome + Bundled `.ttf` Fonts)
- **Shared Optional Corner Attribution (all 5 templates — ONLY in-video book attribution permitted):** `source_citation?: str` renders a subtle, muted bottom-right `.card-citation` footer (`data-role="citation"`, `#6E7681`, `12.5px`) inside `#card-root` via `templates/_base_card.html` (with dedicated bottom padding in `templates/ui_mockup_card.html`). Omitting it leaves rendered pixels unchanged. It emits no `data-anchor`, stays strictly inside `SAFE_FRAME`, and is automatically excluded from `L09` rendered word-count/overlap caps and `L11b`/`L11d`/`L11e`/`L11f` leak scans (while `L11a` bans companion-handout mentions everywhere, and `L11b`/`L11e` ban spoken book/author shoutouts and `"Further Reading"` end cards across all beats — credit books/authors in the YouTube description instead).

1. **`template: "trace_review_card"`**
   - `spec`: `{title, subtitle?, badge?, context_meta?: dict|str, turns: [{role, label?, text, anchor_id?, highlight_spans?: [{substring, anchor_id?, tone?: "yellow"|"blue"|"green"|"red"}]}], annotators?: [{name, verdict: "PASS"|"FAIL"|..., rationale?, anchor_id?}], source_citation?}`
2. **`template: "rubric_diff_card"`**
   - `spec`: `{title, subtitle?, badge?, mode?: "side_by_side"|"unified", before_label?: "Before", after_label?: "After", hunks: [{section_title?, anchor_id?, before, after, auto_word_diff?: true, pills?: [{label, tone?}]}], source_citation?}`
3. **`template: "code_card"`** (Pygments syntax highlighting, zero-ligature `JetBrains Mono NL`)
   - `spec`: `{title, subtitle?, language?: "python", code, line_start?: 1, diff_lines?: {added?: [int], removed?: [int]}, groups?: [{start_line, end_line, anchor_id, label?}], source_citation?}`
   - Automatically emits `data-anchor="line-<N>"` (hyphenated, e.g. `line-1`, `line-4`) plus each group's `anchor_id`.
4. **`template: "ui_mockup_card"`**
   - `spec`: `{app_title, badge?, sidebar_items?: [{label, active?, status_dot?: "green"|"red"|"yellow"|"blue", anchor_id?}], main_pane: {header?, blocks: [{kind: "kv"|"table"|"code"|"badge_row"|"text", content, anchor_id?}]}, action_bar?: [{label, style?: "primary"|"danger"|"ghost", anchor_id?}], source_citation?}`
5. **`template: "comparison_card"`**
   - Table mode: `{title, subtitle?, badge?, columns: [str], rows: [{anchor_id?, cells: [str | {text, mono?, tone?, anchor_id?}]}], source_citation?}`
   - Panel mode: `{title, subtitle?, badge?, panels: [{heading, tone?, anchor_id?, bullets: [str]}], source_citation?}`

### Producer 2: `producer: "d2_diagram"` (`d2lang v0.12.1` TALA)
- `spec`: `{d2_source, raw_d2?: false, layout?: "tala", theme?: 201, pad?: 40, anchor_aliases?: {d2_id: alias}, route_aliases?: {"src -> dst" | label | id: alias}}`
- Built-in classes from `templates/d2_3b1b_preamble.d2`: `phase_blue`, `phase_green`, `phase_purple`, `step`, `decision`, `loop_back`.
- Exports every shape ID to `anchors` and every connection polyline to `routes` (plus `anchor_aliases`/`route_aliases`), failing fast if diagram/PNG aspect drift `> 1%`.

### Producer 3: `producer: "mpl_chart"` (`3b1b_dark.mplstyle`, 300 DPI Transparent)
- `spec.chart_type` values & auto-exported anchors/routes:
  - `"heatmap"`: `{values: 2D, x_labels?, y_labels?, cmap?: "mako", fmt?: ".2f", annot?: true, vmin?, vmax?, mask?, title?, xlabel?, ylabel?}` -> anchors: `plot_area`, `row_<r>`, `col_<c>`, `cell_<r>_<c>`.
  - `"histogram_ci"`: `{samples: [float], bins?: 25, kde?: true, ci_low?, ci_high?, point_estimate?, null_value?, title?, xlabel?, ylabel?}` -> anchors: `plot_area`, `ci_band`, `point_estimate`, `null_line`.
  - `"scatter_clusters"`: `{clusters: [{x, y, label?, color?, size?, alpha?, anchor_id?}], pareto_frontier?: [[x, y], ...], callouts?: [{anchor_id, x0, y0, x1, y1}], title?, xlabel?, ylabel?}` -> anchors: `plot_area`, `<cluster anchor_id>`, `<callout anchor_id>`; route: `pareto_frontier`.
  - `"multi_panel_bar_line"`: `{title?, nrows?, ncols?, panels: [{kind: "bar"|"line", title?, xlabel?, ylabel?, x?, y?, yerr?, series?, color?, anchor_id?, regions?: [{anchor_id, x0, y0, x1, y1}]}]}` -> anchors: `panel_<i>`, `<panel anchor_id>`, `<region anchor_id>`.

---

## 3. AST Linter (`CTL001`–`CTL016`) & Top-11 RITL-DOC Repair Recipes

| Rule | Severity | Catches |
|---|---|---|
| `CTL001` | ERROR | ManimGL APIs (`ShowCreation`, `TexMobject`, `GraphScene`, `.get_graph`, `CONFIG`), banned plugins (`manim_voiceover`, `manim_dsa`, `manim_ml`), Pi creatures |
| `CTL002` | ERROR | All 10 hidden TeX classes in `typst` mode (`MathTex`, `Tex`, `DecimalNumber`, `NumberLine`, `Axes`, `Variable`, `Matrix`, `Brace.get_text`, `BarChart`/`SampleSpace`, `Title`/`BulletedList`/`LabeledDot`/`Graph(labels=True)`, `TransformMatchingTex`) |
| `CTL003` | ERROR | Non-raw LaTeX string literals (`"\frac"` -> `\f` control char; always use `r"..."`) |
| `CTL004` | ERROR | `LANCZOS` / `ANTIALIAS` resampling (crashes Pillow `PERSPECTIVE`) |
| `CTL005` | ERROR | `VGroup(...)` or `Transform(...)` wrapping `ImageMobject` / `AnchorOverlayCard` |
| `CTL006` | ERROR | Direct `SVGMobject(...)` loading external SVGs |
| `CTL007` | ERROR | `mob.points += ...` in-place mutation & `manim.camera.*` imports (`v0.30` compat) |
| `CTL008` | ERROR | Unsafe imports/calls (`subprocess`, `requests`, `urllib`, `shutil`, `os.system`, `eval`, `exec`, write `open`) |
| `CTL009` | ERR/WARN | Unknown beat/cue IDs vs `03_audio/<scene_id>_audio_manifest.json` |
| `CTL010` | ERROR | Pure black (`#000000`/`black`) ink inside `Typst`/`SafeTypstProse`/`Formula` (use `DARK_INK`) |
| `CTL011` | WARN | Fragile primitives (`MarkupText`, `Code`, `Table`, `ThreeDScene`, `DiGraph` `path_arc`, raw `Scene` base) |
| `CTL012` | ERR/WARN | Unknown `asset_id`, anchor key, or route key (`route_mobject` / `trace_route`) vs `assets/asset_index.json` |
| `CTL013` | ERROR | `TracedPath(...)` used with orthogonal D2 `.route_mobject(...)` (chamfers 90° corners; use `card.trace_route(edge_id, ...)`) |
| `CTL014` | ERROR | Greek Unicode glyphs (`α`, `κ`, `σ`, etc.) in CMU Serif text (`SafeTitle`, `ProseText`, `SafeBullets`, `_CMUText`, or explicit CMU `font=`) — spell out Greek names or use `Formula(...)` / `ProseText(..., font="Inter")` |
| `CTL015` | ERROR | `Indicate(...)` targeting a filled container (filled `RoundedRectangle`/`Rectangle`/`BackgroundRectangle`, `stage.badge`, `card.spotlight`, or filled card/pill `VGroup`) — washes out dark-glass fill; use border-only `Circumscribe(..., fade_out=True)` |
| `CTL016` | ERROR | Standalone YouTube visual leak in on-screen text constructors/wrappers (`"Further Reading"`, `"Chapter N"`, `"Figure N-M"`, `"p. N"`, `"Trace #N"`, companion/study-sheet banners; mirrors Gate A `L11`) |

### Top-11 ManimCE `v0.22.1` RITL-DOC Repair Recipes
1. **`TypeError: All submobjects must be of type VMobject`:** Replaced `VGroup(card, arrow)` with `card_group(card, arrow)` (`Group`).
2. **`ValueError: unknown resampling filter` (Pillow `PERSPECTIVE`):** Remove `LANCZOS`; keep `AnchorOverlayCard`'s `BICUBIC` default.
3. **`FileNotFoundError: latex` during render:** Replace hidden TeX class (`Axes`, `DecimalNumber`, `Brace.get_text`, `Title`, etc.) with its `Safe*` / `Formula` equivalent.
4. **`FormulaCompileError` on `tex2typst` / `MathTypst`:** Prefix string with `r"..."`, avoid unescaped `%`, or simplify custom LaTeX macros; verify via `schemas.py validate`.
5. **Dark text inside bright Typst pill disappears (turns white):** Replace `#000000` / `black` with `DARK_INK` (`#010101`).
6. **`AttributeError: 'Axes' object has no attribute 'get_graph'`:** ManimCE uses `axes.plot(fn, x_range=..., color=...)` (not ManimGL `.get_graph`).
7. **Card `Transform` assertion / visual glitch:** Replace `Transform(card_a, card_b)` with `swap_cards(card_a, card_b)` (`FadeTransform`).
8. **`KeyError: Unknown anchor` / `Unknown route`:** Inspect `04_scenes/<scene_id>/assets/<asset_id>.anchors.json` keys and check `expected_anchors`/`expected_routes` in `director_storyboard.json`.
9. **Beat timing overrun (`actual_beat_offsets.json` `overrun_s > 0`):** Drive animation `run_time` from `self.timeline.span(c1, c2)` or `self.timeline.remaining_until(c2)` instead of hardcoded durations.
10. **Text wrap shifts between 480p15 draft and 1080p30 final:** Never share a single `--media_dir`; always render via `render_scene.py`, which isolates `.manim_media/{draft_480p15,final_1080p30}/` and runs `--disable_caching`.
11. **Glowing trace chamfers 90° corners or dot detaches on an orthogonal D2 line:** Replace `TracedPath(dot.get_center)` (caught by `CTL013`) or naive `Create(route)` + `MoveAlongPath(dot, route)` (which lags at `alpha^2` and desyncs across unequal L-segments in ManimCE `v0.22.1`) with `route, dot, anim = card.trace_route(edge_id, color=..., run_time=...)` followed by `self.play(anim)` for exact 90° corners and pixel-locked arc-length dot sync.
