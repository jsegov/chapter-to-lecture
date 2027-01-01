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
    FULL_BLEED,
    CTL_PLANES,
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
    # V4 CinemaKit v2 & V5 Motion Grammar
    SafeIcon,
    list_icons,
    StageGlow,
    GlassCard,
    MetricStatCard,
    CalloutBanner,
    HeaderBar,
    EditorialFrame,
    ParallaxDiorama,
    Ease,
    enter,
    exit_mob,
    stagger_enter,
)
```

### 1.1 Theme, Typography & Layout Zones
- **`_C` / `PALETTE`:** Canonical hex tokens (`BLACK`, `CANVAS_BG`, `CARD_BG`, `CARD_BG_ELEVATED`, `CARD_BORDER`, `DARK_INK="#010101"`, `BLUE`, `YELLOW`, `TEAL`, `GREEN`, `RED`, `ORANGE`, `GOLD`, `PURPLE`, `PINK`, `WHITE`, `GREY_A`..`GREY_E`), mirrored 1:1 in `skills/chapter-to-lecture/assets/ctl_tokens.json` (`ctl_tokens.py`).
- **`load_symbol_palette(storyboard_or_path) -> dict[str, str]`:** Extracts `{symbol: hex}` from `director_storyboard.json`.
- **`ProseText(text, font_size=34, color=WHITE, font="CMU Serif", backstroke=False, backstroke_width=4.0, **kwargs) -> Text`**
- **`MonoText(text, font_size=26, color=WHITE, **kwargs) -> Text`** (pinned to bundled `JetBrains Mono NL`, avoiding ManimPango Issue `#3237`).
- **`SafeTypstProse(markup, width_pt=360.0, font_size_pt=14.0, color=WHITE, font="CMU Serif", **kwargs) -> Typst`** (auto-rewrites `#000000`/`black` -> `DARK_INK="#010101"`).
- **Named `SafeZone` constants (`x_min, x_max, y_min, y_max`):**
  - `SAFE_FRAME` (`-6.60, 6.60, -2.85, 3.55`) | `TOP_HEADER` (`-6.50, 6.50, 2.95, 3.60`)
  - `MAIN_STAGE` (`-6.40, 6.40, -2.75, 2.75`) | `LEFT_ZONE` (`-6.40, -0.25, -2.75, 2.75`) | `RIGHT_ZONE` (`0.25, 6.40, -2.75, 2.75`)
  - `EQUATION_DOCK` (`-6.40, 6.40, 1.80, 2.85`) | `LOWER_STAGE` (`-6.40, 6.40, -2.75, 1.65`)
  - `BOTTOM_CAPTION_SAFE` (`-7.11, 7.11, -4.00, -2.90`) — **reserved empty for captions**.
  - `FULL_BLEED` (`-7.1111, 7.1111, -4.00, 4.00`) — exact `[0, 0, 1920, 1080]` canvas for unboxed `ParallaxDiorama` & `bezel=False` full-bleed `mount_video_slot` pass-throughs (`_ctl_plane="diorama"`).
- **`fit_in_zone(mobj, zone, buff=0.15, min_height_floor=0.22, allow_upscale=False, strict=False, scene=None) -> Mobject`:** Uniformly scales & centers `mobj` inside `zone`; logs `LEGIBILITY_FLOOR_WARNING` (or raises `LayoutLegibilityError` if `strict=True`) when glyphs shrink `< 0.22`.
- **`StageManager` (`self.stage`):**
  - `.register(name, mobj, zone=None, ignore_overlap=False) -> Mobject`
  - `.clear_except(*keep, run_time=0.5) -> AnimationGroup | None` (also `stage_clear_except(scene, *keep)`)
  - `.dim_except(*focus, opacity=0.25, run_time=0.4) -> AnimationGroup | None`
  - `.dock(name_or_mob, *, zone=EQUATION_DOCK, scale=0.58, run_time=0.6, buff=0.12, rate_func=None) -> Animation` *(V5 object-permanence shrink-and-glide)*
  - `.rack_focus(*keep, scrim_opacity=0.52, scrim_color=SCRIM_BG, run_time=0.45) -> AnimationGroup` *(V5 `_ctl_plane="scrim"` dimming backdrop behind `keep` targets without wiping them)*
  - `.handoff(old_name, new_mob, *, style="morph"|"match", run_time=0.8, new_name=None, zone=None) -> Animation` *(V5 continuity transform replacing registered `old_name`)*
  - `.badge(text, color=YELLOW_C, corner=UR) -> VGroup`

### 1.2 TeX-Free Math & All 10 `Safe*` Wrappers (Zero TeX Live Required)
- **Full 21-item hidden-TeX ban list in `math_engine="typst"` mode (`CTL002`):** Never call raw `MathTex`, `Tex`, `DecimalNumber`, `Integer`, `NumberLine`, `Axes`, `Variable`, `Matrix`, `DecimalMatrix`, `IntegerMatrix`, `Brace.get_text`, `Brace.get_tex`, `BarChart`, unwrapped `SampleSpace`, `Title`, `BulletedList`, `Label`, `LabeledDot`, `TransformMatchingTex`, `Graph(..., labels=True)`, or `DiGraph(..., labels=True)`.
- **Banned ManimGL APIs (`CTL001`):** `ShowCreation`, `TexMobject`, `TextMobject`, `GraphScene`, `.get_graph`, `CONFIG`, `FadeInFrom`, `FadeInFromDown`, `FadeInFromLarge`, `OldTex`.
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

### 1.4 `AudioTimeline`, `LectureScene(MovingCameraScene)` & Plane-Aware QA
`LectureScene.setup()` initializes the stage backdrop (`#000000` or bundled `obsidian_<mood>.png` when `CTL_AMBIENT_CANVAS=1` via `self.camera.background_image`, tagged `_ctl_is_backdrop=True` / `_ctl_plane="backdrop"`), bundled fonts, `self.stage`, and `self.timeline` (auto-loading `../../03_audio/<scene_id>_audio_manifest.json` or `CTL_AUDIO_MANIFEST`). Relevant render env vars injected by `render_scene.py`:
- **`CTL_AMBIENT_CANVAS`:** `"1"` (default, loads mood backdrop from `assets/backgrounds/`) or `"0"` (pure `#000000`).
- **`CTL_SCENE_MOOD`:** `"curiosity"` | `"build"` | `"derivation"` | `"resolution"` (selects `obsidian_<mood>.png`).
- **`CTL_RENDER_QUALITY`:** `"draft"` | `"final"` (switches `mount_video_slot` between draft keyframe display and final `video_overlays.json` compositing).

Core `AudioTimeline` & `LectureScene` methods:
- `self.timeline.begin_beat(beat_id)` (runs `self.verify_frame(f"{beat_id}:beat_start")`)
- `self.timeline.wait_until(cue_id, min_wait=0.0) -> float`
- `self.timeline.word_time(phrase, *, beat_id=None, occurrence=1, edge="start"|"end") -> float` *(V5 syllable/word timestamp lookup from `beat.words[]`)*
- `self.timeline.wait_until_word(phrase, *, beat_id=None, occurrence=1, offset_s=0.0, min_wait=0.0, edge="start") -> float` *(V5 frame-snapped word wait with late-miss logging)*
- `self.timeline.span(start_cue, end_cue, min_run_time=0.3, max_run_time=None) -> float`
- `self.timeline.remaining_until(cue_id, min_run_time=0.3) -> float`
- `self.timeline.visual_hold(duration_s=None) -> float`
- `self.timeline.finish_beat(beat_id)` (runs `self.verify_frame(f"{beat_id}:beat_end")` and pads to `timeline_end_s`)
- `self.wait_to(t_s: float) -> float`: advances playback to absolute scene timestamp `t_s` (`0.0` if already past).
- `self.camera_push(scale=0.92, target=None, *, run_time=0.8, rate_func=Ease.in_out_cubic, caption_safe_bias=True) -> Animation` & `self.camera_reset(*, run_time=0.65, rate_func=Ease.in_out_cubic) -> Animation`.
- `self.pin_to_hud(mobj, *, z_index=50.0) -> Mobject` *(V5 stateless viewport-locked HUD updater so camera pushes/dollies never clip `HeaderBar` out of `SAFE_FRAME`)*.
- `self.swap_header(title, *, act_label=None, step_index=None, step_total=None, accent_color="#58C4DD", badge_text=None, badge_color=None, font_size=32, font="CMU Serif", run_time=0.4, sfx="whoosh_in", hud_pinned=True) -> HeaderBar`: smoothly swaps `TOP_HEADER` chrome (`pin_to_hud` automatically enabled when `hud_pinned=True`, detaching old updaters on swap).
- `self.hide_header(run_time=0.25) -> Animation | None` *(V5 clean exit animation clearing top chrome before full-bleed cinema shots)*.
- `self.is_asset_fallback(asset_id: str) -> bool`: reads `<asset_id>.anchors.json` and returns `True` if Gate B.5 or `--no-genmedia` triggered deterministic fallback.
- `self.load_diorama(asset_id, *, overscan=1.06, scrim_color="#05080E", register_as=None, fallback_title=None, fallback_subtitle=None, fallback_icon=None, accent_color="#58C4DD") -> ParallaxDiorama | GlassCard` *(V5 preferred loader for multi-layer `1..6` editorial plates — full-bleed unboxed diorama with calibrated parallax, rack-focus scrim, and automatic `GlassCard` fallback)*.
- `self.load_editorial_frame(asset_id, *, zone=LEFT_ZONE, layer="layer_0", accent_color="#58C4DD", eyebrow=None, caption=None, corner_radius=0.18, bezel_pad=0.12, buff=0.15, glow=True, register_as=None, fallback_title=None, fallback_subtitle=None, fallback_icon=None) -> EditorialFrame | GlassCard`: dark-glass framed plate (single-layer editorial insets only; use `load_diorama()` for `layers >= 2`).
- `self.mount_video_slot(asset_id, *, zone=LEFT_ZONE, duration_s, start_cue=None, start_s=None, accent_color="#58C4DD", eyebrow=None, caption=None, corner_radius=0.18, fade_in_s=0.25, fade_out_s=0.25, apply_saturation_grade=False, strip_audio=True, register_as=None, bezel=None) -> Group`: previews RGBA keyframe in `draft` and records `VideoOverlaySpec` to `video_overlays.json` in `final`. Defaults to `bezel=(zone != FULL_BLEED)`: when `bezel=False` + `zone=FULL_BLEED`, emits `[0, 0, res_w, res_h]`, `corner_radius_px=0`, `_ctl_plane="diorama"` for mask-free Step-4 pass-through (zero double-bezel on `act_stinger_v2`!).
- `self.sfx(cue_name, *, offset_s=0.0, volume_db=0.0, beat_id=None, align="start"|"apex", anim_run_time=0.0) -> bool`: schedules a D-minor studio micro-SFX cue (`align="apex"` applies `-0.08s` lead-in for swells `whoosh_in`/`whoosh_out`/`bloom_formula` and `+0.5 * anim_run_time` for percussive impacts, preserving `450 ms` refractory gating).
- **Plane-Aware `self.verify_frame(label)` (`CTL_PLANES = ("backdrop", "diorama", "scrim", "content", "hud")`):**
  - Unwraps anonymous plain `Group` wrappers (`FadeIn(a, b, c)`) without masking named containers.
  - Checks `EDGE_OVERFLOW` & `CAPTION_ZONE_INTRUSION` strictly on `plane in ("content", "hud")` (zero false positives on full-bleed `"diorama"` / `"scrim"` / `"backdrop"`!).
  - Checks `MOBJECT_OVERLAP` (`IoU > 0.08` or `IoMin > 0.15`) strictly intra-plane (`content × content` and `hud × hud`; cross-plane stacking is legal).
  - Enforces `IMAGE_BUDGET_EXCEEDED` at `<= 5` distinct top-level image assets AND `<= 8` total raw `ImageMobject`s (supports 4–6 layer `ParallaxDiorama` + 1 card cleanly).
- `tear_down()` automatically writes `actual_beat_offsets.json`, `geometry_report.json`, and (when used) `video_overlays.json` & `sfx_events.json`.

### 1.5 `CinemaKit` v2 & V5 Unboxed `ParallaxDiorama`
See [`references/visual_craft_and_genmedia.md`](./visual_craft_and_genmedia.md) for visual craft guidelines & usage recipes:
- **`ParallaxDiorama(Group)`** *(loaded via `self.load_diorama(...)`)*: edge-to-edge `FULL_BLEED × overscan` (`1.06`) unboxed `1..6` layer diorama (`layer_0` `z=0.0`, built-in rack-focus `self.scrim` `z=1.0`, foreground `layer_1..N-1` `z=2.0 + 0.5*(k-1)`). Calibrated parallax updaters: registered wireframe `layer_1` (`-0.045` shift / `+0.035` zoom), spatial depth `layer_2..5` (`-0.14` / `+0.08`), HUD callouts (`-0.16`, `z=5.0`). Choreography methods: `.dolly_to(anchor_or_uv, *, scale=0.68, run_time=1.0)`, `.pan_to(anchor_or_uv, *, run_time=1.0)`, `.reveal_layer(layer_key="layer_1", *, scrim_opacity=0.48, parallax_mode="registered"|"spatial", run_time=0.65)`, `.set_scrim(opacity, *, run_time=0.4)`, `.add_hud_callout(anchor_or_uv, label, *, offset, accent_color=BLUE_C, font="Inter")`, `.start_micro_drift(amplitude_scale=0.03, period_s=12.0)` / `.stop_micro_drift()` *(dioramas ONLY — must stop before math beats per `CTL018`)*.
- **`SafeIcon(name, *, color="#FFFFFF", size=0.42, stroke_width=2.4, opacity=1.0) -> VGroup`** & **`list_icons() -> list[str]`**: pure Manim `VMobject` icons built from `assets/icons/lucide_paths.json` (**96** curated stroke-only ISC Lucide icons; `CTL006`-safe, zero external `SVGMobject`).
- **`StageGlow(radius=2.6, color="#58C4DD", peak_opacity=0.14, rings=5, z_index=-10.0) -> VGroup`**: concentric soft ambient glow halo (`_ctl_ignore_overlap=True`).
- **`GlassCard(title, body=None, *, icon=None, eyebrow=None, accent_color="#58C4DD", width=3.8, height=None, corner_radius=0.14, fill_color="#0D1117", fill_opacity=0.94, border_color="#30363D", accent_edge="top", glow=True, title_font_size=26, body_font_size=21, font="Inter", padding=0.28)`**: dark-glass container exposing `.border` (for `CTL015`-safe `Circumscribe(card.border)`).
- **`MetricStatCard(value, label="", *, eyebrow=None, delta=None, delta_color=None, icon=None, accent_color="#FFFF00", width=3.2, height=None, corner_radius=0.14, value_font_size=44, label_font_size=21, num_decimal_places=None, unit=None, glow=True)`**: stat tile with optional delta pill & `.border`.
- **`CalloutBanner(text, *, icon=None, eyebrow=None, subtitle=None, accent_color="#FFFF00", width=None, max_width=11.6, corner_radius=0.14, font_size=30, font="CMU Serif", glow=True)`**: focal callout / Pause & Ponder banner exposing `.border`.
- **`HeaderBar(title, *, act_label=None, step_index=None, step_total=None, accent_color="#58C4DD", badge_text=None, badge_color=None, font_size=32, font="CMU Serif", hud_pinned=True)`**: top-stage header (`_ctl_plane="hud"`, `z_index=50.0`, auto-pinned on `swap_header`).
- **`EditorialFrame(image_path, *, zone=None, accent_color="#58C4DD", eyebrow=None, caption=None, aspect="4:3", corner_radius=0.18, bezel_pad=0.12, buff=0.15, glow=True, anchors_path=None)`**: dark-glass framed editorial inset exposing `.card`, `.border`, and `.overlay_layer(layer_key, *, z_offset=0.5)`.
- **Kinetic Easing & Motion Helpers:** `Ease` (`.out_cubic`, `.in_cubic`, `.out_expo`, `.out_back`, `.in_out_cubic`, `.snap`), `enter(...)`, `exit_mob(...)`, `stagger_enter(...)`.

---

## 2. `render_assets.py` Payload Contracts (`scenes[].assets[]`)

Every `AssetSpec` declares `{asset_id, producer, template, spec, expected_anchors, expected_routes, width_px (default 1200), dpr (default 3)}`.

### Producer 1: `producer: "html_card"` (Playwright Chrome + Bundled `.ttf` Fonts + `{{ icon(...) }}`)
- **Inline Lucide Icon Macro:** All HTML card & motion templates expose `{{ icon(name, color="#58C4DD", size=20, stroke_width=2.0) }}` rendering crisp inline `<svg>` strokes from the 96-icon bundled `assets/icons/lucide_paths.json` pack (zero external network fetches). `_base_card.html` uses inset-only `#card-root` dark-glass shadows so outer PNG bounds stay crisp.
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
  - `"heatmap"`: `{values: 2D, x_labels?, y_labels?, cmap?: "ctl_dark_viridis"|"mako"|..., fmt?: ".2f", annot?: true, vmin?, vmax?, mask?, masked_hatch?: false, title?, xlabel?, ylabel?}` -> anchors: `plot_area`, `row_<r>`, `col_<c>`, `cell_<r>_<c>`. *(Use `cmap="ctl_dark_viridis"` for dark-obsidian perceptual contrast and `masked_hatch: true` to cross-hatch masked/N/A cells cleanly.)*
  - `"histogram_ci"`: `{samples: [float], bins?: 25, kde?: true, ci_low?, ci_high?, point_estimate?, null_value?, title?, xlabel?, ylabel?}` -> anchors: `plot_area`, `ci_band`, `point_estimate`, `null_line`.
  - `"scatter_clusters"`: `{clusters: [{x, y, label?, color?, size?, alpha?, anchor_id?}], pareto_frontier?: [[x, y], ...], callouts?: [{anchor_id, x0, y0, x1, y1}], title?, xlabel?, ylabel?}` -> anchors: `plot_area`, `<cluster anchor_id>`, `<callout anchor_id>`; route: `pareto_frontier`.
  - `"multi_panel_bar_line"`: `{title?, nrows?, ncols?, panels: [{kind: "bar"|"line", title?, xlabel?, ylabel?, x?, y?, yerr?, series?, color?, anchor_id?, regions?: [{anchor_id, x0, y0, x1, y1}]}]}` -> anchors: `panel_<i>`, `<panel anchor_id>`, `<region anchor_id>`.

### Producers 4 & 5: `producer: "editorial_plate"` & `producer: "icon_emblem"` (Native `gemini-nano-banana-3` + 3-Stage Gate B.5)
- `spec`: `{prompt, aspect_ratio?: "4:3"|"16:9"|"1:1", image_size?: "2K"|"1K", thinking_level?: "minimal"|"medium"|"high" (default "medium"), layers?: int (1..6) | [str], reference_plates?: [str], fallback_card?: {title, subtitle?, icon?, accent_color?}}`.
- Conditioned on `<BOOK_DIR>/visual_bible.json`, baked through the 5-stage deterministic unification baker (`1 / saturation_boost` pre-comp), audited by 3-stage Gate B.5 (`NumPy` -> `gemini-decision-2` -> `gemini-helium`), routed via `--batch` to 50%-off stateless `generateContent` JSONL Batch for `layers == 1` (multi-layer & chained edits stay Standard; **NO NB3 Flex**), and degrades cleanly to `fallback_used: true` under `--no-genmedia` / `deterministic_pro`. See [`references/visual_craft_and_genmedia.md`](./visual_craft_and_genmedia.md) §3–§4.

### Producer 6: `producer: "html_motion"` (Offline `https://ctl.local/**` Playwright CDP Virtual-Clock `$0` Motion Clips)
- `template`: `"act_stinger"`, `"act_stinger_v2"` (full-bleed `bezel=False`), `"animated_code_diff"`, or any Tier-A WebScene archetype (`world_3d_orbit`, `data_morph_katex`, `terminal_notebook_replay`, `trace_stream_panel`), up to **`MOTION_MAX_DURATION_S = 45.0`** (`600.0s` for full `scene_engine: "web"` scenes — see [`references/web_scene_api.md`](./web_scene_api.md)).
- `spec`: `{title, act_label?, subtitle?, icon?, accent_color?, duration_s?, keyframe_t_s?, ...}`. Compiles via async `await Promise.resolve(window.__ctlSetTime(t_s))` to `30fps` CFR `-an` `<asset_id>.mp4` + RGBA `<asset_id>.png` keyframe; mount in `scene.py` via `self.mount_video_slot(..., bezel=False, zone=FULL_BLEED)` for full-bleed stingers.

---

## 3. AST Linter (`CTL001`–`CTL020` + `scene.html` Hook) & Top-15 RITL-DOC Repair Recipes

`hooks.json` (`len(post_hooks) == 1`) runs `uv run --no-project python lint_scene.py --hook` on both `04_scenes/<scene_id>/scene.py` (`CTL001`–`CTL020`) and `04_scenes/<scene_id>/scene.html` (auto-delegating to 100%-stdlib `lint_web_scene.py` `WCTL001`–`WCTL008`).

| Rule | Severity | Catches |
|---|---|---|
| `CTL001` | ERROR | ManimGL APIs (`ShowCreation`, `TexMobject`, `GraphScene`, `.get_graph`, `CONFIG`), banned plugins (`manim_voiceover`, `manim_dsa`, `manim_ml`), Pi creatures |
| `CTL002` | ERROR | All 21 hidden TeX classes in `typst` mode (`MathTex`, `Tex`, `DecimalNumber`, `Integer`, `NumberLine`, `Axes`, `Variable`, `Matrix`, `DecimalMatrix`, `IntegerMatrix`, `Brace.get_text`/`get_tex`, `BarChart`, `SampleSpace`, `Title`, `BulletedList`, `Label`, `LabeledDot`, `TransformMatchingTex`, `Graph`/`DiGraph(labels=True)`) |
| `CTL003` | ERROR | Non-raw LaTeX string literals (`"\frac"` -> `\f` control char; always use `r"..."`) |
| `CTL004` | ERROR | `LANCZOS` / `ANTIALIAS` resampling (crashes Pillow `PERSPECTIVE`) |
| `CTL005` | ERROR | `VGroup(...)` or `Transform(...)` wrapping `ImageMobject` / `AnchorOverlayCard` / `EditorialFrame` / `ParallaxDiorama` / `load_editorial_frame` / `load_diorama` |
| `CTL006` | ERROR | Direct `SVGMobject(...)` loading external SVGs (`SafeIcon` pure `VMobject` icons are explicitly allowed) |
| `CTL007` | ERROR | `mob.points += ...` in-place mutation & `manim.camera.*` imports (`v0.30` compat) |
| `CTL008` | ERROR | Unsafe imports/calls (`subprocess`, `requests`, `urllib`, `shutil`, `os.system`, `eval`, `exec`, write `open`) |
| `CTL009` | ERR/WARN | Unknown beat/cue IDs vs `03_audio/<scene_id>_audio_manifest.json` |
| `CTL010` | ERROR | Pure black (`#000000`/`black`) ink inside `Typst`/`SafeTypstProse`/`Formula` (use `DARK_INK`) |
| `CTL011` | WARN | Fragile primitives (`MarkupText`, `Code`, `Table`, `ThreeDScene`, `DiGraph` `path_arc`, raw `Scene` base) |
| `CTL012` | ERR/WARN | Unknown `asset_id` (across `load_card`, `load_editorial_frame`, `load_diorama`, `mount_video_slot`), anchor key, or route key (`route_mobject` / `trace_route`) vs `assets/asset_index.json` |
| `CTL013` | ERROR | `TracedPath(...)` used with orthogonal D2 `.route_mobject(...)` (chamfers 90° corners; use `card.trace_route(edge_id, ...)`) |
| `CTL014` | ERROR | Greek Unicode glyphs (`α`, `κ`, `σ`, etc.) in CMU Serif text (`SafeTitle`, `ProseText`, `SafeBullets`, `HeaderBar`, `CalloutBanner`, `_CMUText`, or explicit CMU `font=`) — spell out Greek names or use `Formula(...)` / `font="Inter"` |
| `CTL015` | ERROR | `Indicate(...)` targeting a filled container (filled `RoundedRectangle`/`Rectangle`/`BackgroundRectangle`, `stage.badge`, `card.spotlight`, `GlassCard`, `MetricStatCard`, `CalloutBanner`, `EditorialFrame`, or filled card/pill `VGroup`) — washes out dark-glass fill; use border-only `Circumscribe(card.border, fade_out=True)` |
| `CTL016` | ERROR | Standalone YouTube visual leak in on-screen text constructors/wrappers (incl. `HeaderBar`, `CalloutBanner`, `GlassCard`, `MetricStatCard`, `EditorialFrame`, `load_editorial_frame`, `load_diorama`, `mount_video_slot`, `add_hud_callout`: `"Further Reading"`, `"Chapter N"`, `"Figure N-M"`, `"p. N"`, `"Trace #N"`, companion/study-sheet banners; mirrors Gate A `L11`) |
| `CTL017` | ERROR *(morph ratio: WARN)* | **Unboxed Diorama, Double-Bezel & Box/Header Churn Hygiene:** (a) Error on `mount_video_slot(..., bezel=True)` (or missing `bezel=False`) on `act_stinger*`/`1920px` `html_motion` or `zone=FULL_BLEED`; (b) Error on `load_editorial_frame` mounting a multi-layer (`layers >= 2`) plate into `LEFT_ZONE`/`RIGHT_ZONE` instead of `load_diorama()` / `ParallaxDiorama`; (c) Error if boxed cards (`GlassCard`+`MetricStatCard`+`CalloutBanner`) exceed `5/min` or `swap_header()` exceeds `1` per `2.5` beats; (d) Warning if a Manim scene `> 60s` has `0` transforms/updaters or `FadeOut`-to-morph ratio `> 12:1` |
| `CTL018` | ERROR *(static plate: WARN)* | **Living-Frame Drift Scope (Dioramas Only — NEVER Math):** (a) Error if `.start_micro_drift()` is called without `.stop_micro_drift()` before `Formula` / `MathTypst` / `morph_formula` / `SafeAxes` in the same beat/method, or if a camera updater runs during a math derivation beat; (b) Warning if a `ParallaxDiorama` / multi-layer plate (or `load_editorial_frame` in a scene `>= 15.0s` or `>= 2` beats) has zero camera moves, zero `reveal_layer`/`overlay_layer`, and zero `start_micro_drift()` |
| `CTL019` | ERROR | **HUD-Pin Enforcement on Camera Zooms:** Error on `camera_push(...)`, `dolly_to(...)`, `camera_zoom_to(...)`, or `camera.frame.animate.set(width=...)` if `HeaderBar(..., hud_pinned=False)` or `swap_header(..., hud_pinned=False)` is active without a preceding `hide_header()` or `FadeOut` |
| `CTL020` | ERROR | **Raw ASCII Comparison / Arrow Text Leak Guard:** Error on raw ASCII `<=`, `>=`, `!=`, `->`, `<-`, `<->`, `=>` in display text constructors (`ProseText`, `Text`, `SafeTitle`, `HeaderBar`, `GlassCard`, `MetricStatCard`, `CalloutBanner`, `SafeBullets`, `SafeBraceLabel`, `add_hud_callout`; exempts `MonoText`, `Formula`, `MathTypst`, and asset-ID/path arg0). Replace with Unicode `≤`, `≥`, `≠`, `→`, `←`, `↔`, `⇒` (`font="Inter"` or `Formula(...)`) |

### Top-15 ManimCE `v0.22.1` RITL-DOC Repair Recipes
1. **`TypeError: All submobjects must be of type VMobject`:** Replaced `VGroup(card, arrow)` with `card_group(card, arrow)` (`Group`).
2. **`ValueError: unknown resampling filter` (Pillow `PERSPECTIVE`):** Remove `LANCZOS`; keep `AnchorOverlayCard`'s `BICUBIC` default.
3. **`FileNotFoundError: latex` during render:** Replace hidden TeX class (`Axes`, `DecimalNumber`, `Brace.get_text`, `Title`, etc.) with its `Safe*` / `Formula` equivalent.
4. **`FormulaCompileError` on `tex2typst` / `MathTypst`:** Prefix string with `r"..."`, avoid unescaped `%`, or simplify custom LaTeX macros; verify via `schemas.py validate`.
5. **Dark text inside bright Typst pill disappears (turns white):** Replace `#000000` / `black` with `DARK_INK` (`#010101`).
6. **`AttributeError: 'Axes' object has no attribute 'get_graph'`:** ManimCE uses `axes.plot(fn, x_range=..., color=...)` (not ManimGL `.get_graph`).
7. **Card `Transform` assertion / visual glitch:** Replace `Transform(card_a, card_b)` with `swap_cards(card_a, card_b)` (`FadeTransform`).
8. **`KeyError: Unknown anchor` / `Unknown route`:** Inspect `04_scenes/<scene_id>/assets/<asset_id>.anchors.json` keys and check `expected_anchors`/`expected_routes` in `director_storyboard.json`.
9. **Beat timing overrun (`actual_beat_offsets.json` `overrun_s > 0`):** Drive animation `run_time` from `self.timeline.span(c1, c2)`, `self.timeline.remaining_until(c2)`, or `self.timeline.wait_until_word(...)`.
10. **Text wrap shifts between 480p15 draft and 1080p30 final:** Never share a single `--media_dir`; always render via `render_scene.py`, which isolates `.manim_media/{draft_480p15,final_1080p30}/` and runs `--disable_caching`.
11. **Glowing trace chamfers 90° corners or dot detaches on an orthogonal D2 line:** Replace `TracedPath(dot.get_center)` (`CTL013`) or naive `Create(route)` + `MoveAlongPath(dot, route)` with `route, dot, anim = card.trace_route(edge_id, color=..., run_time=...)` followed by `self.play(anim)`.
12. **Multi-layer `EditorialFrame` triggers `CTL017` or double-bezel stinger:** Mount multi-layer (`layers >= 2`) editorial plates unboxed via `diorama = self.load_diorama(asset_id)` (`ParallaxDiorama`, `diorama.reveal_layer("layer_1")`) instead of caging them in `EditorialFrame` inside `LEFT_ZONE`. For full-bleed `act_stinger_v2`, pass `zone=FULL_BLEED, bezel=False` to `self.mount_video_slot(...)`.
13. **`CTL018` micro-drift error on a math beat:** Always call `diorama.stop_micro_drift()` before constructing or morphing any `Formula`, `MathTypst`, or `SafeAxes` so math equations retain `4–6s` calm reading stillness without Cairo subpixel shimmer.
14. **`CTL019` `HeaderBar` clips off-screen during `dolly_to()` / `camera_push()`:** Keep `hud_pinned=True` (default on `HeaderBar` and `swap_header()`), or call `self.play(self.hide_header())` before full-bleed cinema zooms.
15. **`CTL020` raw ASCII `<=` / `->` error in display text:** Replace ASCII comparisons/arrows (`<=`, `>=`, `!=`, `->`, `<-`, `=>`) with Unicode (`≤`, `≥`, `≠`, `→`, `←`, `⇒`) in `font="Inter"` text or render them mathematically inside `Formula(...)`.
