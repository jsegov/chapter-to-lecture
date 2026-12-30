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
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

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
# Canonical 3Blue1Brown Palette & Shared Enum Literals
# ---------------------------------------------------------------------------

CANONICAL_3B1B_PALETTE: dict[str, str] = {
    "BLACK": "#000000",
    "DARK_INK": "#010101",  # Typst.init_colors() guard for dark text on bright pills
    "CARD_BG": "#0D1117",
    "CARD_BG_ELEVATED": "#161B22",
    "CARD_BORDER": "#30363D",
    "BLUE": "#58C4DD",
    "YELLOW": "#FFFF00",
    "TEAL": "#5CD0B3",
    "GREEN": "#83C167",
    "RED": "#FC6255",
    "ORANGE": "#FF862F",
    "PURPLE": "#9A72AC",
    "WHITE": "#FFFFFF",
    "GREY_B": "#BBBBBB",
    "GREY_D": "#444444",
}

PaletteColorName = Literal[
    "BLUE",
    "YELLOW",
    "TEAL",
    "GREEN",
    "RED",
    "ORANGE",
    "PURPLE",
    "WHITE",
    "GREY_B",
    "GREY_D",
]

StyleCue = Literal["exposition", "wonder", "puzzle", "recap"]

STYLE_CUE_TO_GEMINI_STYLE: dict[str, str] = {
    "exposition": "calm, clear, curious educational narration",
    "puzzle": "engaged, conversational, lightly inquisitive",
    "wonder": "warm, slightly slower, thoughtful wonder",
    "recap": "steady, grounded, reassuring",
}

VisualModality = Literal[
    "manim",
    "manim_card",
    "manim_diagram",
    "manim_chart",
    "manim_figure_overlay",
]

ActName = Literal[
    "act1_hook",
    "act2_toy_sandbox",
    "act3_visual_discovery",
    "act4_formalism_reveal",
    "act5_scale_nuance",
    "act6_caveats_misconceptions",
    "act7_synthesis_callback",
]

ACT_ORDER: tuple[str, ...] = (
    "act1_hook",
    "act2_toy_sandbox",
    "act3_visual_discovery",
    "act4_formalism_reveal",
    "act5_scale_nuance",
    "act6_caveats_misconceptions",
    "act7_synthesis_callback",
)

MusicMood = Literal["curiosity", "build", "derivation", "resolution", "none"]

HtmlCardTemplate = Literal[
    "trace_review_card",
    "rubric_diff_card",
    "code_card",
    "ui_mockup_card",
    "comparison_card",
]

AssetProducer = Literal["html_card", "d2_diagram", "mpl_chart"]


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
    saturation_boost: float = Field(1.30, ge=1.0, le=1.5)
    target_lufs: float = Field(-14.0, ge=-24.0, le=-10.0)
    music_enabled: bool = True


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
    storyboard: StageRecord = Field(default_factory=StageRecord)
    assembly_draft: StageRecord = Field(default_factory=StageRecord)
    assembly_final: StageRecord = Field(default_factory=StageRecord)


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
    code_path: str  # "04_scenes/<scene_id>/scene.py"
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


class TelemetrySummary(StrictModel):
    tts_requests_sent: int = 0
    tts_audio_seconds_billed: float = 0.0
    transcribe_audio_seconds_billed: float = 0.0
    music_tracks_generated: int = 0
    estimated_api_cost_usd: float = 0.0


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
    preferred_runtime_band_min: tuple[int, int] = (18, 30)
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


class BookMemory(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    book_id: SlugStr
    book_title: str
    authors: list[str] = Field(default_factory=list)
    voice_config_ref: str | None = None
    learner_profile: LearnerProfile = Field(default_factory=LearnerProfile)
    global_symbol_color_ledger: dict[str, SymbolLedgerEntry] = Field(default_factory=dict)
    notation_collisions: list[NotationCollision] = Field(default_factory=list)
    completed_chapters: list[CompletedChapterRecord] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 5. Stage 2 Director Storyboard Schema (`02_pedagogy/director_storyboard.json`)
# ---------------------------------------------------------------------------


class PacingProfile(StrictModel):
    target_overall_wpm_range: tuple[int, int] = (165, 185)
    target_active_wpm_range: tuple[int, int] = (185, 200)
    target_silence_ratio_range: tuple[float, float] = (0.10, 0.15)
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
    template: HtmlCardTemplate | str | None = None
    spec: dict[str, Any]
    expected_anchors: list[str] = Field(default_factory=list)
    expected_routes: list[str] = Field(default_factory=list)
    width_px: int = Field(1200, ge=400, le=1920)
    dpr: int = Field(3, ge=2, le=4)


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


class BeatVisualTrack(StrictModel):
    layout_zones: LayoutZones = Field(default_factory=LayoutZones)
    on_screen_text_max_words: int = Field(..., ge=0, le=25)
    active_equation_lines: int = Field(0, ge=0, le=3)
    display_latex: list[DisplayEquationRef] = Field(default_factory=list)
    asset_refs: list[str] = Field(default_factory=list)
    visual_events: list[VisualEvent] = Field(..., min_length=1)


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
    except (OSError, json.JSONDecodeError) as exc:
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
