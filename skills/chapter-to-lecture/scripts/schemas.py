"""Locked Pydantic v2 IR schemas, canonical SHA-256 hashing, DAG/math validators & CLI.

Single source of truth for all JSON boundaries across Stages 0-6 of the
``chapter-to-lecture`` Antigravity Plugin:
  - ``project.json`` (``ProjectManifest``)
  - ``book_memory.json`` (``BookMemory``)
  - ``prep_report.json`` (``PrepReport``)
  - ``chapter_knowledge.json`` (``ChapterKnowledge``)
  - ``director_storyboard.json`` (``DirectorStoryboard``)
  - ``<scene_id>_audio_manifest.json`` (``SceneAudioManifest``)
  - ``<asset_id>.anchors.json`` (``AssetAnchorsManifest``)
  - ``actual_beat_offsets.json`` (``ActualBeatOffsets``)
  - ``render_meta.json`` (``RenderMeta``)
  - ``visual_bible.json`` (``BookVisualBible``)
  - ``video_overlays.json`` (``VideoOverlayManifest``)
  - ``sfx_events.json`` (``SfxEventManifest``)
  - ``02_pedagogy/experiments/<exp_id>.json`` (``ExperimentArtifact``)
  - ``04_scenes/<scene_id>/experiment_refs.json`` (``ExperimentRefsManifest``)
  - ``<theme_id>.json`` (``ThemeManifest``)
  - ``ear_check_report.json`` / ``critic_audit_report.json`` (``CriticAuditReport``)

CLI usage:
    python schemas.py validate <kind> <path> [--json]
"""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import os
import re
import sys
import threading
from collections import deque
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

try:
    import ctl_tokens
except ImportError:  # pragma: no cover - fallback when imported without scripts/ on sys.path
    _scripts_dir = str(Path(__file__).resolve().parent)
    if _scripts_dir not in sys.path:
        sys.path.insert(0, _scripts_dir)
    import ctl_tokens

# ---------------------------------------------------------------------------
# Locked Regexes & Annotated String Types
# ---------------------------------------------------------------------------

SHA256_PATTERN = r"^sha256:[0-9a-f]{64}$"
SLUG_PATTERN = r"^[a-z0-9][a-z0-9_-]{1,63}$"
SCENE_ID_PATTERN = r"^scene_[0-9]{2}_[a-z0-9_]+$"
HEX_COLOR_PATTERN = r"^#[0-9A-Fa-f]{6}$"

_SHA256_RE = re.compile(SHA256_PATTERN)

Sha256Str = Annotated[str, Field(pattern=SHA256_PATTERN)]
SlugStr = Annotated[str, Field(pattern=SLUG_PATTERN)]
SceneIdStr = Annotated[str, Field(pattern=SCENE_ID_PATTERN)]
HexColorStr = Annotated[str, Field(pattern=HEX_COLOR_PATTERN)]

# ---------------------------------------------------------------------------
# V6 3-Theme Identity Literals, Constants & Shared Enums
# ---------------------------------------------------------------------------

ThemeId = Literal[
    "warm_chalkboard",
    "engineering_vellum",
    "editorial_broadsheet",
]
VALID_THEME_IDS: tuple[ThemeId, ...] = (
    "warm_chalkboard",
    "engineering_vellum",
    "editorial_broadsheet",
)
THEME_IDS: tuple[ThemeId, ...] = VALID_THEME_IDS
DEFAULT_THEME_ID: ThemeId = "warm_chalkboard"

# AestheticPreset IS ThemeId — zero hidden legacy obsidian preset!
AestheticPreset = ThemeId

ThemePolarity = Literal["dark_matte", "light_paper"]
CompositingMode = Literal["chalk_key", "multiply"]
CardChromeStyle = Literal["chalk_outline", "vellum_drafting", "editorial_paper"]
CanvasTextureStyle = Literal["chalkboard_slate", "vellum_grid", "archival_paper"]
CodeSurfacePolarity = Literal["match_theme", "dark_inset"]
OmniFallbackTransition = Literal["chalk_sweep", "ink_wipe", "paper_dissolve"]
ThumbnailStrategy = Literal["natural_luminescence", "print_card_keyline"]

# Single-source legacy denylist & exception re-exported from pure-stdlib ctl_tokens (F6)
BANNED_OBSIDIAN_HEXES: frozenset[str] = ctl_tokens.BANNED_OBSIDIAN_HEXES
BANNED_OBSIDIAN_ACCENT_HEXES: frozenset[str] = ctl_tokens.BANNED_OBSIDIAN_ACCENT_HEXES
CLAUDE_TERRACOTTA_HEX: str = ctl_tokens.CLAUDE_TERRACOTTA_HEX
REMOVED_LEGACY_PRESETS: frozenset[str] = ctl_tokens.REMOVED_LEGACY_PRESETS
REMOVED_LEGACY_PLATE_IDS: frozenset[str] = ctl_tokens.REMOVED_LEGACY_PLATE_IDS
ObsidianThemeRemovedError = ctl_tokens.ObsidianThemeRemovedError

PaletteColorName = Literal[
    "BLUE",
    "YELLOW",
    "TEAL",
    "GREEN",
    "RED",
    "ORANGE",
    "PURPLE",
    "PINK",
    "WHITE",
    "INK",
    "MUTED",
    "GREY_B",
    "GREY_D",
    "PRIMARY",
    "SECONDARY",
    "POSITIVE",
    "WARNING",
    "NEGATIVE",
    "TERTIARY",
]

StyleCue = Literal["exposition", "wonder", "puzzle", "recap"]

STYLE_CUE_TO_GEMINI_STYLE: dict[str, str] = {
    "exposition": (
        "warm, brisk, conversational college lecturer explaining clearly at a whiteboard, "
        "natural lively cadence"
    ),
    "puzzle": (
        "engaged, curious, upbeat peer posing an intriguing puzzle, crisp conversational pace"
    ),
    "wonder": "warm, bright realization, expressive and clear without dragging",
    "recap": "crisp, energetic, confident synthesis with warm forward momentum",
}

VisualTier = Literal["deterministic_pro", "editorial_standard"]

VisualModality = Literal[
    "manim",
    "manim_card",
    "manim_diagram",
    "manim_chart",
    "manim_figure_overlay",
    "manim_editorial",
    "manim_motion",
    "web_scene",
]

ActName = Literal[
    "act0_stage_setting",
    "act1_hook",
    "act2_toy_sandbox",
    "act3_visual_discovery",
    "act4_formalism_reveal",
    "act5_scale_nuance",
    "act6_caveats_misconceptions",
    "act7_synthesis_callback",
]

ACT_ORDER: tuple[str, ...] = (
    "act0_stage_setting",
    "act1_hook",
    "act2_toy_sandbox",
    "act3_visual_discovery",
    "act4_formalism_reveal",
    "act5_scale_nuance",
    "act6_caveats_misconceptions",
    "act7_synthesis_callback",
)

OPENING_ACTS: frozenset[str] = frozenset({"act0_stage_setting", "act1_hook"})

MusicMood = Literal["curiosity", "build", "derivation", "resolution", "none"]

HtmlCardTemplate = Literal[
    "trace_review_card",
    "rubric_diff_card",
    "code_card",
    "ui_mockup_card",
    "comparison_card",
]

HtmlMotionTemplate = Literal[
    "act_stinger",
    "animated_code_diff",
    "act_stinger_v2",
    "world_3d_orbit",
    "data_morph_katex",
    "terminal_notebook_replay",
    "trace_stream_panel",
    "eval_harness_replay",
    "sim_playground_canvas",
    "world_map_flyin",
    "normal_relight_stage",
]

AssetProducer = Literal[
    "html_card",
    "d2_diagram",
    "mpl_chart",
    "editorial_plate",
    "icon_emblem",
    "html_motion",
    "omni_video",
    "normal_relight",
]

SfxCueName = Literal[
    "whoosh_in",
    "whoosh_out",
    "tick_soft",
    "pop_reveal",
    "bloom_formula",
    "chime_ponder",
    "thud_alert",
    "lock_click",
]

VisualBiblePlateId = Literal[
    "ref_world_campus",
    "ref_metaphor_object",
    "ref_human_cast",
    "ref_backdrop_texture",
]
PLATE_ORDER: tuple[VisualBiblePlateId, ...] = (
    "ref_world_campus",
    "ref_metaphor_object",
    "ref_human_cast",
    "ref_backdrop_texture",
)

# --- V5 Seam A Closed Literals ---

ShotType = Literal[
    "FULL_BLEED_DIORAMA",
    "PARALLAX_PUSH",
    "RACK_FOCUS_DETAIL",
    "CONCRETE_TO_SYMBOL_MORPH",
    "LIVE_PARAM_EXPLORER",
    "KINETIC_TYPO_BEAT",
    "THREE_D_ORBIT",
    "SPLIT_STAGE_COMPARE",
]

TransitionIn = Literal[
    "carry_morph",
    "spatial_pan",
    "dolly_through",
    "match_cut",
    "rack_handoff",
    "beat_cut",
    "fade_clear",
]

CameraMove = Literal[
    "static",
    "micro_drift",
    "dolly_push",
    "dolly_pull",
    "lateral_pan",
    "parallax_push",
    "orbit_3d",
]

HudHeaderMode = Literal["shown", "auto_hide", "hidden"]

SceneEngine = Literal["manim", "web"]

WebSceneArchetype = Literal[
    "world_3d_orbit",
    "data_morph_katex",
    "terminal_notebook_replay",
    "trace_stream_panel",
    "act_stinger_v2",
    "custom",
]

# --- V5 Phase 2 Closed Literals & Validators ---

MusicMode = Literal["legacy_crossfade", "vertical_stems"]

ExperimentSourceType = Literal[
    "deterministic_python_sim",
    "local_system_benchmark",
    "llm_as_system_under_test",
    "llm_simulated_raters",
]

WorldArchetype = Literal[
    "cyclic_lifecycle_campus",
    "layered_elevation_observatory",
    "constellation_archipelago",
]

WorldScopeMode = Literal["full_book", "single_chapter"]

SilhouettePoseName = Literal[
    "curious",
    "skeptical",
    "conflicted",
    "focused",
    "eureka",
    "aligned",
]

WorldDistrictStatus = Literal["completed", "active", "upcoming"]

CriticStage = Literal[
    "ear_check_3_5",
    "draft_tier0",
    "draft_tier1",
    "draft_tier2_zoom",
    "final_sanity",
]

CriticSeverity = Literal["HIGH", "MED", "LOW", "GREAT"]

CriticCategory = Literal[
    "audio_defect",
    "script_phrasing",
    "text_or_typo",
    "visual_geometry",
    "visual_sync",
    "pedagogy_gap",
    "visual_honesty",
    "pacing_advisory",
    "protected_great",
]

CriticActionability = Literal[
    "auto_fix_objective",
    "hitl_cp2_advisory",
    "protected_keep",
]

CriticReportStage = Literal["ear_check", "draft_screen", "final_sanity"]

FORBIDDEN_CHAPTER_LABEL_RE = re.compile(
    r"\b(?:chapter\s*\d+|ch\.?\s*\d+)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Strict Base Model
# ---------------------------------------------------------------------------


class StrictModel(BaseModel):
    """Base Pydantic v2 model forbidding extra keys and validating assignments."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)


# ---------------------------------------------------------------------------
# 1. Project Manifest Schema (`project.json`)
# ---------------------------------------------------------------------------


class ProjectConfig(StrictModel):
    fps: Literal[30] = 30
    resolution: tuple[int, int] = (1920, 1080)
    figure_policy: Literal["redraw_first", "embed_personal_only"] = "redraw_first"
    math_engine: Literal["typst", "latex"] = "typst"
    card_renderer: Literal["playwright", "takumi"] = "playwright"
    tts_model: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = "gemini-3.8-flash-tts"
    tts_mode: Literal["standard", "flex", "batch"] = "standard"
    saturation_boost: float = Field(1.00, ge=1.0, le=1.5)
    target_lufs: float = Field(-14.0, ge=-24.0, le=-10.0)
    music_enabled: bool = True
    # --- V4 additions (all defaulted for 100% v1.0 compatibility) ---
    visual_tier: VisualTier = "editorial_standard"
    enable_ambient_canvas: bool = True
    enable_bloom: bool = False
    enable_sfx: bool = True
    scene_edge_fade_s: float = Field(0.25, ge=0.0, le=1.0)
    # --- V5 additions (Seam A — all defaulted for 100% v1.0-v4 compatibility) ---
    web_scene_workers: int = Field(4, ge=1, le=8)
    enable_web_gate_c: bool = True
    # --- V5 Phase 2 additions (all defaulted for 100% v1.0-v5.1 compatibility) ---
    music_mode: MusicMode = "legacy_crossfade"
    # --- V6 3-Theme Engine addition (defaults to warm_chalkboard when omitted in legacy JSON) ---
    theme_id: ThemeId = DEFAULT_THEME_ID

    @field_validator("theme_id", mode="before")
    @classmethod
    def _validate_theme_id_not_removed(cls, v: Any) -> Any:
        if v is None:
            return DEFAULT_THEME_ID
        ctl_tokens.check_not_removed_obsidian_theme(v, source="ProjectConfig.theme_id")
        return v


class CheckpointState(StrictModel):
    cp0_capture_approved: bool = False
    cp1_outline_approved: bool = False
    cp2_draft_approved: bool = False
    cp3_post_watch_notes: list[str] = Field(default_factory=list)


class StageRecord(StrictModel):
    status: Literal["pending", "stale", "running", "done", "failed"] = "pending"
    input_hash: Sha256Str | None = None
    output_hash: Sha256Str | None = None
    artifact_path: str | None = None
    updated_at: datetime | None = None
    error_message: str | None = None


class StageStates(StrictModel):
    prep: StageRecord = Field(default_factory=StageRecord)
    ingestion: StageRecord = Field(default_factory=StageRecord)
    pedagogy_outline: StageRecord = Field(default_factory=StageRecord)
    experiments: StageRecord = Field(
        default_factory=StageRecord,
        validation_alias=AliasChoices("experiments", "stage_2b_experiments"),
    )
    storyboard: StageRecord = Field(default_factory=StageRecord)
    assembly_draft: StageRecord = Field(default_factory=StageRecord)
    assembly_final: StageRecord = Field(default_factory=StageRecord)

    @property
    def stage_2b_experiments(self) -> StageRecord:
        """Compatibility alias for ``experiments`` (Stage 2b Computed-Truth Lab)."""
        return self.experiments

    @stage_2b_experiments.setter
    def stage_2b_experiments(self, value: StageRecord) -> None:
        self.experiments = value


class TtsChunkRecord(StrictModel):
    tts_chunk_id: str  # e.g., "s01_chunk_01"
    chunk_hash: Sha256Str  # full sha256:<64hex> over tts_chunk_v1 payload
    wav_path: str  # "03_audio/<scene_id>/<short_hash>.wav"
    qa_json_path: str  # "03_audio/<scene_id>/<short_hash>.qa.json"
    qa_passed: bool = False
    duration_s: float | None = None
    active_wpm: float | None = None
    wer: float | None = None
    attempts: int = 0


class AssetCacheRecord(StrictModel):
    asset_id: str
    producer: AssetProducer
    spec_hash: Sha256Str
    png_path: str  # "04_scenes/<scene_id>/assets/<asset_id>.png"
    anchors_path: str  # "04_scenes/<scene_id>/assets/<asset_id>.anchors.json"
    png_sha256: Sha256Str | None = None
    anchors_sha256: Sha256Str | None = None
    status: Literal["pending", "stale", "done", "failed"] = "pending"
    # --- V4 optional fields (all defaulted for 100% v1.0 compatibility) ---
    visual_bible_sha256: Sha256Str | None = None
    mp4_path: str | None = None
    mp4_sha256: Sha256Str | None = None
    layers: dict[str, str] = Field(default_factory=dict)
    layer_paths: list[str] = Field(default_factory=list)
    qa_json_path: str | None = None
    fallback_used: bool = False


class SceneManifestEntry(StrictModel):
    scene_id: SceneIdStr
    scene_index: int = Field(..., ge=1)
    status: Literal[
        "pending",
        "stale",
        "audio_ready",
        "assets_ready",
        "draft_rendered",
        "qa_failed",
        "qa_passed",
        "final_rendered",
    ] = "pending"
    storyboard_scene_hash: Sha256Str | None = None
    audio_input_hash: Sha256Str | None = None
    tts_chunks: dict[str, TtsChunkRecord] = Field(default_factory=dict)
    audio_manifest_path: str  # "03_audio/<scene_id>_audio_manifest.json"
    audio_manifest_hash: Sha256Str | None = None
    assets: dict[str, AssetCacheRecord] = Field(default_factory=dict)
    assets_bundle_hash: Sha256Str | None = None
    code_path: str  # "04_scenes/<scene_id>/scene.py" or "04_scenes/<scene_id>/scene.html"
    code_hash: Sha256Str | None = None
    render_input_hash: Sha256Str | None = None
    draft_mp4_path: str | None = None
    draft_render_hash: Sha256Str | None = None
    final_mp4_path: str | None = None
    final_render_hash: Sha256Str | None = None
    final_mp4_sha256: Sha256Str | None = None
    duration_s: float | None = None
    geometry_passed: bool = False
    vlm_qa_passed: bool = False
    qa_attempts: int = 0
    # --- V5 additions (Seam A — defaulted for 100% v1.0-v4 compatibility) ---
    scene_engine: SceneEngine = "manim"


class TelemetrySummary(StrictModel):
    tts_requests_sent: int = 0
    tts_audio_seconds_billed: float = 0.0
    transcribe_audio_seconds_billed: float = 0.0
    music_tracks_generated: int = 0
    genmedia_images_generated: int = 0
    genmedia_layers_billed: int = 0
    genmedia_vlm_qa_calls: int = 0
    genmedia_estimated_usd: float = 0.0
    estimated_api_cost_usd: float = 0.0
    # --- V5 additions (2027 NB3 & Seam C QA telemetry — all defaulted) ---
    nb3_thought_tokens: int = 0
    decision_qa_calls: int = 0
    helium_qa_calls: int = 0
    genmedia_actual_usd: float | None = None
    # --- V5 Phase 2 additions (Stage 2b experiments — all defaulted) ---
    experiments_api_calls: int = Field(0, ge=0)
    experiments_estimated_usd: float = Field(
        0.0,
        ge=0.0,
        validation_alias=AliasChoices("experiments_estimated_usd", "experiments_usd"),
    )

    @property
    def experiments_usd(self) -> float:
        """Compatibility alias for ``experiments_estimated_usd``."""
        return self.experiments_estimated_usd

    @experiments_usd.setter
    def experiments_usd(self, value: float) -> None:
        self.experiments_estimated_usd = value


class ProjectManifest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    book_id: SlugStr
    chapter_id: SlugStr
    chapter_title: str
    created_at: datetime
    updated_at: datetime
    book_memory_path: str = "../book_memory.json"
    config: ProjectConfig = Field(default_factory=ProjectConfig)
    checkpoints: CheckpointState = Field(default_factory=CheckpointState)
    stages: StageStates = Field(default_factory=StageStates)
    scenes: dict[SceneIdStr, SceneManifestEntry] = Field(default_factory=dict)
    telemetry: TelemetrySummary = Field(default_factory=TelemetrySummary)


# ---------------------------------------------------------------------------
# 2. Stage 0 Prep Report Schema (`inputs/normalized/prep_report.json`)
# ---------------------------------------------------------------------------


class QualityWarning(StrictModel):
    page_file: str
    severity: Literal["info", "warning", "critical"]
    code: Literal[
        "blur_critical",
        "blur_soft",
        "specular_glare",
        "low_resolution",
        "margin_obstruction",
        "missing_printed_page",
    ]
    metric_value: float | None = None
    message: str
    retake_recommended: bool = False


class PrepPageEntry(StrictModel):
    page_index: int = Field(..., ge=1)
    normalized_path: str  # "inputs/normalized/p002_left.png"
    source_raw_file: str  # "inputs/raw/photo-2.jpg"
    spread_side: Literal["single", "left", "right"]
    width_px: int
    height_px: int
    original_aspect_ratio: float
    blur_score: float
    glare_fraction: float
    warnings: list[QualityWarning] = Field(default_factory=list)


class PrepReport(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    input_hash: Sha256Str
    raw_file_count: int
    normalized_page_count: int
    spreads_split_count: int
    has_critical_warnings: bool
    pages: list[PrepPageEntry]
    warnings: list[QualityWarning] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 3. Stage 1 Chapter Knowledge Schema (`01_ingested/chapter_knowledge.json`)
# ---------------------------------------------------------------------------


def _validate_bbox_norm_tuple(
    v: tuple[float, float, float, float] | None,
) -> tuple[float, float, float, float] | None:
    if v is None:
        return None
    x0, y0, x1, y1 = v
    for coord in (x0, y0, x1, y1):
        if not (0.0 <= coord <= 1.0):
            raise ValueError(f"bbox_norm coordinates must lie in [0.0, 1.0], got {v}")
    if x0 > x1 or y0 > y1:
        raise ValueError(f"bbox_norm must satisfy x0 <= x1 and y0 <= y1, got {v}")
    return v


class SourcePageRecord(StrictModel):
    page_index: int = Field(..., ge=1)
    printed_page: int | None = None
    normalized_image_path: str
    source_raw_file: str
    spread_side: Literal["single", "left", "right"]
    blur_score: float
    warnings: list[str] = Field(default_factory=list)


class SourceProvenance(StrictModel):
    input_type: Literal["phone_photos", "pdf", "mixed"]
    raw_file_count: int
    normalized_page_count: int
    printed_page_range: tuple[int, int] | None = None
    missing_printed_pages: list[int] = Field(default_factory=list)
    extraction_method: Literal["host_agent_vision", "gemini_multimodal"] = "host_agent_vision"
    quality_warnings: list[QualityWarning] = Field(default_factory=list)


class BlockProvenance(StrictModel):
    printed_pages: list[int] = Field(default_factory=list)
    normalized_pages: list[str] = Field(default_factory=list)
    bbox_norm: tuple[float, float, float, float] | None = None

    @field_validator("bbox_norm")
    @classmethod
    def _check_bbox_norm(
        cls, v: tuple[float, float, float, float] | None
    ) -> tuple[float, float, float, float] | None:
        return _validate_bbox_norm_tuple(v)


class ExtractedEquation(StrictModel):
    eq_id: str = Field(..., pattern=r"^eq_[a-z0-9_]+$")
    label: str | None = None
    latex: str
    typst_preview: str | None = None
    latex_verified: bool = False
    typst_verified: bool = False
    symbols_used: list[str] = Field(default_factory=list)


class KnowledgeBlock(StrictModel):
    block_id: str = Field(..., pattern=r"^blk_[0-9]{3,}$")
    type: Literal[
        "body",
        "definition",
        "theorem",
        "lemma",
        "proof",
        "example",
        "intuition_box",
        "callout_box",
        "table",
        "code",
        "trace_example",
        "rubric_spec",
        "footnote",
        "exercise",
        "summary",
    ]
    title: str | None = None
    markdown: str
    equations: list[ExtractedEquation] = Field(default_factory=list)
    figure_refs: list[str] = Field(default_factory=list)
    cross_refs: list[str] = Field(default_factory=list)
    user_highlighted: bool = False
    provenance: BlockProvenance


class ChapterSection(StrictModel):
    section_id: str = Field(..., pattern=r"^sec_[a-z0-9_]+$")
    title: str
    printed_page_span: tuple[int, int]
    blocks: list[KnowledgeBlock] = Field(..., min_length=1)


class FigureRegion(StrictModel):
    region_id: str
    label: str
    bbox_norm: tuple[float, float, float, float]

    @field_validator("bbox_norm")
    @classmethod
    def _check_bbox_norm(
        cls, v: tuple[float, float, float, float]
    ) -> tuple[float, float, float, float]:
        res = _validate_bbox_norm_tuple(v)
        assert res is not None
        return res


class SemanticFigure(StrictModel):
    fig_id: str = Field(..., pattern=r"^fig_[a-z0-9_]+$")
    label: str
    caption: str
    figure_type: Literal[
        "geometric_diagram",
        "function_plot",
        "architecture_flowchart",
        "swimlane_workflow",
        "data_chart",
        "heatmap",
        "ui_mockup",
        "table_visual",
        "photographic_or_anatomical",
    ]
    figure_policy: Literal["redraw_first", "embed_personal_only"] = "redraw_first"
    visual_strategy: Literal[
        "RECONSTRUCT_IN_MANIM",
        "RECONSTRUCT_IN_D2",
        "RECONSTRUCT_IN_HTML",
        "RECONSTRUCT_IN_MATPLOTLIB",
        "ACTIVE_CANVAS_OVERLAY",
        "HYBRID_ANNOTATED_CROP",
    ] = "RECONSTRUCT_IN_MANIM"
    redrawable: bool = True
    copyright_source_asset: bool = True
    reference_crop_path: str | None = None
    semantic_summary: str
    regions: list[FigureRegion] = Field(default_factory=list)
    extracted_data_or_spec: dict[str, Any] = Field(default_factory=dict)
    provenance: BlockProvenance


class ConceptNode(StrictModel):
    id: str = Field(..., pattern=r"^c_[a-z0-9_]+$")
    label: str
    node_type: Literal[
        "concept",
        "definition",
        "theorem",
        "mechanism",
        "worked_example",
        "figure_insight",
        "pitfall",
    ]
    source_blocks: list[str] = Field(default_factory=list)
    is_implicit_prereq: bool = False
    is_core_pillar: bool = False
    complexity: int = Field(..., ge=1, le=5)
    visualizability: int = Field(..., ge=1, le=5)


class ConceptEdge(StrictModel):
    source: str
    target: str
    relation: Literal[
        "depends_on",
        "motivates",
        "proves",
        "illustrates",
        "contrasts_with",
        "fixes_failure_of",
    ]


class ConceptDAG(StrictModel):
    nodes: list[ConceptNode] = Field(..., min_length=1)
    edges: list[ConceptEdge] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_acyclic_dag(self) -> ConceptDAG:
        node_ids: set[str] = set()
        for node in self.nodes:
            if node.id in node_ids:
                raise ValueError(f"Duplicate concept node id: {node.id!r}")
            node_ids.add(node.id)

        adj: dict[str, list[str]] = {nid: [] for nid in node_ids}
        in_degree: dict[str, int] = {nid: 0 for nid in node_ids}

        for edge in self.edges:
            if edge.source not in node_ids:
                raise ValueError(f"ConceptEdge references unknown source node: {edge.source!r}")
            if edge.target not in node_ids:
                raise ValueError(f"ConceptEdge references unknown target node: {edge.target!r}")
            if edge.source == edge.target:
                raise ValueError(f"ConceptDAG self-loop detected on node: {edge.source!r}")
            adj[edge.source].append(edge.target)
            in_degree[edge.target] += 1

        # Kahn's algorithm topological sort for exact cycle detection
        queue: deque[str] = deque(sorted(nid for nid, deg in in_degree.items() if deg == 0))
        visited = 0
        while queue:
            curr = queue.popleft()
            visited += 1
            for nxt in adj[curr]:
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    queue.append(nxt)

        if visited != len(node_ids):
            cycle_nodes = sorted(nid for nid, deg in in_degree.items() if deg > 0)
            raise ValueError(
                f"ConceptDAG contains a cycle involving nodes: {', '.join(cycle_nodes)}"
            )
        return self

    def topological_order(self) -> list[str]:
        """Return a deterministic lexicographic topological ordering of node IDs."""
        node_ids = [node.id for node in self.nodes]
        adj: dict[str, list[str]] = {nid: [] for nid in node_ids}
        in_degree: dict[str, int] = {nid: 0 for nid in node_ids}
        for edge in self.edges:
            adj[edge.source].append(edge.target)
            in_degree[edge.target] += 1

        heap: list[str] = [nid for nid, deg in in_degree.items() if deg == 0]
        heapq.heapify(heap)
        order: list[str] = []
        while heap:
            curr = heapq.heappop(heap)
            order.append(curr)
            for nxt in adj[curr]:
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    heapq.heappush(heap, nxt)
        return order


class ImplicitPrerequisite(StrictModel):
    concept_id: str
    name: str
    reason_needed: str
    source_chapter_hint: str | None = None
    recommended_treatment: Literal["KNOWN", "RECAP_INLINE", "PRE_TRAINING_PRIMER"]
    est_recap_sec: int = Field(0, ge=0, le=240)


class ChapterKnowledge(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    book_id: SlugStr
    book_title: str
    chapter_id: SlugStr
    chapter_number: int | str
    chapter_title: str
    domain: Literal[
        "pure_math",
        "cs_ml_engineering",
        "physics_ee",
        "economics_finance",
        "biology_chem",
        "history_law_humanities",
        "mixed",
    ]
    source_provenance: SourceProvenance
    source_pages: list[SourcePageRecord] = Field(..., min_length=1)
    sections: list[ChapterSection] = Field(..., min_length=1)
    figures: list[SemanticFigure] = Field(default_factory=list)
    concept_dag: ConceptDAG
    implicit_prerequisites: list[ImplicitPrerequisite] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 4. Book Memory Schema (`../book_memory.json`)
# ---------------------------------------------------------------------------


class LearnerProfile(StrictModel):
    background_level: Literal[
        "beginner",
        "undergrad_stem",
        "practitioner_engineer",
        "grad_research",
    ] = "practitioner_engineer"
    goal: Literal[
        "deep_intuition",
        "exam_prep",
        "engineering_application",
        "full_rigor",
    ] = "deep_intuition"
    preferred_runtime_band_min: tuple[int, int] = (18, 26)
    figure_policy: Literal["redraw_first", "embed_personal_only"] = "redraw_first"
    known_concepts: list[str] = Field(default_factory=list)
    focus_requests: list[str] = Field(default_factory=list)


class SymbolLedgerEntry(StrictModel):
    hex: HexColorStr
    color_name: PaletteColorName
    meaning: str
    spoken_as: str
    first_chapter: str


class NotationCollision(StrictModel):
    symbol: str
    prior_chapter: str
    prior_meaning: str
    new_chapter: str
    new_meaning: str
    assigned_hex: HexColorStr
    disambiguation_note: str


class CompletedChapterRecord(StrictModel):
    chapter_id: SlugStr
    chapter_title: str
    completed_at: datetime
    mastered_concepts: list[str] = Field(default_factory=list)
    established_visual_metaphors: dict[str, str] = Field(default_factory=dict)
    reusable_scene_refs: list[str] = Field(default_factory=list)
    exported_mp4_path: str | None = None


def _validate_norm_point(point: tuple[float, float], *, field_name: str) -> tuple[float, float]:
    cx, cy = point
    if not (0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0):
        raise ValueError(f"{field_name} coordinates must lie in [0.0, 1.0], got {point!r}")
    return point


def _validate_domain_district_text(value: str, *, field_name: str) -> str:
    if FORBIDDEN_CHAPTER_LABEL_RE.search(value):
        raise ValueError(
            f"{field_name} must use domain-level naming without chapter numbers "
            f"(no 'Chapter N' / 'Ch. N' leaks): got {value!r}"
        )
    return value


class WorldDistrictRecord(StrictModel):
    """Domain-named Story World district coordinate & framing record (zero chapter leaks)."""

    district_id: SlugStr
    label: str = Field(..., min_length=1)
    stage_tag: str = Field(..., min_length=1)
    center_norm: tuple[float, float]
    zoom_scale: float = Field(2.42, ge=1.0, le=2.75)
    accent_hex: HexColorStr = "#93D2EC"
    status: WorldDistrictStatus = "upcoming"
    skyway_waypoints: list[tuple[float, float]] = Field(default_factory=list)
    chapter_id: SlugStr | None = None  # Internal linkage ONLY (never rendered on screen!)

    @field_validator("label")
    @classmethod
    def _check_label_no_chapter_leak(cls, v: str) -> str:
        return _validate_domain_district_text(v, field_name="label")

    @field_validator("stage_tag")
    @classmethod
    def _check_stage_tag_no_chapter_leak(cls, v: str) -> str:
        return _validate_domain_district_text(v, field_name="stage_tag")

    @field_validator("center_norm")
    @classmethod
    def _check_center_norm(cls, v: tuple[float, float]) -> tuple[float, float]:
        return _validate_norm_point(v, field_name="center_norm")

    @field_validator("skyway_waypoints")
    @classmethod
    def _check_skyway_waypoints(cls, v: list[tuple[float, float]]) -> list[tuple[float, float]]:
        for idx, pt in enumerate(v):
            _validate_norm_point(pt, field_name=f"skyway_waypoints[{idx}]")
        return v


WorldDistrictSpec = WorldDistrictRecord


class RecurringPropRecord(StrictModel):
    """Stateful diegetic running-case prop persisted across book chapters."""

    prop_id: SlugStr
    domain_role: str
    canonical_plate: str  # Relative to book_dir
    canonical_sha256: Sha256Str | None = None
    state_plates: dict[str, str] = Field(default_factory=dict)
    last_interaction_id: str | None = None
    last_interaction_at: datetime | None = None


WorldPropRecord = RecurringPropRecord


class DiegeticMotifEntry(StrictModel):
    color_name: str  # primary | positive | warning | negative | secondary | tertiary
    hex: HexColorStr
    conceptual_meaning: str
    diegetic_material: str


class WorldBibleRegistry(StrictModel):
    """Persistent book-wide Story World registry embedded in ``BookMemory``."""

    world_map_4k_path: str | None = None
    world_archetype: WorldArchetype = "cyclic_lifecycle_campus"
    scope_mode: WorldScopeMode = "full_book"
    districts: dict[str, WorldDistrictRecord] = Field(default_factory=dict)
    silhouette_pose_dir: str | None = None  # "visual_bible/poses"
    recurring_case_props: dict[str, RecurringPropRecord] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("recurring_case_props", "props"),
    )
    diegetic_motif_grammar: dict[str, DiegeticMotifEntry] = Field(default_factory=dict)
    motif_colors: dict[str, HexColorStr] = Field(default_factory=dict)

    @property
    def props(self) -> dict[str, RecurringPropRecord]:
        """Compatibility alias for ``recurring_case_props``."""
        return self.recurring_case_props

    @model_validator(mode="after")
    def _validate_registry_keys(self) -> WorldBibleRegistry:
        for key, dist in self.districts.items():
            if dist.district_id != key:
                raise ValueError(
                    f"districts[{key!r}].district_id mismatch: got {dist.district_id!r}"
                )
        for key, prop in self.recurring_case_props.items():
            if prop.prop_id != key:
                raise ValueError(
                    f"recurring_case_props[{key!r}].prop_id mismatch: got {prop.prop_id!r}"
                )
        return self


class BookMemory(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    book_id: SlugStr
    book_title: str
    authors: list[str] = Field(default_factory=list)
    voice_config_ref: str | None = None
    visual_bible_ref: str | None = None
    learner_profile: LearnerProfile = Field(default_factory=LearnerProfile)
    global_symbol_color_ledger: dict[str, SymbolLedgerEntry] = Field(default_factory=dict)
    notation_collisions: list[NotationCollision] = Field(default_factory=list)
    completed_chapters: list[CompletedChapterRecord] = Field(default_factory=list)
    # --- V5 Phase 2 Story World registry (optional, defaulted for backward compat) ---
    world_bible: WorldBibleRegistry | None = None
    # --- V6 3-Theme Engine addition (defaults to warm_chalkboard when omitted in legacy JSON) ---
    theme_id: ThemeId = DEFAULT_THEME_ID

    @field_validator("theme_id", mode="before")
    @classmethod
    def _validate_theme_id_not_removed(cls, v: Any) -> Any:
        if v is None:
            return DEFAULT_THEME_ID
        ctl_tokens.check_not_removed_obsidian_theme(v, source="BookMemory.theme_id")
        return v


# ---------------------------------------------------------------------------
# 5. Stage 2 Director Storyboard Schema (`02_pedagogy/director_storyboard.json`)
# ---------------------------------------------------------------------------


class PacingProfile(StrictModel):
    target_overall_wpm_range: tuple[int, int] = (165, 185)
    target_active_wpm_range: tuple[int, int] = (175, 205)
    target_silence_ratio_range: tuple[float, float] = (0.08, 0.14)
    dense_math_mode: bool = False
    tts_chunk_word_range: tuple[int, int] = (75, 150)
    min_words_per_new_term: int = 150
    fps: Literal[30] = 30


class SymbolPaletteEntry(StrictModel):
    hex: HexColorStr
    color_name: PaletteColorName
    meaning: str
    spoken_as: str


class AssetSpec(StrictModel):
    asset_id: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]{1,48}$")
    producer: AssetProducer
    template: HtmlCardTemplate | HtmlMotionTemplate | str | None = None
    spec: dict[str, Any]
    expected_anchors: list[str] = Field(default_factory=list)
    expected_routes: list[str] = Field(default_factory=list)
    width_px: int = Field(1200, ge=400, le=1920)
    dpr: int = Field(3, ge=2, le=4)
    # --- V5 Phase 2 optional data_ref (defaulted for 100% v1.0-v5.1 compat) ---
    data_ref: str | None = None


class SourceGrounding(StrictModel):
    blocks: list[str] = Field(default_factory=list)
    figures: list[str] = Field(default_factory=list)
    equations: list[str] = Field(default_factory=list)
    source_pages: list[int] = Field(..., min_length=1)


class BeatAudioTrack(StrictModel):
    spoken_text: str
    caption_text: str
    style_cue: StyleCue = "exposition"
    visual_hold_s: float = Field(0.0, ge=0.0, le=12.5)
    pause_and_ponder: bool = False
    estimated_speech_sec: float = Field(..., gt=0.0)


class LayoutZones(StrictModel):
    top_header: str | None = None
    main_stage: str | None = None
    left_zone: str | None = None
    right_zone: str | None = None
    bottom_caption_safe_zone: Literal["RESERVED_EMPTY"] = "RESERVED_EMPTY"


class DisplayEquationRef(StrictModel):
    eq_id: str | None = None
    latex: str
    color_map: dict[str, str] = Field(default_factory=dict)


class VisualEvent(StrictModel):
    trigger: str = Field(..., pattern=r"^(beat_start|speech_end|anchor:[a-z0-9_]+)$")
    action: str
    target_asset: str | None = None
    target_anchor: str | None = None
    duration_hint_sec: float | None = Field(None, ge=0.0, le=15.0)


class WordCueSpec(StrictModel):
    word: str = Field(..., min_length=1)
    occurrence: int = Field(1, ge=1)
    action: str = Field(..., min_length=1)
    offset_s: float = Field(0.0, ge=-1.0, le=2.0)


class BeatVisualTrack(StrictModel):
    layout_zones: LayoutZones = Field(default_factory=LayoutZones)
    on_screen_text_max_words: int = Field(..., ge=0, le=25)
    active_equation_lines: int = Field(0, ge=0, le=3)
    display_latex: list[DisplayEquationRef] = Field(default_factory=list)
    asset_refs: list[str] = Field(default_factory=list)
    visual_events: list[VisualEvent] = Field(..., min_length=1)
    # --- V5 Motion Grammar (Seam A — all defaulted for v1.0-v4 compatibility) ---
    shot_type: ShotType | None = None
    transition_in: TransitionIn | None = None
    camera_move: CameraMove | None = None
    carry_objects: list[str] = Field(default_factory=list)
    hud_header_mode: HudHeaderMode | None = None
    word_cues: list[WordCueSpec] = Field(default_factory=list)
    # --- Seam A Forward Slots (Spec 2 & Spec 3) ---
    experiment_ref: str | None = None
    world_state_ref: str | None = None
    short_clip_eligible: bool = False
    explorable_widget: str | None = None


class StoryboardBeat(StrictModel):
    beat_id: str = Field(..., pattern=r"^s[0-9]{2}_b[0-9]{2}$")
    tts_chunk_id: str = Field(..., pattern=r"^s[0-9]{2}_chunk_[0-9]{2}$")
    pedagogical_intent: str
    audio_track: BeatAudioTrack
    visual_track: BeatVisualTrack


class StoryboardScene(StrictModel):
    scene_id: SceneIdStr
    scene_index: int = Field(..., ge=1)
    act: ActName
    title: str
    chapter_marker_label: str
    music_mood: MusicMood = "curiosity"
    visual_modality: VisualModality
    estimated_duration_sec: float = Field(..., gt=0.0)
    introduces_formalism: bool = False
    new_technical_terms: list[str] = Field(default_factory=list)
    active_palette_keys: list[str] = Field(..., max_length=4)
    source_grounding: SourceGrounding
    canvas_entry_state: str
    canvas_exit_state: str
    assets: list[AssetSpec] = Field(default_factory=list)
    audio_manifest_ref: str
    beats: list[StoryboardBeat] = Field(..., min_length=1)
    # --- V5 Engine & Seam A Forward Slots (all defaulted for v1.0-v4 compatibility) ---
    scene_engine: SceneEngine = "manim"
    web_scene_template: WebSceneArchetype | str | None = None
    web_scene_spec: dict[str, Any] | None = None
    experiment_ref: str | None = None
    world_state_ref: str | None = None
    short_clip_eligible: bool = False
    explorable_widget: str | None = None


OmittedReason = Literal[
    "routine_code_or_drill",
    "sop_or_checklist",
    "algebraic_proof_plumbing",
    "secondary_sidebar_or_caveat",
    "redundant_example_or_table",
    "out_of_scope_tangent",
]


class OmittedTopic(StrictModel):
    """Internal audit record of source material omitted silently from the lecture.

    Strictly internal planning metadata (CP-1 / provenance); items recorded here
    must NEVER be mentioned, teased, or signposted in narration or visuals.
    """

    topic: str = Field(..., min_length=3)
    source_blocks: list[str] = Field(default_factory=list)
    source_pages: list[int] = Field(..., min_length=1)
    reason: OmittedReason

    @field_validator("source_pages")
    @classmethod
    def _check_positive_pages(cls, v: list[int]) -> list[int]:
        if any(pg < 1 for pg in v):
            raise ValueError(f"source_pages must all be >= 1, got {v}")
        return v


class DirectorStoryboard(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    book_id: SlugStr
    chapter_id: SlugStr
    lesson_id: SlugStr
    title: str
    running_example: str
    target_duration_sec: int = Field(..., ge=60, le=3600)
    is_vertical_slice: bool = False
    pacing_profile: PacingProfile = Field(default_factory=PacingProfile)
    symbol_palette: dict[str, SymbolPaletteEntry] = Field(default_factory=dict)
    pronunciation_glossary: dict[str, str] = Field(default_factory=dict)
    custom_vocabulary: list[str] = Field(default_factory=list)
    scenes: list[StoryboardScene] = Field(..., min_length=1)
    omitted_topics: list[OmittedTopic] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 6. Stage 3 Scene Audio Manifest (`03_audio/<scene_id>_audio_manifest.json`)
# ---------------------------------------------------------------------------


class WordTiming(StrictModel):
    word: str
    start_s: float
    end_s: float


class CaptionWordTiming(StrictModel):
    text: str
    start_s: float
    end_s: float


class PacingSummary(StrictModel):
    spoken_words: int
    active_speech_s: float
    silence_s: float
    silence_ratio: float
    overall_wpm: float
    active_wpm: float


class BeatAudioTiming(StrictModel):
    beat_id: str
    tts_chunk_id: str
    audio_file: str  # "03_audio/<scene_id>/<short_hash>.wav"
    style_cue: StyleCue = "exposition"
    chunk_audio_start_s: float | None = None
    chunk_audio_end_s: float | None = None
    chunk_rms_dbfs: float | None = None
    timeline_start_s: float
    speech_start_s: float
    speech_end_s: float
    visual_hold_s: float
    pause_and_ponder: bool = False
    timeline_end_s: float
    spoken_text: str
    caption_text: str
    cues: dict[str, float] = Field(default_factory=dict)
    words: list[WordTiming] = Field(default_factory=list)
    caption_words: list[CaptionWordTiming] = Field(default_factory=list)


class SceneAudioManifest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    scene_id: SceneIdStr
    fps: Literal[30] = 30
    sample_rate: Literal[24000] = 24000
    total_frames: int
    total_scene_duration_s: float
    pacing_summary: PacingSummary | None = None
    beats: list[BeatAudioTiming] = Field(..., min_length=1)


# ---------------------------------------------------------------------------
# 7. Stage 4 Asset Anchors Manifest (`04_scenes/<scene_id>/assets/<id>.anchors.json`)
# ---------------------------------------------------------------------------


class CanvasPx(StrictModel):
    width: int
    height: int
    dpr: int
    physical_width: int
    physical_height: int


class NormalizedBox(StrictModel):
    x: float = Field(..., ge=0.0, le=1.0)
    y: float = Field(..., ge=0.0, le=1.0)
    w: float = Field(..., ge=0.0, le=1.0)
    h: float = Field(..., ge=0.0, le=1.0)


class AssetQaChecks(StrictModel):
    overflow_x_px: int = 0
    overflow_y_px: int = 0
    missing_expected_anchors: list[str] = Field(default_factory=list)
    missing_expected_routes: list[str] = Field(default_factory=list)


class AssetAnchorsManifest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    asset_id: str
    producer: AssetProducer
    spec_hash: Sha256Str
    canvas_px: CanvasPx
    anchors: dict[str, NormalizedBox] = Field(default_factory=dict)
    routes: dict[str, list[tuple[float, float]]] = Field(default_factory=dict)
    qa_checks: AssetQaChecks = Field(default_factory=AssetQaChecks)
    # --- V4 optional fields (all defaulted for 100% v1.0 compatibility) ---
    layers: dict[str, str] = Field(default_factory=dict)
    mp4_path: str | None = None
    duration_s: float | None = Field(default=None, ge=0.0)
    frame_count: int | None = Field(default=None, ge=0)
    fallback_used: bool = False
    cohesion_score: float | None = Field(default=None, ge=0.0, le=5.0)
    gate_b5_metrics: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# 8. Stage 5 Actual Beat Offsets (`04_scenes/<scene_id>/actual_beat_offsets.json`)
# ---------------------------------------------------------------------------


class ActualBeatOffsetEntry(StrictModel):
    beat_id: str
    planned_start_s: float
    planned_end_s: float
    actual_start_s: float
    actual_end_s: float
    overrun_s: float
    cue_misses: list[dict[str, Any]] = Field(default_factory=list)


class ActualBeatOffsets(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    scene_id: SceneIdStr
    fps: int  # 15 in draft_480p15, 30 in final_1080p30
    planned_total_s: float
    actual_total_s: float
    has_overrun: bool
    total_overrun_s: float
    max_overrun_s: float
    beats: list[ActualBeatOffsetEntry] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 9. Stage 5 Render Meta (`04_scenes/<scene_id>/render_meta.json`)
# ---------------------------------------------------------------------------


class StreamSpec(StrictModel):
    codec: str
    profile: str
    level: int
    width: int
    height: int
    fps: float
    pix_fmt: str
    video_track_timescale: int
    color_space: str
    has_audio: bool
    duration_s: float
    frame_count: int


class RenderMeta(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    scene_id: SceneIdStr
    quality: Literal["draft_480p15", "final_1080p30"]
    artifact_path: str
    code_hash: Sha256Str
    render_input_hash: Sha256Str
    mp4_sha256: Sha256Str
    color_graded: bool
    saturation: float
    stream_spec: StreamSpec
    geometry_passed: bool
    geometry_error_count: int
    has_timing_overrun: bool
    max_overrun_s: float
    contact_sheet_paths: list[str] = Field(default_factory=list)
    render_wall_s: float


# ---------------------------------------------------------------------------
# 9b. V6 3-Theme Manifest Schema (`skills/chapter-to-lecture/assets/themes/*.json`)
# ---------------------------------------------------------------------------


class ThemeSurfaceTokens(StrictModel):
    """Surface, ink, border, and thumbnail lighting tokens for a V6 theme."""

    canvas_bg: HexColorStr
    canvas_center: HexColorStr
    canvas_edge: HexColorStr
    surface: HexColorStr
    surface_elevated: HexColorStr
    surface_code: HexColorStr
    surface_code_border: HexColorStr
    border: HexColorStr
    border_soft: HexColorStr
    scrim: HexColorStr
    text_primary: HexColorStr
    code_ink: HexColorStr
    text_muted: HexColorStr
    text_on_accent: HexColorStr
    dark_ink_guard: Literal["#010101"] = "#010101"
    thumb_glow_center: HexColorStr | None = None
    thumb_glow_edge: HexColorStr | None = None


class ThemeAccentTokens(StrictModel):
    """Semantic accent palette with strict separation of ``warning_ink`` vs ``warning_fill``."""

    primary: HexColorStr
    secondary: HexColorStr
    positive: HexColorStr
    warning_ink: HexColorStr
    warning_fill: HexColorStr
    negative: HexColorStr
    tertiary: HexColorStr
    orange: HexColorStr
    pink: HexColorStr


class ThemeSyntaxTokens(StrictModel):
    """Code and diff syntax highlighting tokens calibrated to ``surfaces.surface_code``."""

    keyword: HexColorStr
    function: HexColorStr
    string: HexColorStr
    number: HexColorStr
    comment: HexColorStr
    operator: HexColorStr
    type_name: HexColorStr
    diff_add_bg: HexColorStr
    diff_del_bg: HexColorStr


class ThemePalette(StrictModel):
    """Composite view grouping surface, accent, and syntax token blocks."""

    surfaces: ThemeSurfaceTokens
    accents: ThemeAccentTokens
    syntax: ThemeSyntaxTokens


class ThemeTypography(StrictModel):
    """Static SIL OFL-1.1 typography families and sizing guardrails (zero variable fonts)."""

    display_serif: str
    body_sans: str
    mono: str
    mono_css_family: str
    math_font: Literal["New Computer Modern Math"] = "New Computer Modern Math"
    thumbnail_display_font: str = "Inter"
    use_italic_kickers: Literal[False] = False
    letter_spacing_display_em: float = Field(-0.015, ge=-0.04, le=0.02)
    min_body_px_1080p: int = Field(24, ge=24)
    min_mono_px_1080p: int = Field(17, ge=17)


ThemeTypographySpec = ThemeTypography


class ThemeBakerProfile(StrictModel):
    """Dual-polarity GenMedia baker, Gate B.5 telemetry bounds, and 33^3 .cube LUT profile (F1)."""

    compositing_mode: CompositingMode
    edge_matte_hex: HexColorStr
    white_point_normalize: bool
    paper_shoulder_luma: float = Field(0.92, ge=0.80, le=0.98)
    paper_shoulder_chroma: float = Field(0.08, ge=0.02, le=0.16)
    chalk_key_d_lo: float = Field(10.0, ge=2.0, le=30.0)
    chalk_key_d_hi: float = Field(28.0, ge=10.0, le=60.0)
    preserve_dark_interiors: bool = True
    vignette_feather_px: int = Field(44, ge=0, le=120)
    pre_mean_luma_bounds: tuple[float, float]
    mean_luma_bounds: tuple[float, float] = Field(
        ...,
        validation_alias=AliasChoices("mean_luma_bounds", "post_mean_luma_bounds"),
    )
    post_peak_luma_cap: float = Field(..., ge=0.75, le=1.0)
    black_floor_p05_bounds: tuple[float, float] | None = None
    ink_floor_p05_min: float | None = None
    pre_gamut_min: float = Field(0.65, ge=0.3, le=0.95)
    post_gamut_min: float = Field(0.82, ge=0.5, le=0.98)
    hue_pull_strength: float = Field(0.20, ge=0.0, le=0.4)
    neutral_chroma_max: float = Field(0.16, ge=0.05, le=0.30)
    lut_floor_rgb: tuple[int, int, int]
    lut_ceil_rgb: tuple[int, int, int]
    accent_hues_deg: list[float] = Field(default_factory=list)

    @property
    def post_mean_luma_bounds(self) -> tuple[float, float]:
        """Compatibility alias for ``mean_luma_bounds``."""
        return self.mean_luma_bounds


class ThemePostProdProfile(StrictModel):
    """Step-4 FFmpeg post-production & transition profile with optical bloom hard-disabled (F4)."""

    saturation_boost: float = Field(1.04, ge=1.00, le=1.15)
    enable_bloom: Literal[False] = False
    allow_optical_bloom: Literal[False] = False
    edge_dip_hex: HexColorStr
    scene_edge_fade_s: float = Field(0.25, ge=0.0, le=1.0)
    omni_fallback_transition: OmniFallbackTransition
    stepped_motion_fps: Literal[10, 15, 30] = 30


class ThemeSubEngineProfile(StrictModel):
    """Rendering sub-engine configuration for cards, D2, Matplotlib, Three.js & relighting."""

    card_chrome: CardChromeStyle
    canvas_texture: CanvasTextureStyle
    code_polarity: CodeSurfacePolarity
    card_radius_px: int = Field(
        2,
        ge=0,
        le=6,
        validation_alias=AliasChoices("card_radius_px", "card_radius_max_px"),
    )
    d2_theme_id: int
    d2_sketch: bool
    mpl_colormap_stops: list[HexColorStr] = Field(..., min_length=5, max_length=5)
    threejs_bg_hex: HexColorStr
    threejs_fog_hex: HexColorStr
    threejs_grid_blend: Literal["mix", "add"]
    threejs_ambient_hex: HexColorStr
    threejs_key_light_hex: HexColorStr
    threejs_rim_light_hex: HexColorStr
    relight_ambient_floor: float = Field(..., ge=0.65, le=0.95)
    relight_light_hex: HexColorStr
    relight_specular: float = Field(..., ge=0.0, le=0.15)
    thumbnail_strategy: ThumbnailStrategy

    @property
    def card_radius_max_px(self) -> int:
        """Compatibility alias for ``card_radius_px``."""
        return self.card_radius_px


class ThemeGenMediaProfile(StrictModel):
    """Theme-native NB3 / Omni prompt DNA, master plate prompts & diegetic motif grammar."""

    immutable_prefix: str = Field(..., min_length=40)
    negative_constraints: list[str] = Field(..., min_length=4)
    human_rule: str = Field(..., min_length=30)
    world_map_style_clause: str = Field(..., min_length=30)
    thumb_negative_space_clause: str = Field(..., min_length=30)
    omni_continuity_clause: str = Field(..., min_length=30)
    plate_prompts: dict[VisualBiblePlateId, str]
    cast_sheet_prompt: str = Field(
        ...,
        min_length=30,
        validation_alias=AliasChoices("cast_sheet_prompt", "silhouette_sheet_prompt"),
    )
    diegetic_motif_grammar: dict[str, DiegeticMotifEntry]

    @property
    def silhouette_sheet_prompt(self) -> str:
        """Compatibility alias for ``cast_sheet_prompt``."""
        return self.cast_sheet_prompt


ThemePromptDNA = ThemeGenMediaProfile


class ThemeQARubric(StrictModel):
    """Dynamic VLM Gate B.5 & Omni cohesion rubric strings for a V6 theme."""

    palette_description: str
    palette_true_desc: str
    palette_false_desc: str
    accent_names_desc: str
    human_check_desc: str


class ThemeThumbnailProfile(StrictModel):
    """High-CTR YouTube thumbnail photometry & material contract for a V6 theme."""

    strategy: ThumbnailStrategy
    keyline_px: int = Field(0, ge=0, le=12)
    keyline_hex: HexColorStr | None = None
    glow_center_hex: HexColorStr | None = None
    glow_edge_hex: HexColorStr | None = None
    min_mean_contrast_vs_0f: float = Field(..., ge=1.0)
    min_center_contrast_vs_0f: float | None = None
    min_bright_mass_fraction: float | None = None
    min_edge_contrast_vs_ff: float | None = None
    outline_black_stroke: Literal[False] = False
    material_clause: str = Field(..., min_length=30)


class ThemeManifest(StrictModel):
    """Locked V6 3-Theme Manifest validated against WCAG 2.1, APCA-W3, and CIELAB ΔE76."""

    schema_version: Literal["2.0"] = "2.0"
    theme_id: ThemeId
    display_name: str
    lineage: str
    polarity: ThemePolarity
    compositing_mode: CompositingMode
    surfaces: ThemeSurfaceTokens
    accents: ThemeAccentTokens
    syntax: ThemeSyntaxTokens
    typography: ThemeTypography
    baker: ThemeBakerProfile
    postprod: ThemePostProdProfile
    sub_engines: ThemeSubEngineProfile
    prompt_dna: ThemeGenMediaProfile
    qa_rubric: ThemeQARubric
    thumbnail: ThemeThumbnailProfile
    recommended_music_profile: str = "warm_chamber_atelier"
    theme_sha256: Sha256Str | None = None

    @property
    def palette(self) -> ThemePalette:
        """Composite ``ThemePalette`` view over ``surfaces``, ``accents``, and ``syntax``."""
        return ThemePalette(
            surfaces=self.surfaces,
            accents=self.accents,
            syntax=self.syntax,
        )

    @field_validator("theme_id", mode="before")
    @classmethod
    def _reject_removed_obsidian_theme(cls, v: Any) -> Any:
        ctl_tokens.check_not_removed_obsidian_theme(v, source="ThemeManifest.theme_id")
        return v

    @model_validator(mode="after")
    def _validate_photometry_and_coherence(self) -> ThemeManifest:
        if self.thumbnail.strategy != self.sub_engines.thumbnail_strategy:
            raise ValueError(
                f"thumbnail.strategy ({self.thumbnail.strategy!r}) != "
                f"sub_engines.thumbnail_strategy ({self.sub_engines.thumbnail_strategy!r})"
            )
        missing_plates = sorted(set(PLATE_ORDER) - set(self.prompt_dna.plate_prompts.keys()))
        if missing_plates:
            raise ValueError(f"prompt_dna.plate_prompts missing canonical plates: {missing_plates}")
        photometry_errors = ctl_tokens.validate_theme_photometry(self.model_dump(mode="json"))
        if photometry_errors:
            raise ValueError(
                "ThemeManifest photometry/coherence validation failed: "
                + "; ".join(photometry_errors)
            )
        return self


def canonical_theme_palette(
    theme_id: ThemeId = DEFAULT_THEME_ID,
    *,
    plugin_root: Path | None = None,
) -> dict[str, str]:
    """Return the canonical uppercase slot palette dict for one of the 3 V6 themes."""
    theme = ctl_tokens.load_theme_dict(theme_id, plugin_root=plugin_root)
    compiled = ctl_tokens.compile_tokens_dict(theme)
    surfaces = compiled["surfaces"]
    palette = dict(compiled["palette"])
    palette.update(
        {
            "CANVAS_BG": surfaces["canvas_bg"],
            "DARK_INK": surfaces["dark_ink"],
            "SURFACE": surfaces["surface"],
            "SURFACE_ELEVATED": surfaces["surface_elevated"],
            "SURFACE_CODE": surfaces["surface_code"],
            "BORDER": surfaces["border"],
            "SCRIM": surfaces["scrim"],
            "CARD_BG": surfaces["card_bg"],
            "CARD_BG_ELEVATED": surfaces["card_bg_elevated"],
            "CARD_BORDER": surfaces["card_border"],
        }
    )
    return palette


def default_visual_bible_palette(
    theme_id: ThemeId = DEFAULT_THEME_ID,
    *,
    plugin_root: Path | None = None,
) -> dict[str, str]:
    """Return the semantic ``palette_hex`` dictionary for a ``BookVisualBible``."""
    theme = ctl_tokens.load_theme_dict(theme_id, plugin_root=plugin_root)
    surfaces = theme["surfaces"]
    accents = theme["accents"]
    return {
        "canvas_bg": str(surfaces["canvas_bg"]),
        "surface": str(surfaces["surface"]),
        "surface_elevated": str(surfaces["surface_elevated"]),
        "border": str(surfaces["border"]),
        "text_primary": str(surfaces["text_primary"]),
        "primary": str(accents["primary"]),
        "secondary": str(accents["secondary"]),
        "positive": str(accents["positive"]),
        "warning_ink": str(accents["warning_ink"]),
        "warning_fill": str(accents["warning_fill"]),
        "negative": str(accents["negative"]),
        "tertiary": str(accents["tertiary"]),
    }


def _default_style_lock_data() -> dict[str, Any]:
    theme = ctl_tokens.load_theme_dict(DEFAULT_THEME_ID)
    dna = theme["prompt_dna"]
    return {
        "immutable_prefix": str(dna["immutable_prefix"]),
        "negative_constraints": list(dna["negative_constraints"]),
        "human_rule": str(dna["human_rule"]),
    }


# ---------------------------------------------------------------------------
# 10. Book Visual Bible Schema (`../visual_bible.json`)
# ---------------------------------------------------------------------------


class ReferencePlateRecord(StrictModel):
    plate_id: VisualBiblePlateId
    path: str  # Relative to book_dir, e.g. "visual_bible/ref_world_campus.png"
    sha256: Sha256Str
    role: str
    transparent_rgba: bool = False
    width_px: int = Field(..., ge=64)
    height_px: int = Field(..., ge=64)

    @field_validator("plate_id", mode="before")
    @classmethod
    def _reject_removed_plate_id(cls, v: Any) -> Any:
        ctl_tokens.check_not_removed_plate_id(v)
        return v


ReferencePlateEntry = ReferencePlateRecord


class VisualBibleStyleLock(StrictModel):
    immutable_prefix: str = Field(
        default_factory=lambda: str(_default_style_lock_data()["immutable_prefix"])
    )
    negative_constraints: list[str] = Field(
        default_factory=lambda: list(_default_style_lock_data()["negative_constraints"])
    )
    human_rule: str = Field(default_factory=lambda: str(_default_style_lock_data()["human_rule"]))


class SilhouettePoseRecord(StrictModel):
    """Individual tight-alpha-bbox pose cropped from the 6-pose cast sheet."""

    pose: SilhouettePoseName
    path: str  # "visual_bible/poses/pose_1_curious.png"
    sha256: Sha256Str
    rim_hex: HexColorStr
    width_px: int = Field(..., ge=64)
    height_px: int = Field(..., ge=64)
    opaque_fraction: float = Field(..., ge=0.02, le=0.92)
    tight_bbox: NormalizedBox


class WorldKitRecord(StrictModel):
    """Optional Phase 2 Story World kit attached to ``BookVisualBible``.

    Tracked independently via ``world_kit_sha256`` so initializing the Story World
    never alters ``BookVisualBible.visual_bible_sha256`` or invalidates cached plates.
    """

    world_archetype: WorldArchetype = "cyclic_lifecycle_campus"
    scope_mode: WorldScopeMode = "full_book"
    world_map_4k_path: str | None = None  # "visual_bible/ref_world_map_4k.png"
    world_map_4k_sha256: Sha256Str | None = None
    world_map_preview_path: str | None = None  # "visual_bible/ref_world_map_preview_1080p.png"
    world_map_dimensions: tuple[int, int] | None = None
    silhouette_sheet_path: str | None = None  # "visual_bible/cast_poses_rgba.png"
    silhouette_sheet_sha256: Sha256Str | None = None
    silhouette_poses: dict[SilhouettePoseName, SilhouettePoseRecord] = Field(default_factory=dict)
    districts: list[WorldDistrictRecord] = Field(default_factory=list)
    book_lut_cube_path: str | None = None  # "visual_bible/book_unifier.cube" (Milestone 2C)
    book_lut_cube_sha256: Sha256Str | None = None
    world_kit_sha256: Sha256Str | None = None
    approved: bool = False

    @model_validator(mode="after")
    def _validate_world_kit(self) -> WorldKitRecord:
        for key, pose_rec in self.silhouette_poses.items():
            if pose_rec.pose != key:
                raise ValueError(f"silhouette_poses[{key!r}].pose mismatch: got {pose_rec.pose!r}")
        if self.world_map_dimensions is not None:
            w, h = self.world_map_dimensions
            if w <= 0 or h <= 0:
                raise ValueError(
                    f"world_map_dimensions must be positive (width, height), "
                    f"got {self.world_map_dimensions!r}"
                )
        return self


class BookVisualBible(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    book_id: SlugStr
    aesthetic_preset: AestheticPreset = DEFAULT_THEME_ID
    palette_hex: dict[str, HexColorStr] = Field(default_factory=default_visual_bible_palette)
    style_lock: VisualBibleStyleLock = Field(default_factory=VisualBibleStyleLock)
    reference_plates: dict[VisualBiblePlateId, ReferencePlateRecord]
    style_contact_sheet_path: str = "visual_bible/style_contact_sheet.png"
    approved: bool = False
    model_id: str = "gemini-nano-banana-3"
    created_at: datetime
    updated_at: datetime | None = None
    visual_bible_sha256: Sha256Str
    # --- V5 Phase 2 Story World kit (optional; excluded from visual_bible_sha256) ---
    world_kit: WorldKitRecord | None = None
    # --- V6 3-Theme Engine addition (optional canonical theme hash for surgical invalidation) ---
    theme_sha256: Sha256Str | None = None

    @field_validator("aesthetic_preset", mode="before")
    @classmethod
    def _reject_removed_obsidian_preset(cls, v: Any) -> Any:
        ctl_tokens.check_not_removed_obsidian_theme(v, source="BookVisualBible.aesthetic_preset")
        return v

    @field_validator("reference_plates", mode="before")
    @classmethod
    def _reject_removed_plate_keys(cls, v: Any) -> Any:
        if isinstance(v, Mapping):
            for key in v:
                ctl_tokens.check_not_removed_plate_id(key)
        return v

    @model_validator(mode="after")
    def _validate_four_canonical_plates(self) -> BookVisualBible:
        required = set(PLATE_ORDER)
        missing = sorted(required - set(self.reference_plates.keys()))
        if missing:
            raise ValueError(f"BookVisualBible missing required reference plates: {missing}")
        for key, entry in self.reference_plates.items():
            if entry.plate_id != key:
                raise ValueError(
                    f"reference_plates[{key!r}].plate_id mismatch: got {entry.plate_id!r}"
                )
        return self


# ---------------------------------------------------------------------------
# 11. Video Overlay Sidecar (`04_scenes/<scene_id>/video_overlays.json`)
# ---------------------------------------------------------------------------


class VideoOverlaySpec(StrictModel):
    asset_id: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]{1,48}$")
    mp4_path: str
    start_frame: int = Field(..., ge=0)
    end_frame: int = Field(..., gt=0)
    rect_px: tuple[int, int, int, int]
    corner_radius_px: int = Field(18, ge=0, le=200)
    fade_in_frames: int = Field(8, ge=0, le=90)
    fade_out_frames: int = Field(8, ge=0, le=90)
    apply_saturation_grade: bool = False
    strip_audio: bool = True
    # --- V5 Phase 2 `.cube` 3D LUT unification (default False for backward compat) ---
    apply_book_lut: bool = False

    @model_validator(mode="after")
    def _validate_bounds(self) -> VideoOverlaySpec:
        if self.end_frame <= self.start_frame:
            raise ValueError(
                f"end_frame ({self.end_frame}) must be > start_frame ({self.start_frame})"
            )
        x, y, w, h = self.rect_px
        if x < 0 or y < 0 or w <= 0 or h <= 0:
            raise ValueError(f"rect_px (x, y, w, h) must have x,y>=0 and w,h>0; got {self.rect_px}")
        return self


class VideoOverlayManifest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    scene_id: SceneIdStr
    fps: int = Field(30, ge=1, le=120)
    resolution: tuple[int, int] = (1920, 1080)
    overlays: list[VideoOverlaySpec] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 12. SFX Event Sidecar (`04_scenes/<scene_id>/sfx_events.json`)
# ---------------------------------------------------------------------------


class SfxEvent(StrictModel):
    frame: int = Field(..., ge=0)
    cue_name: SfxCueName
    volume_db: float = Field(0.0, ge=-24.0, le=6.0)
    beat_id: str | None = None


class AmbientAudioClip(StrictModel):
    """Opt-in silent-pocket ambient audio clip (e.g. cold-open Omni native audio sidecar)."""

    asset_id: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]{1,48}$")
    wav_path: str
    start_frame: int = Field(..., ge=0)
    end_frame: int = Field(..., gt=0)
    volume_db: float = Field(0.0, ge=-36.0, le=6.0)
    beat_id: str | None = None

    @model_validator(mode="after")
    def _validate_frame_bounds(self) -> AmbientAudioClip:
        if self.end_frame <= self.start_frame:
            raise ValueError(
                f"end_frame ({self.end_frame}) must be > start_frame ({self.start_frame})"
            )
        return self


class SfxEventManifest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    scene_id: SceneIdStr
    fps: int = Field(30, ge=1, le=120)
    events: list[SfxEvent] = Field(default_factory=list)
    ambient_clips: list[AmbientAudioClip] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 13. Stage 2b Computed-Truth Lab (`02_pedagogy/experiments/<exp_id>.json`)
# ---------------------------------------------------------------------------


class ExperimentAssertion(StrictModel):
    """Single deterministic sanity assertion recorded by a Stage 2b experiment."""

    name: str
    passed: bool
    expected: str
    actual: str


class ExperimentCostLedger(StrictModel):
    """API token & USD accounting for a Stage 2b experiment execution."""

    api_calls: int = Field(0, ge=0)
    models_used: list[str] = Field(default_factory=list)
    input_tokens: int = Field(0, ge=0)
    output_tokens: int = Field(0, ge=0)
    thinking_tokens: int = Field(0, ge=0)
    estimated_usd: float = Field(0.0, ge=0.0)
    wall_time_s: float = Field(0.0, ge=0.0)


class ExperimentArtifact(StrictModel):
    """Immutable SHA-256 computed-truth payload produced by Stage 2b ``run_experiments.py``."""

    schema_version: Literal["1.0"] = "1.0"
    exp_id: SlugStr = Field(
        ...,
        validation_alias=AliasChoices("exp_id", "experiment_id"),
    )
    title: str
    hypothesis: str
    domain: str
    source_type: ExperimentSourceType
    epistemic_disclosure_required: bool = False
    disclosure_note: str | None = None
    script_path: str  # "02_pedagogy/experiments/<exp_id>.py" or ".../scripts/<exp_id>.py"
    script_sha256: Sha256Str
    seed: int | None = None
    prompts_sha256: Sha256Str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    traces: list[dict[str, Any]] = Field(default_factory=list)
    series: dict[str, list[Any]] = Field(default_factory=dict)
    summary_tables: list[dict[str, Any]] = Field(default_factory=list)
    sanity_assertions: list[ExperimentAssertion] = Field(default_factory=list)
    cost_ledger: ExperimentCostLedger = Field(default_factory=ExperimentCostLedger)
    created_at: datetime
    artifact_sha256: Sha256Str  # canonical_sha256 over deterministic content fields

    @property
    def experiment_id(self) -> str:
        """Compatibility alias for ``exp_id``."""
        return self.exp_id


class ExperimentRefEntry(StrictModel):
    """Single frozen experiment dependency recorded by a rendered scene."""

    exp_id: SlugStr
    artifact_path: str
    artifact_sha256: Sha256Str


class ExperimentRefsManifest(StrictModel):
    """Scene sidecar (`04_scenes/<scene_id>/experiment_refs.json`) for N4 invalidation."""

    schema_version: Literal["1.0"] = "1.0"
    scene_id: SceneIdStr
    experiments: list[ExperimentRefEntry] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 14. Multimodal Critic Loop (`ear_check_report.json` & `critic_audit_report.json`)
# ---------------------------------------------------------------------------


class CriticFinding(StrictModel):
    """Single timestamped multimodal critic finding (Stages 3.5, 4.5, 6)."""

    finding_id: str
    stage: CriticStage
    severity: CriticSeverity
    category: CriticCategory
    start_s: float = Field(..., ge=0.0)
    end_s: float = Field(..., ge=0.0)
    scene_id: str | None = None
    beat_id: str | None = None
    summary: str
    evidence: str
    verified: bool = True
    suppressed_reason: str | None = None
    actionability: CriticActionability

    @model_validator(mode="after")
    def _validate_time_span(self) -> CriticFinding:
        if self.end_s < self.start_s:
            raise ValueError(f"end_s ({self.end_s}) must be >= start_s ({self.start_s})")
        return self


class CriticAuditReport(StrictModel):
    """Structured multimodal critic audit report (Stages 3.5, 4.5, 6)."""

    schema_version: Literal["1.0"] = "1.0"
    stage: CriticReportStage
    media_path: str
    media_sha256: Sha256Str
    tier0_decisions: dict[str, float] = Field(default_factory=dict)
    student_quiz_score: float | None = Field(default=None, ge=0.0, le=100.0)
    student_quiz_gaps: list[str] = Field(default_factory=list)
    visual_honesty_decorative_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    ast_zoom_windows: list[dict[str, Any]] = Field(default_factory=list)
    findings: list[CriticFinding] = Field(default_factory=list)
    cost_usd: float = Field(0.0, ge=0.0)
    cached_input_tokens: int = Field(0, ge=0)
    total_input_tokens: int = Field(0, ge=0)
    wall_time_s: float = Field(0.0, ge=0.0)
    cp2_digest_path: str | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Deterministic Hashing & Atomic Persistence Helpers
# ---------------------------------------------------------------------------


def _canonical_json_default(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def canonical_sha256(obj: Any) -> str:
    """Return canonical ``sha256:<64hex>`` over sorted compact UTF-8 JSON."""
    payload = obj.model_dump(mode="json") if isinstance(obj, BaseModel) else obj
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=_canonical_json_default,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def file_sha256(path: str | Path) -> str:
    """Return streaming 64 KiB chunk ``sha256:<64hex>`` over raw file bytes."""
    file_path = Path(path)
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def short_hash(full_sha256: str) -> str:
    """Return canonical 16-hex disk filename prefix ``full_sha256[7:23]``."""
    if not _SHA256_RE.match(full_sha256):
        raise ValueError(f"Expected canonical sha256:<64hex> string, got {full_sha256!r}")
    return full_sha256[7:23]


def compute_tts_chunk_hash(
    model: str,
    voice_id: str,
    language: str,
    style: str,
    tts_text_clean: str,
) -> str:
    """Compute canonical ``sha256:<64hex>`` cache key for a ``tts_chunk_v1`` payload.

    ``tts_text_clean`` must already have ``<anchor id="..."/>`` tags stripped so
    anchor-timing tweaks hit the WAV cache at $0.
    """
    return canonical_sha256(
        {
            "schema": "tts_chunk_v1",
            "model": model,
            "voice_id": voice_id,
            "language": language,
            "style": style,
            "tts_text_clean": tts_text_clean,
        }
    )


def save_json_atomic(
    path: str | Path,
    model_or_dict: BaseModel | Mapping[str, Any] | list[Any],
    *,
    indent: int = 2,
) -> Path:
    """Atomically write UTF-8 JSON to ``path`` via tmp file + ``fsync`` + ``os.replace``."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    payload = (
        model_or_dict.model_dump(mode="json")
        if isinstance(model_or_dict, BaseModel)
        else model_or_dict
    )
    serialized = json.dumps(
        payload,
        indent=indent,
        ensure_ascii=False,
        default=_canonical_json_default,
    )
    if not serialized.endswith("\n"):
        serialized += "\n"

    tmp_path = target.with_name(f"{target.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def _resolve_manifest_path(path: str | Path, default_name: str) -> Path:
    candidate = Path(path)
    if candidate.is_dir():
        return candidate / default_name
    return candidate


def load_project_manifest(path: str | Path) -> ProjectManifest:
    """Load and strictly validate ``project.json`` from a file or chapter directory."""
    target = _resolve_manifest_path(path, "project.json")
    return ProjectManifest.model_validate_json(target.read_text(encoding="utf-8"))


def save_project_manifest(manifest: ProjectManifest, path: str | Path) -> Path:
    """Atomically persist a validated ``ProjectManifest`` to ``project.json``."""
    validated = (
        manifest
        if isinstance(manifest, ProjectManifest)
        else ProjectManifest.model_validate(manifest)
    )
    target = _resolve_manifest_path(path, "project.json")
    return save_json_atomic(target, validated)


def load_book_memory(path: str | Path) -> BookMemory:
    """Load and strictly validate ``book_memory.json`` from a file or book directory."""
    target = _resolve_manifest_path(path, "book_memory.json")
    return BookMemory.model_validate_json(target.read_text(encoding="utf-8"))


def save_book_memory(memory: BookMemory, path: str | Path) -> Path:
    """Atomically persist a validated ``BookMemory`` to ``book_memory.json``."""
    validated = memory if isinstance(memory, BookMemory) else BookMemory.model_validate(memory)
    target = _resolve_manifest_path(path, "book_memory.json")
    return save_json_atomic(target, validated)


def compute_theme_sha256(theme: ThemeManifest | Mapping[str, Any]) -> str:
    """Canonical ``sha256:<64hex>`` content hash over a ``ThemeManifest`` (excluding ``theme_sha256``)."""
    data = theme.model_dump(mode="json") if isinstance(theme, BaseModel) else dict(theme)
    payload = {k: v for k, v in data.items() if k != "theme_sha256"}
    return canonical_sha256(payload)


def load_theme_manifest(
    path_or_theme_id: str | Path,
    *,
    plugin_root: Path | None = None,
) -> ThemeManifest:
    """Load and strictly validate a V6 ``ThemeManifest`` from a theme ID or JSON path."""
    if isinstance(path_or_theme_id, str) and not path_or_theme_id.endswith(".json"):
        raw_path = Path(path_or_theme_id)
        if not raw_path.is_file():
            data = ctl_tokens.load_theme_dict(path_or_theme_id, plugin_root=plugin_root)
            manifest = ThemeManifest.model_validate(data)
            if manifest.theme_sha256 is None:
                manifest = manifest.model_copy(
                    update={"theme_sha256": compute_theme_sha256(manifest)}
                )
            return manifest
    target = Path(path_or_theme_id)
    raw = json.loads(target.read_text(encoding="utf-8"))
    if isinstance(raw, Mapping):
        ctl_tokens.check_not_removed_obsidian_theme(
            raw.get("theme_id"), source=f"{target} theme_id"
        )
    manifest = ThemeManifest.model_validate(raw)
    if manifest.theme_sha256 is None:
        manifest = manifest.model_copy(update={"theme_sha256": compute_theme_sha256(manifest)})
    return manifest


def resolve_theme_manifest(
    workspace_or_book_dir: str | Path | None = None,
    *,
    explicit_theme: str | None = None,
    plugin_root: Path | None = None,
) -> ThemeManifest:
    """Resolve and strictly validate the active V6 ``ThemeManifest`` for a workspace or theme ID.

    Raises ``ObsidianThemeRemovedError`` immediately if any consulted source references
    a permanently removed legacy preset or plate ID.
    """
    data = ctl_tokens.resolve_theme_dict(
        workspace_or_book_dir,
        explicit_theme=explicit_theme,
        plugin_root=plugin_root,
    )
    manifest = ThemeManifest.model_validate(data)
    if manifest.theme_sha256 is None:
        manifest = manifest.model_copy(update={"theme_sha256": compute_theme_sha256(manifest)})
    return manifest


def compute_visual_bible_sha256(
    *,
    aesthetic_preset: str,
    palette_hex: Mapping[str, str],
    style_lock: VisualBibleStyleLock | Mapping[str, Any],
    reference_plates: Mapping[str, ReferencePlateRecord | Mapping[str, Any]],
    model_id: str = "gemini-nano-banana-3",
    theme_sha256: str | None = None,
) -> str:
    """Canonical content hash of ``BookVisualBible`` (excludes timestamps & ``approved``)."""
    ctl_tokens.check_not_removed_obsidian_theme(
        aesthetic_preset, source="compute_visual_bible_sha256.aesthetic_preset"
    )
    for pid in reference_plates:
        ctl_tokens.check_not_removed_plate_id(pid)
    plate_digests = {
        pid: (entry.sha256 if isinstance(entry, ReferencePlateRecord) else str(entry["sha256"]))
        for pid, entry in sorted(reference_plates.items())
    }
    payload: dict[str, Any] = {
        "schema": "visual_bible_v1",
        "aesthetic_preset": aesthetic_preset,
        "model_id": model_id,
        "palette_hex": {k: palette_hex[k] for k in sorted(palette_hex)},
        "style_lock": (
            style_lock.model_dump(mode="json")
            if isinstance(style_lock, BaseModel)
            else dict(style_lock)
        ),
        "plate_sha256s": plate_digests,
    }
    if theme_sha256:
        payload["theme_sha256"] = theme_sha256
    return canonical_sha256(payload)


def compute_world_kit_sha256(
    world_kit: WorldKitRecord | Mapping[str, Any],
) -> str:
    """Canonical content hash of ``WorldKitRecord`` (excludes ``approved`` & ``world_kit_sha256``)."""
    data = (
        world_kit.model_dump(mode="json") if isinstance(world_kit, BaseModel) else dict(world_kit)
    )
    poses_raw = data.get("silhouette_poses") or {}
    pose_digests = {
        str(k): (v.sha256 if isinstance(v, SilhouettePoseRecord) else str(v["sha256"]))
        for k, v in sorted(poses_raw.items())
    }
    return canonical_sha256(
        {
            "schema": "world_kit_v1",
            "world_archetype": data.get("world_archetype", "cyclic_lifecycle_campus"),
            "scope_mode": data.get("scope_mode", "full_book"),
            "world_map_4k_sha256": data.get("world_map_4k_sha256"),
            "world_map_dimensions": data.get("world_map_dimensions"),
            "silhouette_sheet_sha256": data.get("silhouette_sheet_sha256"),
            "silhouette_pose_sha256s": pose_digests,
            "districts": data.get("districts") or [],
            "book_lut_cube_sha256": data.get("book_lut_cube_sha256"),
        }
    )


def compute_experiment_artifact_sha256(
    artifact: ExperimentArtifact | Mapping[str, Any],
) -> str:
    """Canonical SHA-256 over deterministic scientific/provenance fields of ``ExperimentArtifact``.

    Excludes volatile runtime metadata (``created_at``, ``cost_ledger``, and ``artifact_sha256``
    itself) so deterministic re-runs yield identical content hashes while any tampering of
    metrics, traces, series, parameters, assertions, script SHA, or disclosures invalidates it.
    """
    data = artifact.model_dump(mode="json") if isinstance(artifact, BaseModel) else dict(artifact)
    exp_id = data.get("exp_id", data.get("experiment_id"))
    assertions_raw = data.get("sanity_assertions") or []
    assertions_norm = [
        item.model_dump(mode="json") if isinstance(item, BaseModel) else dict(item)
        for item in assertions_raw
    ]
    return canonical_sha256(
        {
            "schema": "experiment_artifact_v1",
            "schema_version": data.get("schema_version", "1.0"),
            "exp_id": exp_id,
            "title": data["title"],
            "hypothesis": data["hypothesis"],
            "domain": data["domain"],
            "source_type": data["source_type"],
            "epistemic_disclosure_required": bool(data.get("epistemic_disclosure_required", False)),
            "disclosure_note": data.get("disclosure_note"),
            "script_path": data["script_path"],
            "script_sha256": data["script_sha256"],
            "seed": data.get("seed"),
            "prompts_sha256": data.get("prompts_sha256"),
            "parameters": data.get("parameters") or {},
            "metrics": data.get("metrics") or {},
            "traces": data.get("traces") or [],
            "series": data.get("series") or {},
            "summary_tables": data.get("summary_tables") or [],
            "sanity_assertions": assertions_norm,
        }
    )


def verify_experiment_artifact_sha256(artifact: ExperimentArtifact) -> bool:
    """Return ``True`` iff ``artifact.artifact_sha256`` matches its canonical content digest."""
    return artifact.artifact_sha256 == compute_experiment_artifact_sha256(artifact)


def load_visual_bible(path: str | Path) -> BookVisualBible:
    """Load and strictly validate ``visual_bible.json`` from a file or book directory."""
    target = _resolve_manifest_path(path, "visual_bible.json")
    return BookVisualBible.model_validate_json(target.read_text(encoding="utf-8"))


def save_visual_bible(bible: BookVisualBible, path: str | Path) -> Path:
    """Atomically persist a validated ``BookVisualBible`` to ``visual_bible.json``."""
    validated = (
        bible if isinstance(bible, BookVisualBible) else BookVisualBible.model_validate(bible)
    )
    target = _resolve_manifest_path(path, "visual_bible.json")
    return save_json_atomic(target, validated)


# ---------------------------------------------------------------------------
# Content-Addressed SHA-256 DAG & Surgical Invalidation Helpers (Nodes N0-N5)
# ---------------------------------------------------------------------------

ANCHOR_TAG_RE = re.compile(r"""<anchor\s+id=["']([a-z0-9_]+)["']\s*/>""")


def file_sha256_or_none(path: str | Path | None) -> str | None:
    """Return ``file_sha256(path)`` if ``path`` exists as a file, else ``None``."""
    if path is None:
        return None
    candidate = Path(path)
    return file_sha256(candidate) if candidate.is_file() else None


def strip_anchor_tags(text: str) -> str:
    """Remove valid ``<anchor id="..."/>`` cues and collapse extra whitespace."""
    cleaned = ANCHOR_TAG_RE.sub(" ", text)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def compute_prep_input_hash(
    raw_files: Sequence[tuple[str, str]],
    *,
    spread_ar: float = 1.20,
    overlap_pct: float = 0.04,
    pdf_dpi: int = 200,
    split_mode: Literal["auto", "no_split", "force_split"] = "auto",
) -> str:
    """Node N0 (`prep`): canonical hash over staged raw inputs and prep arguments."""
    ordered = sorted((str(rel), str(digest)) for rel, digest in raw_files)
    return canonical_sha256(
        {
            "raw_files": ordered,
            "prep_args": {
                "spread_ar": round(float(spread_ar), 6),
                "overlap_pct": round(float(overlap_pct), 6),
                "pdf_dpi": int(pdf_dpi),
                "split_mode": split_mode,
            },
        }
    )


def compute_ingestion_input_hash(prep_report_sha256: str) -> str:
    """Node N1 (`ingestion`): canonical hash over normalized ``prep_report.json``."""
    return canonical_sha256({"prep_report": prep_report_sha256})


def compute_storyboard_input_hash(
    *,
    knowledge_sha256: str,
    outline_sha256: str | None = None,
    book_memory_sha256: str | None = None,
    experiments_bundle_sha256: str | None = None,
) -> str:
    """Node N2 (`storyboard`): canonical hash over knowledge, CP-1 outline, and book memory."""
    payload: dict[str, Any] = {
        "knowledge": knowledge_sha256,
        "outline": outline_sha256,
        "book_mem": book_memory_sha256,
    }
    if experiments_bundle_sha256:
        payload["experiments_bundle"] = experiments_bundle_sha256
    return canonical_sha256(payload)


def compute_audio_manifest_input_hash(
    chunk_hashes: Mapping[str, str],
    beat_holds: Sequence[tuple[str, float, bool, str]],
    *,
    fps: int = 30,
) -> str:
    """Node N3b (`audio_manifest(s)`): canonical hash over chunk hashes & beat timing holds."""
    return canonical_sha256(
        {
            "chunks": {k: chunk_hashes[k] for k in sorted(chunk_hashes)},
            "beat_holds": [
                [beat_id, round(float(hold_s), 6), bool(ponder), caption_text]
                for beat_id, hold_s, ponder, caption_text in beat_holds
            ],
            "fps": int(fps),
        }
    )


def compute_storyboard_scene_chunk_hashes(
    scene: StoryboardScene,
    *,
    model: str,
    voice_id: str,
    language: str = "en-US",
    style_map: Mapping[str, str] | None = None,
    fps: int = 30,
) -> tuple[dict[str, str], str]:
    """Compute Node N3a per-chunk hashes and Node N3b ``audio_input_hash`` for a scene.

    Anchor tags (``<anchor id="..."/>``) are stripped before hashing so timing tweaks
    leave ``chunk_hashes`` identical ($0 TTS cache hit) while ``visual_hold_s`` or
    ``caption_text`` edits invalidate only ``audio_input_hash`` (N3b).
    """
    resolved_styles = style_map if style_map is not None else STYLE_CUE_TO_GEMINI_STYLE
    chunk_texts: dict[str, list[str]] = {}
    chunk_style_cues: dict[str, str] = {}
    beat_holds: list[tuple[str, float, bool, str]] = []

    for beat in scene.beats:
        cid = beat.tts_chunk_id
        clean_text = strip_anchor_tags(beat.audio_track.spoken_text)
        chunk_texts.setdefault(cid, []).append(clean_text)
        chunk_style_cues.setdefault(cid, beat.audio_track.style_cue)
        beat_holds.append(
            (
                beat.beat_id,
                beat.audio_track.visual_hold_s,
                beat.audio_track.pause_and_ponder,
                beat.audio_track.caption_text,
            )
        )

    chunk_hashes: dict[str, str] = {}
    for cid, parts in chunk_texts.items():
        joined = re.sub(r"\s{2,}", " ", " ".join(p for p in parts if p)).strip()
        style_cue = chunk_style_cues[cid]
        resolved_style = resolved_styles.get(style_cue, "")
        chunk_hashes[cid] = compute_tts_chunk_hash(
            model=model,
            voice_id=voice_id,
            language=language,
            style=resolved_style,
            tts_text_clean=joined,
        )

    audio_input_hash = compute_audio_manifest_input_hash(chunk_hashes, beat_holds, fps=fps)
    return chunk_hashes, audio_input_hash


def compute_asset_spec_hash(
    asset: AssetSpec | Mapping[str, Any],
    *,
    template_sha256: str | None = None,
    symbol_palette: Mapping[str, Any] | None = None,
    fonts_sha256: str | None = None,
    visual_bible_sha256: str = "",
    saturation_boost: float | None = None,
    tokens_sha256: str | None = None,
    vendor_sha256: str | None = None,
    data_ref_sha256: str | None = None,
    theme_sha256: str | None = None,
) -> str:
    """Node N3c (`asset(s, a)`): canonical hash over asset spec, template, palette & fonts."""
    data = asset.model_dump(mode="json") if isinstance(asset, BaseModel) else dict(asset)
    palette_payload = (
        {
            k: (v.model_dump(mode="json") if isinstance(v, BaseModel) else v)
            for k, v in symbol_palette.items()
        }
        if symbol_palette
        else {}
    )
    payload: dict[str, Any] = {
        "producer": data["producer"],
        "template": data.get("template"),
        "template_sha": template_sha256,
        "spec": data["spec"],
        "palette": palette_payload,
        "width_px": data.get("width_px", 1200),
        "dpr": data.get("dpr", 3),
        "fonts_sha": fonts_sha256,
    }
    if visual_bible_sha256:
        payload["visual_bible_sha256"] = visual_bible_sha256
    if saturation_boost is not None:
        payload["saturation_boost"] = round(float(saturation_boost), 4)
    if tokens_sha256:
        payload["tokens_sha256"] = tokens_sha256
    if vendor_sha256:
        payload["vendor_sha256"] = vendor_sha256
    if data_ref_sha256:
        payload["data_ref_sha256"] = data_ref_sha256
    if theme_sha256:
        payload["theme_sha256"] = theme_sha256
    return canonical_sha256(payload)


def compute_assets_bundle_hash(asset_spec_hashes: Mapping[str, str]) -> str:
    """Canonical bundle hash over a scene's compiled asset spec hashes."""
    return canonical_sha256({k: asset_spec_hashes[k] for k in sorted(asset_spec_hashes)})


def compute_scene_code_hash(scene_py_sha256: str, lecture_kit_sha256: str) -> str:
    """Canonical combined code hash over ``scene.py`` and ``lecture_kit.py``."""
    return canonical_sha256({"scene_py": scene_py_sha256, "lecture_kit": lecture_kit_sha256})


def compute_render_input_hash(
    *,
    code_sha256: str,
    lecture_kit_sha256: str,
    audio_manifest_sha256: str,
    assets_bundle_sha256: str,
    fps: int = 30,
    resolution: tuple[int, int] = (1920, 1080),
    math_engine: str = "typst",
    saturation_boost: float = 1.00,
    quality: Literal["draft_480p15", "final_1080p30"] = "final_1080p30",
    enable_ambient_canvas: bool | None = None,
    enable_bloom: bool | None = None,
    scene_edge_fade_s: float | tuple[float, float] | None = None,
    video_overlays_sha256: str | None = None,
    scene_engine: SceneEngine | None = None,
    web_kit_sha256: str | None = None,
    tokens_sha256: str | None = None,
    data_payload_sha256: str | None = None,
    experiment_refs_sha256: str | None = None,
    book_lut_sha256: str | None = None,
    theme_sha256: str | None = None,
) -> str:
    """Node N4 (`render(s)`): canonical hash over code, audio manifest, assets & render config."""
    if scene_engine is not None and scene_engine not in ("manim", "web"):
        raise ValueError(f"Unsupported scene_engine: {scene_engine!r}")
    render_cfg: dict[str, Any] = {
        "fps": int(fps),
        "resolution": [int(resolution[0]), int(resolution[1])],
        "math_engine": math_engine,
        "saturation_boost": round(float(saturation_boost), 4),
        "quality": quality,
    }
    if enable_ambient_canvas is not None:
        render_cfg["enable_ambient_canvas"] = bool(enable_ambient_canvas)
    if enable_bloom is not None:
        render_cfg["enable_bloom"] = bool(enable_bloom)
    if scene_edge_fade_s is not None:
        if isinstance(scene_edge_fade_s, Sequence) and not isinstance(
            scene_edge_fade_s, (str, bytes)
        ):
            if len(scene_edge_fade_s) != 2:
                raise ValueError(
                    f"scene_edge_fade_s sequence must have length 2, got {scene_edge_fade_s!r}"
                )
            fade_in_r = round(float(scene_edge_fade_s[0]), 4)
            fade_out_r = round(float(scene_edge_fade_s[1]), 4)
            render_cfg["scene_edge_fade_s"] = (
                [fade_in_r, fade_out_r] if fade_in_r != fade_out_r else fade_in_r
            )
        else:
            render_cfg["scene_edge_fade_s"] = round(float(scene_edge_fade_s), 4)
    if scene_engine == "web":
        render_cfg["scene_engine"] = "web"

    payload: dict[str, Any] = {
        "code": code_sha256,
        "kit": lecture_kit_sha256,
        "audio_manifest": audio_manifest_sha256,
        "assets_bundle": assets_bundle_sha256,
        "render_cfg": render_cfg,
    }
    if video_overlays_sha256 is not None:
        payload["video_overlays"] = video_overlays_sha256
    if web_kit_sha256 is not None:
        payload["web_kit_sha256"] = web_kit_sha256
    if tokens_sha256 is not None:
        payload["tokens_sha256"] = tokens_sha256
    if data_payload_sha256 is not None:
        payload["data_payload_sha256"] = data_payload_sha256
    if experiment_refs_sha256:
        payload["experiment_refs_sha256"] = experiment_refs_sha256
    if book_lut_sha256:
        payload["book_lut_sha256"] = book_lut_sha256
    if theme_sha256:
        payload["theme_sha256"] = theme_sha256
    return canonical_sha256(payload)


def compute_assembly_input_hash(
    *,
    scene_mp4_hashes: Sequence[tuple[str, str | None]],
    audio_manifest_hashes: Sequence[tuple[str, str | None]],
    beat_offset_hashes: Sequence[tuple[str, str | None]],
    music_cfg_hash: str,
    target_lufs: float = -14.0,
    quality: Literal["draft", "final"] = "final",
    sfx_events_hashes: Sequence[tuple[str, str | None]] | None = None,
    enable_sfx: bool | None = None,
    youtube_endscreen_s: float | None = None,
    theme_sha256: str | None = None,
) -> str:
    """Node N5 (`assemble_final`/`assemble_draft`): canonical hash over scene MP4s, audio & music."""
    payload: dict[str, Any] = {
        "scene_mp4s": [[sid, h] for sid, h in scene_mp4_hashes],
        "manifests": [[sid, h] for sid, h in audio_manifest_hashes],
        "offsets": [[sid, h] for sid, h in beat_offset_hashes],
        "music": music_cfg_hash,
        "target_lufs": round(float(target_lufs), 3),
        "quality": quality,
    }
    if sfx_events_hashes is not None:
        payload["sfx_events"] = [[sid, h] for sid, h in sfx_events_hashes]
    if enable_sfx is not None:
        payload["enable_sfx"] = bool(enable_sfx)
    if youtube_endscreen_s is not None and float(youtube_endscreen_s) > 0.0:
        payload["youtube_endscreen_s"] = round(float(youtube_endscreen_s), 3)
    if theme_sha256:
        payload["theme_sha256"] = theme_sha256
    return canonical_sha256(payload)


class SceneDagSnapshot(StrictModel):
    """Current computed hashes for a single scene used to plan surgical rebuilds."""

    scene_id: SceneIdStr
    storyboard_scene_hash: Sha256Str | None = None
    chunk_hashes: dict[str, Sha256Str] = Field(default_factory=dict)
    audio_input_hash: Sha256Str | None = None
    asset_spec_hashes: dict[str, Sha256Str] = Field(default_factory=dict)
    assets_bundle_hash: Sha256Str | None = None
    code_hash: Sha256Str | None = None
    render_input_hash: Sha256Str | None = None


class WorkspaceDagSnapshot(StrictModel):
    """Current computed workspace hashes across DAG nodes N0-N5."""

    prep_input_hash: Sha256Str | None = None
    ingestion_input_hash: Sha256Str | None = None
    storyboard_input_hash: Sha256Str | None = None
    scenes: dict[SceneIdStr, SceneDagSnapshot] = Field(default_factory=dict)
    assembly_draft_input_hash: Sha256Str | None = None
    assembly_final_input_hash: Sha256Str | None = None


class SceneInvalidation(StrictModel):
    """Surgical invalidation verdict for a single scene."""

    scene_id: SceneIdStr
    stale_tts_chunks: list[str] = Field(default_factory=list)
    audio_manifest_stale: bool = False
    stale_assets: list[str] = Field(default_factory=list)
    render_stale: bool = False

    @property
    def is_clean(self) -> bool:
        return (
            not self.stale_tts_chunks
            and not self.audio_manifest_stale
            and not self.stale_assets
            and not self.render_stale
        )


class InvalidationPlan(StrictModel):
    """Minimal downstream invalidation plan across all DAG nodes N0-N5."""

    prep_stale: bool = False
    ingestion_stale: bool = False
    storyboard_stale: bool = False
    scenes: dict[SceneIdStr, SceneInvalidation] = Field(default_factory=dict)
    assembly_draft_stale: bool = False
    assembly_final_stale: bool = False
    stale_reasons: list[str] = Field(default_factory=list)

    @property
    def stale_scene_ids(self) -> list[str]:
        return [sid for sid, inv in self.scenes.items() if not inv.is_clean]


def plan_dag_invalidation(
    manifest: ProjectManifest,
    snapshot: WorkspaceDagSnapshot,
) -> InvalidationPlan:
    """Compare ``manifest`` against ``snapshot`` and return minimal invalidated nodes.

    Follows the 6 surgical invalidation rules in ``plan_ingestion_ir.md`` §1.3:
    - Editing 1 chunk invalidates ONLY that chunk, its scene audio manifest, its scene render,
      and final assembly.
    - Editing ``visual_hold_s`` only invalidates that scene's audio manifest & render (0 TTS calls).
    - Editing 1 asset invalidates ONLY that asset, its scene render, and assembly (0 TTS calls).
    - Editing ``scene.py`` invalidates ONLY that scene's render and assembly (0 TTS/assets).
    - Toggling music / LUFS invalidates ONLY assembly (0 TTS/assets/renders).
    - Changing raw photos invalidates ``prep -> ingestion -> storyboard``.
    """
    reasons: list[str] = []

    prep_stale = False
    if snapshot.prep_input_hash is not None and (
        manifest.stages.prep.status != "done"
        or manifest.stages.prep.input_hash != snapshot.prep_input_hash
    ):
        prep_stale = True
        reasons.append("prep: input hash changed or stage incomplete")

    ingestion_stale = prep_stale
    if (
        not ingestion_stale
        and snapshot.ingestion_input_hash is not None
        and (
            manifest.stages.ingestion.status != "done"
            or manifest.stages.ingestion.input_hash != snapshot.ingestion_input_hash
        )
    ):
        ingestion_stale = True
        reasons.append("ingestion: prep_report hash changed or stage incomplete")
    elif prep_stale:
        reasons.append("ingestion: invalidated by upstream prep change")

    storyboard_stale = ingestion_stale
    if (
        not storyboard_stale
        and snapshot.storyboard_input_hash is not None
        and (
            manifest.stages.storyboard.status != "done"
            or manifest.stages.storyboard.input_hash != snapshot.storyboard_input_hash
        )
    ):
        storyboard_stale = True
        reasons.append("storyboard: knowledge/outline/book_memory hash changed")
    elif ingestion_stale:
        reasons.append("storyboard: invalidated by upstream ingestion change")

    scene_plans: dict[str, SceneInvalidation] = {}
    for scene_id, s_snap in snapshot.scenes.items():
        entry = manifest.scenes.get(scene_id)

        stale_chunks: list[str] = []
        for chunk_id, chunk_hash in s_snap.chunk_hashes.items():
            rec = entry.tts_chunks.get(chunk_id) if entry is not None else None
            if rec is None or rec.chunk_hash != chunk_hash or not rec.qa_passed:
                stale_chunks.append(chunk_id)
                reasons.append(f"{scene_id}: tts_chunk {chunk_id} hash changed or QA incomplete")

        removed_chunks = (
            set(entry.tts_chunks) - set(s_snap.chunk_hashes)
            if entry is not None and s_snap.chunk_hashes
            else set()
        )
        audio_manifest_stale = bool(stale_chunks) or bool(removed_chunks)
        if (
            not audio_manifest_stale
            and s_snap.audio_input_hash is not None
            and (
                entry is None
                or entry.audio_input_hash != s_snap.audio_input_hash
                or entry.audio_manifest_hash is None
            )
        ):
            audio_manifest_stale = True
            reasons.append(f"{scene_id}: audio_input_hash changed (timing/caption update)")

        stale_assets: list[str] = []
        for asset_id, spec_hash in s_snap.asset_spec_hashes.items():
            arec = entry.assets.get(asset_id) if entry is not None else None
            if arec is None or arec.spec_hash != spec_hash or arec.status != "done":
                stale_assets.append(asset_id)
                reasons.append(f"{scene_id}: asset {asset_id} spec_hash changed or incomplete")

        removed_assets = (
            set(entry.assets) - set(s_snap.asset_spec_hashes)
            if entry is not None and s_snap.asset_spec_hashes
            else set()
        )
        assets_bundle_changed = (
            bool(stale_assets)
            or bool(removed_assets)
            or (
                s_snap.assets_bundle_hash is not None
                and (entry is None or entry.assets_bundle_hash != s_snap.assets_bundle_hash)
            )
        )

        render_stale = audio_manifest_stale or assets_bundle_changed
        if (
            not render_stale
            and s_snap.code_hash is not None
            and (entry is None or entry.code_hash != s_snap.code_hash)
        ):
            render_stale = True
            reasons.append(f"{scene_id}: scene.py / lecture_kit.py code_hash changed")
        if (
            not render_stale
            and s_snap.render_input_hash is not None
            and (
                entry is None
                or entry.render_input_hash != s_snap.render_input_hash
                or entry.final_mp4_sha256 is None
            )
        ):
            render_stale = True
            reasons.append(f"{scene_id}: render_input_hash changed or render missing")

        scene_plans[scene_id] = SceneInvalidation(
            scene_id=scene_id,
            stale_tts_chunks=sorted(stale_chunks),
            audio_manifest_stale=audio_manifest_stale,
            stale_assets=sorted(stale_assets),
            render_stale=render_stale,
        )

    scene_set_changed = bool(snapshot.scenes) and (set(snapshot.scenes) != set(manifest.scenes))
    any_render_stale = any(inv.render_stale for inv in scene_plans.values()) or scene_set_changed

    assembly_final_stale = any_render_stale
    if (
        not assembly_final_stale
        and snapshot.assembly_final_input_hash is not None
        and (
            manifest.stages.assembly_final.status != "done"
            or manifest.stages.assembly_final.input_hash != snapshot.assembly_final_input_hash
        )
    ):
        assembly_final_stale = True
        reasons.append("assembly_final: music/LUFS/mp4/offset input hash changed")

    assembly_draft_stale = any_render_stale
    if (
        not assembly_draft_stale
        and snapshot.assembly_draft_input_hash is not None
        and (
            manifest.stages.assembly_draft.status != "done"
            or manifest.stages.assembly_draft.input_hash != snapshot.assembly_draft_input_hash
        )
    ):
        assembly_draft_stale = True
        reasons.append("assembly_draft: input hash changed or incomplete")

    return InvalidationPlan(
        prep_stale=prep_stale,
        ingestion_stale=ingestion_stale,
        storyboard_stale=storyboard_stale,
        scenes=scene_plans,
        assembly_draft_stale=assembly_draft_stale,
        assembly_final_stale=assembly_final_stale,
        stale_reasons=reasons,
    )


def apply_invalidation_plan(
    manifest: ProjectManifest,
    plan: InvalidationPlan,
) -> ProjectManifest:
    """Return a copy of ``manifest`` with ONLY invalidated nodes marked ``stale``."""
    updated = manifest.model_copy(deep=True)
    if plan.prep_stale and updated.stages.prep.status == "done":
        updated.stages.prep.status = "stale"
    if plan.ingestion_stale and updated.stages.ingestion.status == "done":
        updated.stages.ingestion.status = "stale"
    if plan.storyboard_stale and updated.stages.storyboard.status == "done":
        updated.stages.storyboard.status = "stale"
    if plan.assembly_draft_stale and updated.stages.assembly_draft.status == "done":
        updated.stages.assembly_draft.status = "stale"
    if plan.assembly_final_stale and updated.stages.assembly_final.status == "done":
        updated.stages.assembly_final.status = "stale"

    for scene_id, inv in plan.scenes.items():
        entry = updated.scenes.get(scene_id)
        if entry is None or inv.is_clean:
            continue
        for chunk_id in inv.stale_tts_chunks:
            if chunk_id in entry.tts_chunks:
                entry.tts_chunks[chunk_id].qa_passed = False
        for asset_id in inv.stale_assets:
            if asset_id in entry.assets and entry.assets[asset_id].status == "done":
                entry.assets[asset_id].status = "stale"
        if inv.render_stale and entry.status not in ("pending", "stale"):
            entry.status = "stale"
            entry.geometry_passed = False
            entry.vlm_qa_passed = False
    return updated


# ---------------------------------------------------------------------------
# TeX-Free Math Dry-Run Validator (`tex2typst` + `typst.compile()`)
# ---------------------------------------------------------------------------

_LABELED_GROUP_SUFFIX_RE = re.compile(r"^(.*)\s+:\s*([A-Za-z_][A-Za-z0-9_-]*)\s*$", re.DOTALL)


def _strip_labeled_math_groups(expr: str) -> str:
    """Unwrap Manim ``MathTypst`` ``{{ content : label }}`` spans before LaTeX conversion.

    Preserves standard LaTeX braces such as ``\\frac{{{ x : a }}}{y}`` by matching
    innermost double-brace capture groups with an explicit ``: label`` suffix.
    """
    if "{{" not in expr:
        return expr

    out: list[str] = []
    i = 0
    n = len(expr)
    while i < n:
        # Advance to the innermost `{{` if 3+ opening braces appear together (e.g. `\frac{{{ x : a }}}`)
        if expr[i : i + 2] == "{{" and not (i + 2 < n and expr[i + 2] == "{"):
            # Scan forward to find matching `}}` while balancing single `{` / `}`
            j = i + 2
            depth = 0
            found_close = -1
            while j < n:
                if expr[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if expr[j : j + 2] == "}}" and depth == 0:
                    found_close = j
                    break
                if expr[j] == "{":
                    depth += 1
                elif expr[j] == "}":
                    if depth == 0:
                        break
                    depth -= 1
                j += 1

            if found_close != -1:
                inner = expr[i + 2 : found_close]
                m = _LABELED_GROUP_SUFFIX_RE.match(inner)
                if m is not None:
                    content = _strip_labeled_math_groups(m.group(1).strip())
                    out.append(content)
                    i = found_close + 2
                    continue
        out.append(expr[i])
        i += 1
    return "".join(out)


def _resolve_bundled_fonts_dir() -> Path | None:
    for env_var in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        root = os.environ.get(env_var)
        if root:
            candidate = Path(root) / "assets" / "fonts"
            if candidate.is_dir():
                return candidate
    candidate = Path(__file__).resolve().parents[3] / "assets" / "fonts"
    return candidate if candidate.is_dir() else None


def latex_to_typst(expr: str) -> str:
    """Translate a LaTeX math expression into Typst math syntax via ``tex2typst``."""
    import tex2typst

    stripped = _strip_labeled_math_groups(expr.strip())
    if not stripped:
        raise ValueError("Empty math expression")
    return tex2typst.tex2typst(stripped)


def verify_math_expr(expr: str) -> tuple[bool, str]:
    """Dry-run convert LaTeX via ``tex2typst`` and compile via ``typst.compile()``.

    Runs 100% in-process with zero TeX Live dependency.

    Returns:
        ``(True, typst_math_expr)`` on success, or ``(False, error_message)`` on failure.
    """
    if not isinstance(expr, str) or not expr.strip():
        return False, "Empty math expression"

    try:
        typst_expr = latex_to_typst(expr)
    except (ValueError, RuntimeError, TypeError, ImportError) as exc:
        return False, f"tex2typst conversion failed: {exc}"

    if not typst_expr or not typst_expr.strip():
        return False, "tex2typst produced empty Typst output"

    try:
        import typst

        typst_source = f"$ {typst_expr} $".encode()
        compile_kwargs: dict[str, Any] = {"format": "svg"}
        fonts_dir = _resolve_bundled_fonts_dir()
        if fonts_dir is not None:
            compile_kwargs["font_paths"] = [str(fonts_dir)]
        svg_bytes = typst.compile(typst_source, **compile_kwargs)
        if not svg_bytes:
            return False, "typst.compile() returned empty SVG output"
    except (RuntimeError, ValueError, OSError, ImportError) as exc:
        return False, f"typst.compile() failed on {typst_expr!r}: {exc}"

    return True, typst_expr


# ---------------------------------------------------------------------------
# Referential Integrity & Unified Artifact Validation
# ---------------------------------------------------------------------------

SCHEMA_REGISTRY: dict[str, type[StrictModel]] = {
    "project": ProjectManifest,
    "book_memory": BookMemory,
    "chapter_knowledge": ChapterKnowledge,
    "storyboard": DirectorStoryboard,
    "audio_manifest": SceneAudioManifest,
    "anchors": AssetAnchorsManifest,
    "render_meta": RenderMeta,
    "actual_beat_offsets": ActualBeatOffsets,
    "prep_report": PrepReport,
    "visual_bible": BookVisualBible,
    "video_overlays": VideoOverlayManifest,
    "sfx_events": SfxEventManifest,
    "experiment_artifact": ExperimentArtifact,
    "experiment_refs": ExperimentRefsManifest,
    "critic_audit_report": CriticAuditReport,
    "theme_manifest": ThemeManifest,
    "theme": ThemeManifest,
}


def validate_chapter_knowledge_integrity(
    knowledge: ChapterKnowledge,
    *,
    check_math: bool = True,
) -> tuple[list[str], int]:
    """Check referential integrity across blocks/figures/DAG and verify all equations.

    Returns:
        ``(errors, equations_checked)`` where ``errors`` is empty on success.
    """
    errors: list[str] = []
    section_ids: set[str] = set()
    block_ids: set[str] = set()
    fig_ids: set[str] = set()
    eq_ids: set[str] = set()
    concept_ids: set[str] = {node.id for node in knowledge.concept_dag.nodes}

    for fig in knowledge.figures:
        if fig.fig_id in fig_ids:
            errors.append(f"Duplicate figure id: {fig.fig_id!r}")
        fig_ids.add(fig.fig_id)

    all_blocks: list[KnowledgeBlock] = []
    for section in knowledge.sections:
        if section.section_id in section_ids:
            errors.append(f"Duplicate section id: {section.section_id!r}")
        section_ids.add(section.section_id)
        for blk in section.blocks:
            if blk.block_id in block_ids:
                errors.append(f"Duplicate block id: {blk.block_id!r}")
            block_ids.add(blk.block_id)
            all_blocks.append(blk)
            for eq in blk.equations:
                if eq.eq_id in eq_ids:
                    errors.append(f"Duplicate equation id: {eq.eq_id!r}")
                eq_ids.add(eq.eq_id)

    for node in knowledge.concept_dag.nodes:
        for blk_ref in node.source_blocks:
            if blk_ref not in block_ids:
                errors.append(
                    f"ConceptNode {node.id!r} references unknown source_block {blk_ref!r}"
                )

    xref_prefix_sets = (
        ("blk_", block_ids),
        ("sec_", section_ids),
        ("fig_", fig_ids),
        ("eq_", eq_ids),
        ("c_", concept_ids),
    )
    for blk in all_blocks:
        for fig_ref in blk.figure_refs:
            if fig_ref not in fig_ids:
                errors.append(
                    f"KnowledgeBlock {blk.block_id!r} references unknown figure_ref {fig_ref!r}"
                )
        for xref in blk.cross_refs:
            for prefix, valid_ids in xref_prefix_sets:
                if xref.startswith(prefix) and xref not in valid_ids:
                    errors.append(
                        f"KnowledgeBlock {blk.block_id!r} references unknown cross_ref {xref!r}"
                    )
                    break

    equations_checked = 0
    if check_math:
        for blk in all_blocks:
            for eq in blk.equations:
                equations_checked += 1
                ok, detail = verify_math_expr(eq.latex)
                if not ok:
                    errors.append(
                        f"Equation {eq.eq_id!r} in block {blk.block_id!r} failed math "
                        f"dry-run: {detail}"
                    )

    return errors, equations_checked


def validate_artifact(
    kind: str,
    path: str | Path,
    *,
    check_math: bool = True,
) -> tuple[int, dict[str, Any]]:
    """Validate a JSON artifact against its locked ``StrictModel`` schema.

    Returns:
        ``(exit_code, report_dict)`` where exit code is:
        - ``0``: valid
        - ``1``: schema, DAG, referential integrity, or math validation failure
        - ``2``: unknown kind, missing/unreadable file, or malformed JSON
    """
    target = Path(path)
    model_cls = SCHEMA_REGISTRY.get(kind)
    if model_cls is None:
        expected_kinds = ", ".join(sorted(SCHEMA_REGISTRY))
        return 2, {
            "valid": False,
            "kind": kind,
            "path": str(target),
            "errors": [f"Unknown schema kind {kind!r}. Expected one of: {expected_kinds}"],
        }

    if not target.is_file():
        return 2, {
            "valid": False,
            "kind": kind,
            "path": str(target),
            "errors": [f"File not found: {target}"],
        }

    try:
        raw_text = target.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return 2, {
            "valid": False,
            "kind": kind,
            "path": str(target),
            "errors": [f"Failed to read/parse JSON: {exc}"],
        }

    try:
        model = model_cls.model_validate(data)
    except ValidationError as exc:
        formatted_errors = [
            f"{'.'.join(str(part) for part in err['loc']) or '<root>'}: {err['msg']}"
            for err in exc.errors()
        ]
        return 1, {
            "valid": False,
            "kind": kind,
            "path": str(target),
            "errors": formatted_errors,
        }
    except ObsidianThemeRemovedError as exc:
        return 1, {
            "valid": False,
            "kind": kind,
            "path": str(target),
            "errors": [str(exc)],
        }

    report: dict[str, Any] = {
        "valid": True,
        "kind": kind,
        "path": str(target),
        "schema_version": getattr(model, "schema_version", None),
        "errors": [],
    }

    if isinstance(model, ChapterKnowledge):
        integrity_errors, equations_checked = validate_chapter_knowledge_integrity(
            model, check_math=check_math
        )
        report["equations_checked"] = equations_checked
        if integrity_errors:
            report["valid"] = False
            report["errors"] = integrity_errors
            return 1, report

    return 0, report


# ---------------------------------------------------------------------------
# CLI Entrypoint (`schemas.py validate <kind> <path> [--json]`)
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="schemas.py",
        description="Validate chapter-to-lecture IR artifacts against locked Pydantic v2 schemas.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_parser = subparsers.add_parser(
        "validate",
        help="Validate a JSON artifact against its locked schema.",
    )
    validate_parser.add_argument(
        "kind",
        choices=tuple(SCHEMA_REGISTRY.keys()),
        help="Artifact schema kind to validate against.",
    )
    validate_parser.add_argument(
        "path",
        type=Path,
        help="Path to the JSON artifact file.",
    )
    validate_parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON validation report on stdout.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    if args.command == "validate":
        exit_code, report = validate_artifact(args.kind, args.path)
        if args.as_json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        elif exit_code == 0:
            extra = ""
            if "equations_checked" in report:
                extra = f" ({report['equations_checked']} equation(s) verified)"
            print(f"OK: {report['kind']} valid: {report['path']}{extra}")
        else:
            print(
                f"FAIL: {report['kind']} invalid ({len(report['errors'])} error(s)): "
                f"{report['path']}",
                file=sys.stderr,
            )
            for err in report["errors"]:
                print(f"  - {err}", file=sys.stderr)
        return exit_code

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
