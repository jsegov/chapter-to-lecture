"""Stage 2 deterministic pre-render storyboard linter (`lint_storyboard.py`).

Enforces all 16 deterministic v4/v5 rules (`L01`-`L16`) at $0 API cost before Stage 3 TTS begins:
  - L01: Schema, Provenance & Silent `omitted_topics[]` Ref Integrity (`DirectorStoryboard`, `omitted_topics[]`, `chapter_knowledge.json`)
  - L02: Empirical 3b1b WPM, Per-Beat Sanity, Pause-Tier & Silence Budget (165-185 overall, 175-205 active, 8-14% silence)
  - L03: Spoken-Math, Vocal-Tag Presence & TTS Tag Hygiene (bans LaTeX, Unicode math, SSML, `<long pause>`, caption leaks)
  - L04: Spoken-Craft Positives & Condescending Language Ban (contractions, sentence length, `?` cadence, no `obviously`, etc.)
  - L05: Term Budget (`>= 150` w/term) & Opening Framing Cap (`<= 2` terms in first 150w across `OPENING_ACTS`)
  - L06: Stage-Setting Opening & 7-Act Inversion (`act0_stage_setting`/`act1_hook` formalism/equation ban, `>= 30%` arrival, monotonic acts)
  - L07: Goldilocks Multi-Beat `tts_chunk_id` (75-150w, contiguous, uniform `style_cue`, warn single-beat `> 95w`, `<= 90` RPD, `?` guard)
  - L08: Audio <-> Visual Anchor & Asset Parity (strict 1:1 `<anchor/>` <-> `anchor:`, asset refs/anchors)
  - L09: Visual Design, Anti-Slide-Deck Caps & Copyright Policy (`<= 4` colors, `RESERVED_EMPTY`, `redraw_first`, HTML card caps & two-tier overlap)
  - L10: TeX-Free Math Dry-Run Gate (`tex2typst` + `typst.compile()` when `math_engine == "typst"`)
  - L11: Standalone YouTube Self-Containment Gate (zero handout/study-sheet mentions, zero spoken/visual book/page/chapter/next-video/figure/further-reading plugs anywhere including final beat; explicitly permits domain-level world-map visuals/outros without chapter or next-video plugs; internal IDs & unclosed sibling crowding guards; muted `source_citation` allowance)
  - L12: Visual-Cadence & Shot Rhythm Guard (legacy V1-V4: WARNING-only; V5 mode: ERROR with >20s static window, shot/camera diversity, editorial_plate parallax/rack-focus)
  - L13: Transition Continuity & Object Permanence (V5 mode ERROR: >=40% carry_morph, <=20% fade_clear, zero consecutive fade_clear, carry_objects[] continuity)
  - L14: Anti-Slide-Deck Composition Cap (V5 mode ERROR: <=20% SPLIT_STAGE_COMPARE, zero consecutive splits, <=2 boxed assets/containers per beat w/ single act7 exception)
  - L15: Concrete-Before-Abstraction (V5 mode WARNING, ERROR w/ --strict: first primary eq_id intro requires CONCRETE_TO_SYMBOL_MORPH / LIVE_PARAM_EXPLORER or concrete preceding carry_objects[]; exempts rewrites/callbacks/act7)
  - L16: Computed-Truth Epistemic Honesty, Artifact Integrity, Runtime Cap & Omni Audio Hygiene (`L16a` artifact SHA-256 + `llm_simulated_raters` disclosure, `L16b` <=35% demo runtime cap WARNING / ERROR w/ --strict, `L16c` no orphaned `experiment_ref`, `L16d` `omni_video` `strip_audio: false` zero-narration-overlap guard)

CLI usage:
    python lint_storyboard.py --workspace <chapter_dir> [--v5] [--strict] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import ctl_tokens
from run_experiments import (
    ExperimentIntegrityError,
    load_and_verify_experiment,
    resolve_experiment_artifact_path,
)
from schemas import (
    ACT_ORDER,
    ANCHOR_TAG_RE,
    BANNED_OBSIDIAN_ACCENT_HEXES,
    BANNED_OBSIDIAN_HEXES,
    DEFAULT_THEME_ID,
    OPENING_ACTS,
    REMOVED_LEGACY_PRESETS,
    ChapterKnowledge,
    DirectorStoryboard,
    ExperimentArtifact,
    ObsidianThemeRemovedError,
    StrictModel,
    canonical_theme_palette,
    load_project_manifest,
    save_json_atomic,
    verify_math_expr,
)

_L09_HEX_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}\b")
LECTURE_SAFE_VOCAL_TAGS: frozenset[str] = frozenset({"<short pause>", "<breath>", "<chuckle>"})

_LONG_PAUSE_RE = re.compile(r"<\s*long\s+pause\s*>", re.IGNORECASE)
_VOCAL_TAG_STRIP_RE = re.compile(r"<(?:short pause|breath|chuckle)>", re.IGNORECASE)
_ANY_ANGLE_TAG_RE = re.compile(r"<[^<>]+>")
_CAPTION_LEAK_TAG_RE = re.compile(r"</?[a-zA-Z][^<>]*>")
_LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+")
_RAW_MATH_SYNTAX_RE = re.compile(r"[\$\{\}\^]|_[A-Za-z0-9]")
_UNICODE_MATH_RE = re.compile(r"[∫∑∏√∇∂∀∃∈≤≥≠≈∞±×÷→←↔ℝℕℤℚℂ\u0370-\u03ff\u1f00-\u1fff]")
_LITERAL_SYNTAX_PROSE_RE = re.compile(
    r"\b(backslash|open paren|close paren|superscript|subscript)\b", re.IGNORECASE
)
_FORBIDDEN_WORDS_RE = re.compile(
    r"\b(obviously|clearly|trivially|trivial|simply memorize|"
    r"as is easily seen|it is easy to see|needless to say)\b",
    re.IGNORECASE,
)
_WORD_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")

# Explicit conversational contraction allowlist (excludes possessives like "Cohen's" / "Fleiss's")
_CONTRACTION_RE = re.compile(
    r"\b(?:"
    r"(?:don|doesn|didn|can|won|wouldn|shouldn|couldn|isn|aren|wasn|weren|haven|hasn|hadn)['’]t|"
    r"(?:it|that|there|here|what|who|where|how|let|he|she)['’]s|"
    r"(?:we|they|you)['’]re|"
    r"i['’]m|"
    r"(?:we|you|they|i)['’]ve|"
    r"(?:we|you|they|it|i|he|she|that)['’]ll|"
    r"(?:we|you|they|it|i|he|she)['’]d"
    r")\b",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"[.!?]+(?:\s+|$)")

_SPOKEN_NUM_PAT = (
    r"(?:"
    r"\d+"
    r"|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:[-\s](?:one|two|three|four|five|six|seven|eight|nine))?"
    r"|(?:ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)"
    r"|(?:one|two|three|four|five|six|seven|eight|nine)"
    r")"
)

# L11a: Study-sheet / companion-handout mentions — ERROR EVERYWHERE (incl. final beat & source_citation)
_L11_HANDOUT_SHEET_RE = re.compile(
    r"\b(?:(?:companion|reference|handout|printable)\s+)?(?:study|cheat)\s+sheets?\b"
    r"|\b(?:companion[_-])?(?:study|cheat)[_-]sheets?(?:\.md)?\b",
    re.IGNORECASE,
)

# L11b (part 1): Page-number homework — ERROR EVERYWHERE (even final beat; exempt ONLY in spec.source_citation)
_L11_PAGE_REF_RE = re.compile(
    rf"\b(?:pages?\s+{_SPOKEN_NUM_PAT}\b"
    r"|pp?\.\s*\d+\b"
    r"|(?:read|open|check(?:\s+out)?|see|consult|turn\s+to)\s+(?:those|these|the)\s+pages?\b"
    r"|check\s+out\s+pages?\b)",
    re.IGNORECASE,
)

# L11b (part 2): Book-buddy / further-reading / author plugs — ERROR everywhere (exempt ONLY in spec.source_citation)
_L11_BOOK_PUNT_RE = re.compile(
    r"\b(?:"
    r"(?:in|from|inside|throughout)\s+(?:the|this|their|our)\s+(?:whole\s+)?(?:book|textbook)"
    r"|(?:open|read|check(?:\s+out)?|grab|consult|see|pick\s+up|explore)\s+(?:the|this|their|our)\s+(?:book|textbook)"
    r"|the\s+textbook(?:'s|’s)?"
    r"|book\s+(?:pointer|signpost|co-pilot|copilot|handoff|companion|homework)"
    r"|textbook\s+(?:co-pilot|copilot|handoff|formula|adjectives|listing|table|exercise|exercises)"
    r"|go\s+look\s+(?:at|up)\s+(?:the\s+)?(?:book|chapter|pages?|table|figure|textbook|study)"
    r"|warning\s+box\s+on\s+page"
    r"|further\s+reading"
    r"|for\s+(?:more|additional|extra)\s+(?:examples?|details?|practice|exercises?|depth|reading)[^.!?\n]{0,80}\b(?:book|textbook)"
    r"|(?:check\s+out|grab|pick\s+up)\s+[^.!?;,\n]{2,90}?\bby\s+(?-i:[A-Z][a-z'’-][A-Za-z'’-]*?(?:\s+(?:&|and)\s+[A-Z][a-z'’-][A-Za-z'’-]*|\s+[A-Z][a-z'’-][A-Za-z'’-]*)+)"
    r"|(?:check\s+out|grab|pick\s+up)\s+[\"'“‘]?(?-i:[A-Z][A-Za-z0-9'’:&-]+(?:\s+(?:[A-Z][A-Za-z0-9'’:&-]+|for|of|in|to|the|and|on|with|a|an)){1,8})[\"'”’]?\s+by\s+(?-i:[A-Z][a-z'’-][A-Za-z'’-]+)"
    r")\b",
    re.IGNORECASE,
)

# L11c: Chapter-index & sequel-video framing — ERROR everywhere (titles/headers/markers/beats; exempt ONLY in spec.source_citation)
# Explicitly allows domain-framed world-map visuals/outros (e.g. "Automated Judges" tower, "next engineering puzzle")
# while strictly banning "Chapter N", "next chapter", "next video", "click here for ...", etc.
_L11_CHAPTER_FRAMING_RE = re.compile(
    rf"\b(?:"
    rf"(?:welcome\s+to|in|from|read|open|next|last|previous|this)\s+chapter\b"
    rf"|chapter\s+{_SPOKEN_NUM_PAT}\b"
    rf"|the\s+chapter(?:'s|’s)?\b"
    rf"|ch\.\s*\d+\b"
    rf"|(?:next|previous|last)\s+(?:video|episode|lecture|installment)\b"
    rf"|click\s+(?:here|below|above|the\s+link)\s+(?:for|to\s+(?:watch|see|open))\b"
    rf")",
    re.IGNORECASE,
)

# L11d: Book-internal figure/table/section/listing numbering — ERROR everywhere (exempt ONLY in spec.source_citation)
_L11_FIG_TABLE_RE = re.compile(
    r"\b(?:figure|fig\.?|table|section|sec\.?|listing|box)\s+\d+\s*[-–.]\s*\d+\b"
    r"|\b(?:figure|table|listing|section)\s+"
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten)\s*"
    r"(?:dash|point|dot|-)\s*"
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten)\b",
    re.IGNORECASE,
)

# L11e: Visual banner / header / badge leaks — ERROR on titles, markers, layout_zones & asset non-citation text
_L11_VISUAL_BANNER_RE = re.compile(
    r"\b(?:book\s+signpost|book\s+pointer|book\s+co-pilot|textbook\s+co-pilot"
    r"|study\s+sheet|companion\s+reading|further\s+reading|ch\.\s*\d+|pp?\.\s*\d+)\b",
    re.IGNORECASE,
)

# L11f: Unexplained book-internal example/trace IDs — WARNING (avoids false positives on "Case 1", "Example 1")
_L11_INTERNAL_ID_RE = re.compile(
    rf"\btrace\s+(?:#|number\s+)?{_SPOKEN_NUM_PAT}\b"
    r"|\b(?:example|exercise|problem|listing)\s+\d+\s*[-–.]\s*\d+\b"
    r"|\b(?:example|exercise|problem|listing)\s+#\d+\b",
    re.IGNORECASE,
)

# L12: Visual-cadence anti-box-spam & monotone text-wall patterns
_L12_BOX_SPAM_RE = re.compile(
    r"\b(?:"
    r"(?:3|three|4|four)[-\s]+(?:column|col|card|box|panel|pillar|tile)s?"
    r"|(?:card|box|panel)\s+grid"
    r"|side[-\s]by[-\s]side\s+(?:cards|boxes|panels)"
    r"|wireframe\s+box(?:es)?"
    r")\b",
    re.IGNORECASE,
)
_L12_DYNAMIC_ACTION_RE = re.compile(
    r"\b(?:morph|transform|plot|graph|chart|zoom|spotlight|trace|animate|sweep|gauge|slider|diagram|square|matrix|number\s+line)\b",
    re.IGNORECASE,
)
_L12_LAYER_REVEAL_RE = re.compile(
    r"\b(?:reveal_layer|overlay_layer|layer[\s_-]*[1-9]\d*|reveal\s+(?:the\s+)?[a-z0-9_-]+\s+layer|layer\s+reveal)\b",
    re.IGNORECASE,
)
_L12_EDITORIAL_MOTION_SHOTS: frozenset[str] = frozenset({"PARALLAX_PUSH", "RACK_FOCUS_DETAIL"})
_L13_CARRY_TRANSITIONS: frozenset[str] = frozenset({"carry_morph", "spatial_pan", "rack_handoff"})
_L14_BOXED_ASSET_PRODUCERS: frozenset[str] = frozenset({"html_card", "d2_diagram", "mpl_chart"})
_L14_WORD_TO_INT: dict[str, int] = {
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
}
_L14_EXPLICIT_BOX_COUNT_RE = re.compile(
    r"\b(?:(?P<num>[3-9]|[1-9]\d)|(?P<word>three|four|five|six|seven|eight|nine))"
    r"[-\s]+(?:glass\s*cards?|metric\s*stat\s*cards?|callout\s*banners?|cards?|boxes?|panels?|tiles?|columns?|pillars?)\b",
    re.IGNORECASE,
)
_L14_BOX_CTOR_RE = re.compile(
    r"\b(?:GlassCard|MetricStatCard|CalloutBanner|EditorialFrame)\b",
)
_L15_CONCRETE_SHOTS: frozenset[str] = frozenset({"CONCRETE_TO_SYMBOL_MORPH", "LIVE_PARAM_EXPLORER"})

# L16: Computed-Truth epistemic honesty, runtime cap & omni_video audio hygiene
_L16_DEMO_RUNTIME_CAP: float = 0.35
_L16_SIMULATED_DISCLOSURE_RE = re.compile(
    r"\b(?:"
    r"simulated|synthetic|multi[-\s]?model|llm(?:s|\s+(?:raters?|judges?|models?|reviewers?))?"
    r"|(?:two|three|four|five|multiple|language|ai)\s+models?"
    r"|(?:ai|model)\s+(?:raters?|judges?|reviewers?|personas?)"
    r"|models"
    r")\b",
    re.IGNORECASE,
)
_L16_DECEPTIVE_HUMAN_CLAIM_RE = re.compile(
    r"(?:"
    r"\b(?:(?:two|three|four|five|\d+|our|real|actual)\s+)?(?:real\s+)?human\s+"
    r"(?:engineers?|annotators?|reviewers?|raters?|experts?|team|graders?)\s+"
    r"(?:graded|scored|labeled|labelled|rated|evaluated|judged|reviewed)\b"
    r"|(?<!\bnot\s)\b(?:graded|scored|labeled|labelled|rated|evaluated)\s+by\s+"
    r"(?:(?:two|three|four|five|\d+|real|actual)\s+)?humans?\b"
    r")",
    re.IGNORECASE,
)

# Metadata / structural / duplicate keys skipped when counting rendered html_card words
_SPEC_NON_TEXT_KEYS: frozenset[str] = frozenset(
    {
        "anchor_id",
        "tone",
        "mode",
        "role",
        "style",
        "kind",
        "language",
        "status_dot",
        "active",
        "mono",
        "auto_word_diff",
        "line_start",
        "start_line",
        "end_line",
        "diff_lines",
        "substring",  # prevents double-counting turns[].highlight_spans[].substring
        "highlight_spans",
        "source_citation",  # muted corner attribution exempt from L09 word/overlap & L11b-f
    }
)

_OVERLAP_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "but",
        "if",
        "then",
        "else",
        "when",
        "while",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "at",
        "by",
        "from",
        "as",
        "into",
        "about",
        "that",
        "this",
        "these",
        "those",
        "it",
        "its",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "not",
        "no",
        "so",
        "we",
        "you",
        "your",
        "our",
        "they",
        "their",
        "he",
        "she",
        "his",
        "her",
        "them",
        "can",
        "will",
        "just",
        "more",
        "one",
        "two",
        "all",
        "each",
        "every",
        "only",
        "also",
        "very",
        "than",
        "what",
        "which",
        "who",
        "how",
        "why",
        "where",
        "there",
        "here",
        "up",
        "out",
        "over",
        "after",
        "before",
    }
)

_L09_SCHEMA_FIELDS: frozenset[str] = frozenset(
    {
        "bottom_caption_safe_zone",
        "active_palette_keys",
        "on_screen_text_max_words",
        "active_equation_lines",
    }
)
_REQUIRED_POST_OPENING_ACTS: frozenset[str] = frozenset(
    {
        "act2_toy_sandbox",
        "act3_visual_discovery",
        "act4_formalism_reveal",
        "act7_synthesis_callback",
    }
)


class LintFinding(StrictModel):
    rule_id: str
    severity: Literal["ERROR", "WARNING"]
    scene_id: str | None = None
    beat_id: str | None = None
    message: str


class LintMetrics(StrictModel):
    overall_wpm: float = 0.0
    active_wpm: float = 0.0
    silence_ratio: float = 0.0
    total_words: int = 0
    total_chunks: int = 0
    words_per_new_term: float = 0.0
    first_formalism_pct: float | None = None
    # v2/v3 pedagogy, spoken-craft, anti-slide-deck & standalone telemetry
    block_coverage_ratio: float | None = None
    omitted_topic_count: int = 0
    standalone_leak_count: int = 0
    short_hold_beat_ratio: float = 0.0
    contractions_per_100w: float = 0.0
    vocal_tag_count: int = 0
    avg_sentence_words: float = 0.0
    direct_questions_per_4min: float = 0.0
    manim_card_runtime_ratio: float = 0.0
    max_consecutive_card_scenes: int = 0
    max_html_card_words: int = 0
    cadence_warning_count: int = 0
    deixis_warning_count: int = 0
    v5_motion_mode: bool = False
    computed_truth_runtime_ratio: float = 0.0


class StoryboardLintReport(StrictModel):
    passed: bool
    error_count: int
    warning_count: int
    metrics: LintMetrics
    findings: list[LintFinding]


def strip_spoken_tags(text: str) -> str:
    """Strip valid ``<anchor id="..."/>`` and allowlisted vocal tags from ``spoken_text``."""
    no_anchors = ANCHOR_TAG_RE.sub(" ", text)
    no_vocals = _VOCAL_TAG_STRIP_RE.sub(" ", no_anchors)
    return re.sub(r"\s{2,}", " ", no_vocals).strip()


def count_spoken_words(text: str) -> int:
    """Count clean spoken words after stripping valid anchor & allowlisted vocal tags."""
    return len(_WORD_TOKEN_RE.findall(strip_spoken_tags(text)))


def _tokenize_lower(text: str) -> set[str]:
    return {tok.lower() for tok in _WORD_TOKEN_RE.findall(text)}


def _extract_html_card_text(obj: Any) -> str:
    """Recursively extract rendered text from an ``html_card`` ``asset.spec`` dict."""
    parts: list[str] = []

    def _walk(val: Any) -> None:
        if isinstance(val, str):
            stripped = val.strip()
            if stripped:
                parts.append(stripped)
        elif isinstance(val, dict):
            for k, v in val.items():
                if str(k) in _SPEC_NON_TEXT_KEYS:
                    continue
                _walk(v)
        elif isinstance(val, list):
            for item in val:
                _walk(item)

    _walk(obj)
    return " ".join(parts)


def _content_tokens(text: str) -> set[str]:
    """Extract lowercase content-word tokens (>= 3 chars, excluding common stopwords)."""
    return {
        tok.lower()
        for tok in _WORD_TOKEN_RE.findall(text)
        if len(tok) >= 3 and tok.lower() not in _OVERLAP_STOPWORDS
    }


def _add(
    findings: list[LintFinding],
    rule_id: str,
    severity: Literal["ERROR", "WARNING"],
    message: str,
    *,
    scene_id: str | None = None,
    beat_id: str | None = None,
) -> None:
    findings.append(
        LintFinding(
            rule_id=rule_id,
            severity=severity,
            scene_id=scene_id,
            beat_id=beat_id,
            message=message,
        )
    )


def _load_workspace_context(
    workspace: Path,
    findings: list[LintFinding],
    *,
    explicit_theme: str | None = None,
) -> tuple[ChapterKnowledge | None, str, str, str]:
    """Load optional ``chapter_knowledge.json``, ``project.json`` config defaults, and V6 theme."""
    figure_policy = "redraw_first"
    math_engine = "typst"
    theme_id: str = DEFAULT_THEME_ID
    project_reported_removed = False

    project_path = workspace / "project.json"
    if project_path.is_file():
        try:
            manifest = load_project_manifest(project_path)
            figure_policy = manifest.config.figure_policy
            math_engine = manifest.config.math_engine
        except (OSError, ValidationError, ValueError) as exc:
            err_msg = str(exc)
            if any(preset in err_msg.lower() for preset in REMOVED_LEGACY_PRESETS):
                project_reported_removed = True
                _add(findings, "L01", "ERROR", f"project.json theme error: {err_msg}")
            else:
                _add(
                    findings,
                    "L01",
                    "WARNING",
                    f"Could not parse project.json ({exc}); defaulting to redraw_first & typst.",
                )

    try:
        theme_id = ctl_tokens.resolve_theme_id(workspace, explicit_theme=explicit_theme)
    except ObsidianThemeRemovedError as exc:
        if not project_reported_removed:
            _add(findings, "L01", "ERROR", str(exc))
        theme_id = DEFAULT_THEME_ID
    except ValueError as exc:
        _add(findings, "L01", "ERROR", f"Invalid V6 theme configuration: {exc}")
        theme_id = DEFAULT_THEME_ID

    knowledge: ChapterKnowledge | None = None
    ck_path = workspace / "01_ingested" / "chapter_knowledge.json"
    if ck_path.is_file():
        try:
            knowledge = ChapterKnowledge.model_validate_json(ck_path.read_text(encoding="utf-8"))
        except (OSError, ValidationError, ValueError) as exc:
            _add(
                findings,
                "L01",
                "ERROR",
                f"Failed to load/validate 01_ingested/chapter_knowledge.json: {exc}",
            )

    return knowledge, figure_policy, math_engine, theme_id


def _check_l01_provenance(
    storyboard: DirectorStoryboard,
    knowledge: ChapterKnowledge | None,
    findings: list[LintFinding],
) -> tuple[float | None, int]:
    expected_indices = list(range(1, len(storyboard.scenes) + 1))
    actual_indices = [s.scene_index for s in storyboard.scenes]
    if actual_indices != expected_indices:
        _add(
            findings,
            "L01",
            "ERROR",
            f"scene_index values must be contiguous {expected_indices}, got {actual_indices}.",
        )

    seen_scenes: set[str] = set()
    seen_beats: set[str] = set()

    ck_blocks: set[str] = set()
    ck_figures: set[str] = set()
    ck_equations: set[str] = set()
    if knowledge is not None:
        ck_figures = {fig.fig_id for fig in knowledge.figures}
        for sec in knowledge.sections:
            for blk in sec.blocks:
                ck_blocks.add(blk.block_id)
                for eq in blk.equations:
                    ck_equations.add(eq.eq_id)

    for scene in storyboard.scenes:
        if scene.scene_id in seen_scenes:
            _add(
                findings,
                "L01",
                "ERROR",
                f"Duplicate scene_id {scene.scene_id!r}.",
                scene_id=scene.scene_id,
            )
        seen_scenes.add(scene.scene_id)

        expected_ref = f"03_audio/{scene.scene_id}_audio_manifest.json"
        if scene.audio_manifest_ref != expected_ref:
            _add(
                findings,
                "L01",
                "ERROR",
                f"audio_manifest_ref must be {expected_ref!r}, got {scene.audio_manifest_ref!r}.",
                scene_id=scene.scene_id,
            )

        for beat in scene.beats:
            if beat.beat_id in seen_beats:
                _add(
                    findings,
                    "L01",
                    "ERROR",
                    f"Duplicate beat_id {beat.beat_id!r}.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
            seen_beats.add(beat.beat_id)

        if knowledge is not None:
            for blk_id in scene.source_grounding.blocks:
                if blk_id not in ck_blocks:
                    _add(
                        findings,
                        "L01",
                        "ERROR",
                        f"Dangling source_grounding.blocks reference {blk_id!r} "
                        "(not in chapter_knowledge.json).",
                        scene_id=scene.scene_id,
                    )
            for fig_id in scene.source_grounding.figures:
                if fig_id not in ck_figures:
                    _add(
                        findings,
                        "L01",
                        "ERROR",
                        f"Dangling source_grounding.figures reference {fig_id!r} "
                        "(not in chapter_knowledge.json).",
                        scene_id=scene.scene_id,
                    )
            for eq_id in scene.source_grounding.equations:
                if eq_id not in ck_equations:
                    _add(
                        findings,
                        "L01",
                        "ERROR",
                        f"Dangling source_grounding.equations reference {eq_id!r} "
                        "(not in chapter_knowledge.json).",
                        scene_id=scene.scene_id,
                    )

    # Validate silent omitted_topics[] references (always enforced, even on vertical slices)
    page_range = knowledge.source_provenance.printed_page_range if knowledge is not None else None
    for idx, item in enumerate(storyboard.omitted_topics):
        if knowledge is not None:
            for blk_id in item.source_blocks:
                if blk_id not in ck_blocks:
                    _add(
                        findings,
                        "L01",
                        "ERROR",
                        f"omitted_topics[{idx}] ({item.topic!r}) references dangling "
                        f"source_blocks entry {blk_id!r} (not in chapter_knowledge.json).",
                    )
            if page_range is not None:
                pg_lo, pg_hi = page_range
                for pg in item.source_pages:
                    if not (pg_lo <= pg <= pg_hi):
                        _add(
                            findings,
                            "L01",
                            "ERROR",
                            f"omitted_topics[{idx}] ({item.topic!r}) source_pages contains "
                            f"page {pg} outside chapter printed_page_range [{pg_lo}, {pg_hi}].",
                        )

    omitted_topic_count = len(storyboard.omitted_topics)
    block_coverage_ratio: float | None = None
    if knowledge is not None and ck_blocks:
        covered_blocks = {
            blk_id
            for scene in storyboard.scenes
            for blk_id in scene.source_grounding.blocks
            if blk_id in ck_blocks
        }
        block_coverage_ratio = len(covered_blocks) / len(ck_blocks)

    return block_coverage_ratio, omitted_topic_count


def _check_l02_pacing(
    storyboard: DirectorStoryboard,
    findings: list[LintFinding],
) -> tuple[int, float, float, float, float, float]:
    total_words = 0
    total_speech_s = 0.0
    total_silence_s = 0.0
    total_beats = 0
    short_hold_beats = 0
    ponder_count = 0

    for scene in storyboard.scenes:
        for beat in scene.beats:
            beat_words = count_spoken_words(beat.audio_track.spoken_text)
            speech_s = beat.audio_track.estimated_speech_sec
            hold_s = beat.audio_track.visual_hold_s

            total_words += beat_words
            total_speech_s += speech_s
            total_silence_s += hold_s
            total_beats += 1
            if hold_s <= 1.2:
                short_hold_beats += 1

            # Per-beat estimated_speech_sec WPM sanity cross-check (beats >= 15 words)
            if beat_words >= 15 and speech_s > 0.0:
                beat_wpm = beat_words / (speech_s / 60.0)
                if beat_wpm < 110.0 or beat_wpm > 240.0:
                    _add(
                        findings,
                        "L02",
                        "ERROR",
                        f"Beat estimated_speech_sec={speech_s:.2f}s for {beat_words} words "
                        f"implies {beat_wpm:.1f} WPM (outside hard bounds [110, 240]).",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )
                elif beat_wpm < 130.0 or beat_wpm > 210.0:
                    _add(
                        findings,
                        "L02",
                        "WARNING",
                        f"Beat estimated_speech_sec={speech_s:.2f}s for {beat_words} words "
                        f"implies {beat_wpm:.1f} WPM (outside target band [130, 210]).",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )

            if beat.audio_track.pause_and_ponder:
                ponder_count += 1
                if hold_s < 3.0:
                    _add(
                        findings,
                        "L02",
                        "ERROR",
                        f"pause_and_ponder=True requires visual_hold_s >= 3.0s "
                        f"(got {hold_s:.2f}s).",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )
            else:
                if hold_s > 3.0:
                    _add(
                        findings,
                        "L02",
                        "ERROR",
                        f"Non-ponder beat visual_hold_s={hold_s:.2f}s exceeds 3.0s hard cap; "
                        "trim hold or mark pause_and_ponder=True.",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )
                elif hold_s > 2.0:
                    _add(
                        findings,
                        "L02",
                        "WARNING",
                        f"Non-ponder beat visual_hold_s={hold_s:.2f}s exceeds 2.0s recommended "
                        "cap (use 0.6-1.2s routine, 1.5-2.0s visual reveals).",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )

    total_time_s = total_speech_s + total_silence_s
    overall_wpm = (total_words / (total_time_s / 60.0)) if total_time_s > 0 else 0.0
    active_wpm = (total_words / (total_speech_s / 60.0)) if total_speech_s > 0 else 0.0
    silence_ratio = (total_silence_s / total_time_s) if total_time_s > 0 else 0.0
    short_hold_beat_ratio = (short_hold_beats / total_beats) if total_beats > 0 else 0.0

    dense = storyboard.pacing_profile.dense_math_mode

    # Overall WPM: ERROR outside [150, 200] ([135, 200] dense), WARNING outside [165, 185] ([150, 180] dense)
    overall_lo_err = 135.0 if dense else 150.0
    overall_hi_err = 200.0
    overall_lo_warn = 150.0 if dense else 165.0
    overall_hi_warn = 180.0 if dense else 185.0
    if overall_wpm < overall_lo_err or overall_wpm > overall_hi_err:
        _add(
            findings,
            "L02",
            "ERROR",
            f"Overall WPM {overall_wpm:.1f} outside hard bounds "
            f"[{overall_lo_err:.0f}, {overall_hi_err:.0f}].",
        )
    elif overall_wpm < overall_lo_warn or overall_wpm > overall_hi_warn:
        _add(
            findings,
            "L02",
            "WARNING",
            f"Overall WPM {overall_wpm:.1f} outside 3b1b target band "
            f"[{overall_lo_warn:.0f}, {overall_hi_warn:.0f}].",
        )

    # Active WPM: ERROR outside [160, 225] ([145, 225] dense), WARNING outside [175, 205] ([160, 200] dense)
    active_lo_err = 145.0 if dense else 160.0
    active_hi_err = 225.0
    active_lo_warn = 160.0 if dense else 175.0
    active_hi_warn = 200.0 if dense else 205.0
    if active_wpm < active_lo_err or active_wpm > active_hi_err:
        _add(
            findings,
            "L02",
            "ERROR",
            f"Active WPM {active_wpm:.1f} outside hard bounds "
            f"[{active_lo_err:.0f}, {active_hi_err:.0f}].",
        )
    elif active_wpm < active_lo_warn or active_wpm > active_hi_warn:
        _add(
            findings,
            "L02",
            "WARNING",
            f"Active WPM {active_wpm:.1f} outside 3b1b target band "
            f"[{active_lo_warn:.0f}, {active_hi_warn:.0f}].",
        )

    # Silence ratio: ERROR outside [0.06, 0.20]; WARNING outside [0.08, 0.14] (or 0.16 dense math)
    upper_warn = 0.16 if dense else 0.14
    if silence_ratio < 0.06 or silence_ratio > 0.20:
        _add(
            findings,
            "L02",
            "ERROR",
            f"Silence ratio {silence_ratio:.3f} outside hard bounds [0.06, 0.20].",
        )
    elif silence_ratio < 0.08 or silence_ratio > upper_warn:
        _add(
            findings,
            "L02",
            "WARNING",
            f"Silence ratio {silence_ratio:.3f} outside target band [0.08, {upper_warn:.2f}].",
        )

    if not storyboard.is_vertical_slice and total_beats >= 4 and short_hold_beat_ratio < 0.50:
        _add(
            findings,
            "L02",
            "WARNING",
            f"Pause-tier variety too flat: only {short_hold_beat_ratio * 100:.1f}% of beats "
            f"({short_hold_beats}/{total_beats}) have visual_hold_s <= 1.2s (target >= 50%).",
        )

    if not storyboard.is_vertical_slice and ponder_count == 0:
        _add(
            findings,
            "L02",
            "WARNING",
            "Full lecture has 0 pause_and_ponder beats; add at least one >= 3.0s reflection pause.",
        )

    return total_words, overall_wpm, active_wpm, silence_ratio, short_hold_beat_ratio, total_time_s


def _check_l03_l04_text_hygiene(
    storyboard: DirectorStoryboard,
    total_words: int,
    total_time_s: float,
    findings: list[LintFinding],
) -> tuple[float, int, float, float]:
    contraction_count = 0
    vocal_tag_count = 0
    sentence_word_sum = 0
    sentence_count = 0
    total_questions = 0

    for scene in storyboard.scenes:
        for beat in scene.beats:
            spoken = beat.audio_track.spoken_text
            caption = beat.audio_track.caption_text

            # L03: <long pause> explicitly banned
            if _LONG_PAUSE_RE.search(spoken):
                _add(
                    findings,
                    "L03",
                    "ERROR",
                    "Banned <long pause> tag in spoken_text; use visual_hold_s / pause_and_ponder.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )

            vocal_tag_count += len(_VOCAL_TAG_STRIP_RE.findall(spoken))
            stripped = strip_spoken_tags(_LONG_PAUSE_RE.sub(" ", spoken))

            contraction_count += len(_CONTRACTION_RE.findall(stripped))
            total_questions += stripped.count("?")
            for sent in _SENTENCE_SPLIT_RE.split(stripped):
                s_words = len(_WORD_TOKEN_RE.findall(sent))
                if s_words > 0:
                    sentence_word_sum += s_words
                    sentence_count += 1

            # Remaining <...> tags (SSML, malformed anchor, non-allowlisted vocal tags)
            bad_tags = _ANY_ANGLE_TAG_RE.findall(stripped)
            if bad_tags:
                _add(
                    findings,
                    "L03",
                    "ERROR",
                    f"Non-allowlisted tag(s) in spoken_text: {', '.join(bad_tags)}.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
            elif "<" in stripped or ">" in stripped:
                _add(
                    findings,
                    "L03",
                    "ERROR",
                    "Stray angle bracket '<' or '>' in spoken_text breaks Gemini 3.8 tag parsing.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )

            if _LATEX_CMD_RE.search(stripped):
                match = _LATEX_CMD_RE.search(stripped)
                assert match is not None
                _add(
                    findings,
                    "L03",
                    "ERROR",
                    f"Raw LaTeX command {match.group(0)!r} found in spoken_text; verbalize it.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )

            if _RAW_MATH_SYNTAX_RE.search(stripped):
                match = _RAW_MATH_SYNTAX_RE.search(stripped)
                assert match is not None
                _add(
                    findings,
                    "L03",
                    "ERROR",
                    f"Raw math token {match.group(0)!r} found in spoken_text; use spoken English.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )

            if _UNICODE_MATH_RE.search(stripped):
                match = _UNICODE_MATH_RE.search(stripped)
                assert match is not None
                _add(
                    findings,
                    "L03",
                    "ERROR",
                    f"Raw Unicode math/Greek symbol {match.group(0)!r} found in spoken_text.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )

            if _LITERAL_SYNTAX_PROSE_RE.search(stripped):
                match = _LITERAL_SYNTAX_PROSE_RE.search(stripped)
                assert match is not None
                _add(
                    findings,
                    "L03",
                    "WARNING",
                    f"Literal syntax prose {match.group(0)!r} in spoken_text; narrate meaning.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )

            # Caption tag leak check
            caption_leaks = _CAPTION_LEAK_TAG_RE.findall(caption)
            if caption_leaks or "<anchor" in caption.lower():
                leaked = ", ".join(caption_leaks) if caption_leaks else "<anchor"
                _add(
                    findings,
                    "L03",
                    "ERROR",
                    f"Tag leak ({leaked}) inside caption_text; captions must be clean prose.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )

            # L04: Forbidden condescending language in spoken_text and caption_text
            for field_name, text_val in (("spoken_text", stripped), ("caption_text", caption)):
                for match in _FORBIDDEN_WORDS_RE.finditer(text_val):
                    _add(
                        findings,
                        "L04",
                        "ERROR",
                        f"Forbidden condescending phrase {match.group(0)!r} in {field_name}.",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )

    contractions_per_100w = (contraction_count / total_words * 100.0) if total_words > 0 else 0.0
    avg_sentence_words = (sentence_word_sum / sentence_count) if sentence_count > 0 else 0.0
    duration_min = (total_time_s / 60.0) if total_time_s > 0 else (total_words / 170.0)
    direct_questions_per_4min = (
        (total_questions / (duration_min / 4.0)) if duration_min > 0 else 0.0
    )

    # V2 Positive Spoken-Craft Checks (full lectures >= 1,000 spoken words)
    if not storyboard.is_vertical_slice and total_words >= 1000:
        if contractions_per_100w < 0.5:
            _add(
                findings,
                "L04",
                "WARNING",
                f"Spoken prose sounds overly formal: {contractions_per_100w:.2f} "
                "contractions/100 words (< 0.5 target; use natural contractions like "
                "it's, let's, don't).",
            )
        if vocal_tag_count == 0:
            _add(
                findings,
                "L03",
                "WARNING",
                "Full lecture has 0 allowlisted vocal tags (<short pause>, <breath>, <chuckle>); "
                "sprinkle organic micro-pauses for conversational prosody.",
            )
        elif (vocal_tag_count / total_words * 100.0) > 6.0:
            tags_per_100w = vocal_tag_count / total_words * 100.0
            _add(
                findings,
                "L03",
                "WARNING",
                f"Excessive vocal tag density: {tags_per_100w:.2f} tags/100 words "
                "(> 6.0 cap; keep micro-pauses organic).",
            )
        if avg_sentence_words > 19.0:
            _add(
                findings,
                "L04",
                "WARNING",
                f"Average spoken sentence length is {avg_sentence_words:.1f} words "
                "(> 19.0 target); break long academic sentences into crisp conversational clauses.",
            )
        if direct_questions_per_4min < 1.0:
            _add(
                findings,
                "L04",
                "WARNING",
                f"Low listener-engagement cadence: {direct_questions_per_4min:.2f} direct '?' "
                "questions per 4 min (< 1.0 target; invite the learner with periodic questions).",
            )

    return contractions_per_100w, vocal_tag_count, avg_sentence_words, direct_questions_per_4min


def _check_l05_terms_and_opening(
    storyboard: DirectorStoryboard,
    total_words: int,
    findings: list[LintFinding],
) -> float:
    total_new_terms = sum(len(scene.new_technical_terms) for scene in storyboard.scenes)
    words_per_new_term = (
        total_words / total_new_terms if total_new_terms > 0 else float(total_words)
    )

    if total_new_terms > 0:
        if words_per_new_term < 130.0:
            _add(
                findings,
                "L05",
                "ERROR",
                f"Term budget too dense: {words_per_new_term:.1f} words/new term (< 130 hard floor; "
                f"{total_words} words / {total_new_terms} terms).",
            )
        elif words_per_new_term < 150.0:
            _add(
                findings,
                "L05",
                "WARNING",
                f"Term budget tight: {words_per_new_term:.1f} words/new term (< 150 target).",
            )

    cumulative_words = 0
    opening_early_terms: list[str] = []
    last_opening_scene_id: str | None = None
    for scene in storyboard.scenes:
        if scene.act in OPENING_ACTS and cumulative_words < 150 and scene.new_technical_terms:
            opening_early_terms.extend(scene.new_technical_terms)
            last_opening_scene_id = scene.scene_id
        for beat in scene.beats:
            cumulative_words += count_spoken_words(beat.audio_track.spoken_text)

    if len(opening_early_terms) > 2:
        _add(
            findings,
            "L05",
            "ERROR",
            f"Opening acts introduce {len(opening_early_terms)} technical terms "
            f"{opening_early_terms} within the first 150 spoken words (max 2 plain-English "
            "framing terms allowed).",
            scene_id=last_opening_scene_id,
        )

    return words_per_new_term


def _check_l06_act_inversion(
    storyboard: DirectorStoryboard,
    findings: list[LintFinding],
) -> float | None:
    act_rank = {name: idx for idx, name in enumerate(ACT_ORDER)}
    total_est = sum(s.estimated_duration_sec for s in storyboard.scenes)

    prev_rank = -1
    prev_act: str | None = None
    seen_acts: set[str] = set()
    runtime_before_formalism = 0.0
    first_formalism_scene = None
    first_formalism_pct: float | None = None

    for scene in storyboard.scenes:
        seen_acts.add(scene.act)
        curr_rank = act_rank[scene.act]
        if curr_rank < prev_rank:
            _add(
                findings,
                "L06",
                "ERROR",
                f"Out-of-order act progression: {scene.act!r} follows {prev_act!r}.",
                scene_id=scene.scene_id,
            )
        prev_rank = curr_rank
        prev_act = scene.act

        if scene.act in OPENING_ACTS:
            if scene.introduces_formalism:
                _add(
                    findings,
                    "L06",
                    "ERROR",
                    f"{scene.act} scene must have introduces_formalism=False.",
                    scene_id=scene.scene_id,
                )
            for beat in scene.beats:
                if beat.visual_track.display_latex:
                    _add(
                        findings,
                        "L06",
                        "ERROR",
                        f"{scene.act} beat must have zero display_latex equations.",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )

        if first_formalism_scene is None:
            if scene.introduces_formalism:
                first_formalism_scene = scene
                first_formalism_pct = runtime_before_formalism / total_est if total_est > 0 else 0.0
            else:
                runtime_before_formalism += scene.estimated_duration_sec

    if first_formalism_scene is not None and first_formalism_pct is not None:
        if storyboard.is_vertical_slice:
            if first_formalism_scene.scene_index < 2:
                _add(
                    findings,
                    "L06",
                    "ERROR",
                    "Vertical slice introduces formalism before scene_index 2.",
                    scene_id=first_formalism_scene.scene_id,
                )
        elif first_formalism_pct < 0.30:
            _add(
                findings,
                "L06",
                "ERROR",
                f"Formalism arrives too early at {first_formalism_pct * 100:.1f}% of runtime "
                "(must be >= 30.0% in full lecture).",
                scene_id=first_formalism_scene.scene_id,
            )

    if not storyboard.is_vertical_slice:
        missing_acts = sorted(_REQUIRED_POST_OPENING_ACTS - seen_acts)
        if not (seen_acts & OPENING_ACTS):
            missing_acts.insert(0, "act0_stage_setting|act1_hook")
        if missing_acts:
            _add(
                findings,
                "L06",
                "ERROR",
                f"Full lecture missing required acts: {', '.join(missing_acts)}.",
            )

    return first_formalism_pct


def _check_l07_chunks(
    storyboard: DirectorStoryboard,
    findings: list[LintFinding],
) -> int:
    global_chunks: dict[str, str] = {}
    total_distinct_chunks = 0

    for scene in storyboard.scenes:
        # Check contiguity within scene and collect beats per chunk
        seen_in_scene: set[str] = set()
        chunk_beats: dict[str, list[Any]] = {}
        prev_cid: str | None = None

        for beat in scene.beats:
            cid = beat.tts_chunk_id
            if cid != prev_cid and cid in seen_in_scene:
                _add(
                    findings,
                    "L07",
                    "ERROR",
                    f"tts_chunk_id {cid!r} is non-contiguous within scene {scene.scene_id!r}.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
            if cid in global_chunks and global_chunks[cid] != scene.scene_id:
                _add(
                    findings,
                    "L07",
                    "ERROR",
                    f"tts_chunk_id {cid!r} reused across scenes "
                    f"{global_chunks[cid]!r} and {scene.scene_id!r}.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
            global_chunks[cid] = scene.scene_id
            seen_in_scene.add(cid)
            chunk_beats.setdefault(cid, []).append(beat)
            prev_cid = cid

        total_distinct_chunks += len(chunk_beats)
        is_sole_chunk = len(chunk_beats) == 1

        for cid, beats in chunk_beats.items():
            styles = {b.audio_track.style_cue for b in beats}
            if len(styles) > 1:
                _add(
                    findings,
                    "L07",
                    "ERROR",
                    f"tts_chunk_id {cid!r} mixes multiple style_cue values: {sorted(styles)}.",
                    scene_id=scene.scene_id,
                    beat_id=beats[0].beat_id,
                )

            w_chunk = sum(count_spoken_words(b.audio_track.spoken_text) for b in beats)
            allow_short_sole = (
                is_sole_chunk and scene.estimated_duration_sec <= 20.0 and w_chunk >= 20
            )
            if w_chunk > 175:
                _add(
                    findings,
                    "L07",
                    "ERROR",
                    f"Chunk {cid!r} has {w_chunk} words (> 175 hard cap; risks timbre drift).",
                    scene_id=scene.scene_id,
                    beat_id=beats[0].beat_id,
                )
            elif w_chunk < 45 and not allow_short_sole:
                _add(
                    findings,
                    "L07",
                    "ERROR",
                    f"Chunk {cid!r} has {w_chunk} words (< 45 minimum; merge beats into Goldilocks "
                    "75-150w chunk).",
                    scene_id=scene.scene_id,
                    beat_id=beats[0].beat_id,
                )
            elif w_chunk < 75 or w_chunk > 150:
                _add(
                    findings,
                    "L07",
                    "WARNING",
                    f"Chunk {cid!r} has {w_chunk} words (outside Goldilocks target [75, 150]).",
                    scene_id=scene.scene_id,
                    beat_id=beats[0].beat_id,
                )

            if len(beats) == 1 and w_chunk > 95:
                _add(
                    findings,
                    "L07",
                    "WARNING",
                    f"Chunk {cid!r} is a monolithic single beat ({w_chunk} words > 95); "
                    "split into 2-4 rhythmic beats sharing one tts_chunk_id.",
                    scene_id=scene.scene_id,
                    beat_id=beats[0].beat_id,
                )

            # Closing `?` guard (Gemini 3.8 invented-reply glitch #215217)
            last_beat = beats[-1]
            clean_tail = strip_spoken_tags(last_beat.audio_track.spoken_text).rstrip()
            if clean_tail.endswith("?") and last_beat.audio_track.visual_hold_s < 1.5:
                _add(
                    findings,
                    "L07",
                    "WARNING",
                    f"Chunk {cid!r} ends with '?' and visual_hold_s="
                    f"{last_beat.audio_track.visual_hold_s:.2f}s (< 1.5s recommended guard).",
                    scene_id=scene.scene_id,
                    beat_id=last_beat.beat_id,
                )

    if total_distinct_chunks > 90:
        _add(
            findings,
            "L07",
            "ERROR",
            f"Total distinct TTS chunks ({total_distinct_chunks}) exceeds 90-chunk safety ceiling "
            "(Gemini Tier-1 100 RPD cap).",
        )
    elif total_distinct_chunks > 65:
        _add(
            findings,
            "L07",
            "WARNING",
            f"Total distinct TTS chunks ({total_distinct_chunks}) > 65; consider --mode batch.",
        )

    return total_distinct_chunks


def _check_l08_anchors_and_assets(
    storyboard: DirectorStoryboard,
    findings: list[LintFinding],
) -> None:
    for scene in storyboard.scenes:
        assets_by_id: dict[str, Any] = {}
        for asset in scene.assets:
            if asset.asset_id in assets_by_id:
                _add(
                    findings,
                    "L08",
                    "ERROR",
                    f"Duplicate asset_id {asset.asset_id!r} in scene {scene.scene_id!r}.",
                    scene_id=scene.scene_id,
                )
            assets_by_id[asset.asset_id] = asset

        all_scene_asset_targets: set[str] = set()
        for asset in scene.assets:
            all_scene_asset_targets.update(asset.expected_anchors)
            all_scene_asset_targets.update(asset.expected_routes)

        seen_scene_anchors: set[str] = set()

        for beat in scene.beats:
            raw_audio_anchors = ANCHOR_TAG_RE.findall(beat.audio_track.spoken_text)
            audio_anchors: set[str] = set()
            for anchor_id in raw_audio_anchors:
                if anchor_id in seen_scene_anchors:
                    _add(
                        findings,
                        "L08",
                        "ERROR",
                        f"Duplicate <anchor id={anchor_id!r}/> within scene {scene.scene_id!r}.",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )
                seen_scene_anchors.add(anchor_id)
                audio_anchors.add(anchor_id)

            visual_anchors: set[str] = set()
            for ref in beat.visual_track.asset_refs:
                if ref not in assets_by_id:
                    _add(
                        findings,
                        "L08",
                        "ERROR",
                        f"visual_track.asset_refs references unknown asset_id {ref!r}.",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )

            for ev in beat.visual_track.visual_events:
                if ev.trigger.startswith("anchor:"):
                    visual_anchors.add(ev.trigger.removeprefix("anchor:"))
                if ev.target_asset is not None and ev.target_asset not in assets_by_id:
                    _add(
                        findings,
                        "L08",
                        "ERROR",
                        f"visual_event.target_asset references unknown asset_id "
                        f"{ev.target_asset!r}.",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )
                if ev.target_anchor is not None:
                    if ev.target_asset is not None and ev.target_asset in assets_by_id:
                        asset = assets_by_id[ev.target_asset]
                        valid_targets = set(asset.expected_anchors) | set(asset.expected_routes)
                        if ev.target_anchor not in valid_targets:
                            _add(
                                findings,
                                "L08",
                                "ERROR",
                                f"visual_event.target_anchor {ev.target_anchor!r} not in asset "
                                f"{ev.target_asset!r} expected_anchors/expected_routes.",
                                scene_id=scene.scene_id,
                                beat_id=beat.beat_id,
                            )
                    elif (
                        ev.target_asset is None and ev.target_anchor not in all_scene_asset_targets
                    ):
                        _add(
                            findings,
                            "L08",
                            "ERROR",
                            f"visual_event.target_anchor {ev.target_anchor!r} not found in any "
                            f"asset of scene {scene.scene_id!r}.",
                            scene_id=scene.scene_id,
                            beat_id=beat.beat_id,
                        )

            for dangling in sorted(visual_anchors - audio_anchors):
                _add(
                    findings,
                    "L08",
                    "ERROR",
                    f"Dangling visual_event trigger 'anchor:{dangling}' has no matching "
                    f"<anchor id={dangling!r}/> in spoken_text.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
            for unused in sorted(audio_anchors - visual_anchors):
                _add(
                    findings,
                    "L08",
                    "ERROR",
                    f"Unused <anchor id={unused!r}/> in spoken_text has no matching "
                    f"visual_event trigger 'anchor:{unused}'.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )


def _check_l09_visual_and_copyright(
    storyboard: DirectorStoryboard,
    knowledge: ChapterKnowledge | None,
    figure_policy: str,
    findings: list[LintFinding],
    *,
    theme_id: str = DEFAULT_THEME_ID,
) -> tuple[float, int, int]:
    theme_palette = canonical_theme_palette(theme_id)  # type: ignore[arg-type]
    banned_hexes = BANNED_OBSIDIAN_HEXES | BANNED_OBSIDIAN_ACCENT_HEXES

    for sym, entry in storyboard.symbol_palette.items():
        hex_upper = entry.hex.upper()
        meaning_low = str(entry.meaning).lower()
        for preset in REMOVED_LEGACY_PRESETS:
            if preset in meaning_low:
                _add(
                    findings,
                    "L09",
                    "ERROR",
                    f"symbol_palette[{sym!r}] references permanently removed legacy preset {preset!r}.",
                )
        if hex_upper in banned_hexes:
            canonical_hint = theme_palette.get(entry.color_name, "active theme palette")
            _add(
                findings,
                "L09",
                "ERROR",
                f"symbol_palette[{sym!r}] uses banned legacy dark-void/neon hex {entry.hex}; "
                f"align with active V6 theme {theme_id!r} ({entry.color_name}={canonical_hint}).",
            )
            continue
        canonical_hex = theme_palette.get(entry.color_name)
        if canonical_hex and hex_upper != canonical_hex.upper():
            _add(
                findings,
                "L09",
                "WARNING",
                f"symbol_palette[{sym!r}] hex {entry.hex} differs from theme {theme_id!r} "
                f"canonical {entry.color_name} ({canonical_hex}).",
            )

    figures_by_id = {fig.fig_id: fig for fig in knowledge.figures} if knowledge is not None else {}

    total_est_sec = 0.0
    card_est_sec = 0.0
    cur_card_run = 0
    max_consecutive_card_scenes = 0
    max_html_card_words = 0

    for scene in storyboard.scenes:
        total_est_sec += scene.estimated_duration_sec
        if scene.visual_modality == "manim_card":
            card_est_sec += scene.estimated_duration_sec
            cur_card_run += 1
            max_consecutive_card_scenes = max(max_consecutive_card_scenes, cur_card_run)
        else:
            cur_card_run = 0

        if len(scene.active_palette_keys) > 4:
            _add(
                findings,
                "L09",
                "ERROR",
                f"Scene uses {len(scene.active_palette_keys)} active palette keys (> 4 cap).",
                scene_id=scene.scene_id,
            )
        for key in scene.active_palette_keys:
            if key not in storyboard.symbol_palette:
                _add(
                    findings,
                    "L09",
                    "ERROR",
                    f"active_palette_keys entry {key!r} is missing from symbol_palette.",
                    scene_id=scene.scene_id,
                )

        # Reject banned legacy dark-void/neon hexes or removed preset strings in scene asset specs
        for asset in scene.assets:
            spec_blob = json.dumps(asset.spec, ensure_ascii=False)
            spec_low = spec_blob.lower()
            for preset in REMOVED_LEGACY_PRESETS:
                if preset in spec_low:
                    _add(
                        findings,
                        "L09",
                        "ERROR",
                        f"Asset {asset.asset_id!r} spec references permanently removed legacy preset {preset!r}.",
                        scene_id=scene.scene_id,
                    )
            seen_banned_spec_hexes: set[str] = set()
            for hm in _L09_HEX_COLOR_RE.finditer(spec_blob):
                h_up = hm.group(0).upper()
                if h_up in banned_hexes and h_up not in seen_banned_spec_hexes:
                    seen_banned_spec_hexes.add(h_up)
                    _add(
                        findings,
                        "L09",
                        "ERROR",
                        f"Asset {asset.asset_id!r} spec contains banned legacy dark-void/neon hex {h_up}; "
                        f"use active V6 theme {theme_id!r} tokens.",
                        scene_id=scene.scene_id,
                    )

        if figure_policy == "redraw_first" and scene.visual_modality == "manim_figure_overlay":
            copyrighted_figs = [
                fig_id
                for fig_id in scene.source_grounding.figures
                if fig_id not in figures_by_id
                or figures_by_id[fig_id].copyright_source_asset
                or figures_by_id[fig_id].figure_policy == "redraw_first"
            ]
            if copyrighted_figs or not scene.source_grounding.figures:
                detail = (
                    f"copyrighted figure(s) {copyrighted_figs}"
                    if copyrighted_figs
                    else "source figure"
                )
                _add(
                    findings,
                    "L09",
                    "ERROR",
                    f"visual_modality='manim_figure_overlay' blocked under "
                    f"figure_policy='redraw_first' for {detail}; reconstruct in Manim/D2/HTML/Mpl.",
                    scene_id=scene.scene_id,
                )

        # V2 Anti-Slide-Deck Checks 1 & 2: html_card word cap & two-tier speech-vs-card overlap
        for asset in scene.assets:
            if asset.producer != "html_card":
                continue
            card_text = _extract_html_card_text(asset.spec)
            card_words = len(_WORD_TOKEN_RE.findall(card_text))
            max_html_card_words = max(max_html_card_words, card_words)

            if card_words > 100:
                _add(
                    findings,
                    "L09",
                    "ERROR",
                    f"HTML card {asset.asset_id!r} has {card_words} rendered words "
                    "(> 100 hard cap; trim to <= 75w scannable shorthand).",
                    scene_id=scene.scene_id,
                )
            elif card_words > 75:
                _add(
                    findings,
                    "L09",
                    "WARNING",
                    f"HTML card {asset.asset_id!r} has {card_words} rendered words "
                    "(> 75 recommended cap; keep cards concise visual shorthand).",
                    scene_id=scene.scene_id,
                )

            card_content = _content_tokens(card_text)
            if len(card_content) >= 12:
                ref_beats = [
                    b for b in scene.beats if asset.asset_id in b.visual_track.asset_refs
                ] or list(scene.beats)
                spoken_blob = " ".join(
                    strip_spoken_tags(b.audio_track.spoken_text) for b in ref_beats
                )
                spoken_content = _content_tokens(spoken_blob)
                overlap = len(card_content & spoken_content) / len(card_content)
                overlap_cap = 0.45 if card_words > 65 else 0.65
                if overlap > overlap_cap:
                    tier_label = "dense (> 65w)" if card_words > 65 else "slim (<= 65w)"
                    _add(
                        findings,
                        "L09",
                        "WARNING",
                        f"HTML card {asset.asset_id!r} ({card_words}w, {tier_label}) has "
                        f"{overlap * 100:.0f}% content-word overlap with referencing speech "
                        f"(> {overlap_cap * 100:.0f}% cap; avoid reading slide cards verbatim).",
                        scene_id=scene.scene_id,
                    )

        asset_ids = {a.asset_id for a in scene.assets}
        for beat in scene.beats:
            vt = beat.visual_track
            if vt.layout_zones.bottom_caption_safe_zone != "RESERVED_EMPTY":
                _add(
                    findings,
                    "L09",
                    "ERROR",
                    "bottom_caption_safe_zone must be 'RESERVED_EMPTY'.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
            if vt.on_screen_text_max_words > 25:
                _add(
                    findings,
                    "L09",
                    "ERROR",
                    f"on_screen_text_max_words={vt.on_screen_text_max_words} exceeds 25-word cap.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
            if vt.active_equation_lines > 3:
                _add(
                    findings,
                    "L09",
                    "ERROR",
                    f"active_equation_lines={vt.active_equation_lines} exceeds 3-line cap.",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )

            # Redundancy check: > 70% Jaccard overlap between non-data layout text & spoken_text
            zone_texts = [
                z
                for z in (
                    vt.layout_zones.top_header,
                    vt.layout_zones.main_stage,
                    vt.layout_zones.left_zone,
                    vt.layout_zones.right_zone,
                )
                if z and z.strip() not in asset_ids
            ]
            if zone_texts:
                layout_tokens = _tokenize_lower(" ".join(zone_texts))
                spoken_tokens = _tokenize_lower(strip_spoken_tags(beat.audio_track.spoken_text))
                if len(layout_tokens) >= 5 and spoken_tokens:
                    jaccard = len(layout_tokens & spoken_tokens) / len(
                        layout_tokens | spoken_tokens
                    )
                    if jaccard > 0.70:
                        _add(
                            findings,
                            "L09",
                            "WARNING",
                            f"Redundant on-screen layout prose ({jaccard * 100:.0f}% Jaccard "
                            "overlap with spoken_text > 70%); tighten visual text.",
                            scene_id=scene.scene_id,
                            beat_id=beat.beat_id,
                        )

    manim_card_runtime_ratio = (card_est_sec / total_est_sec) if total_est_sec > 0 else 0.0

    # V2 Anti-Slide-Deck Check 3: manim_card runtime share (full lectures with >= 3 scenes)
    if not storyboard.is_vertical_slice and len(storyboard.scenes) >= 3:
        if manim_card_runtime_ratio > 0.55:
            _add(
                findings,
                "L09",
                "ERROR",
                f"manim_card scenes account for {manim_card_runtime_ratio * 100:.1f}% of runtime "
                "(> 55% hard cap; convert card scenes to native Manim/diagram/chart visuals).",
            )
        elif manim_card_runtime_ratio > 0.40:
            _add(
                findings,
                "L09",
                "WARNING",
                f"manim_card scenes account for {manim_card_runtime_ratio * 100:.1f}% of runtime "
                "(> 40% recommended cap; keep majority of lecture in native Manim/diagrams/charts).",
            )

    # V2 Anti-Slide-Deck Check 4: consecutive manim_card scenes cap (> 2 is ERROR)
    if max_consecutive_card_scenes > 2:
        _add(
            findings,
            "L09",
            "ERROR",
            f"{max_consecutive_card_scenes} consecutive manim_card scenes exceed the "
            "maximum of 2; interleave native Manim, diagrams, or charts.",
        )

    return manim_card_runtime_ratio, max_consecutive_card_scenes, max_html_card_words


def _check_l10_math_dry_run(
    storyboard: DirectorStoryboard,
    math_engine: str,
    findings: list[LintFinding],
) -> None:
    if math_engine != "typst":
        return

    for scene in storyboard.scenes:
        for beat in scene.beats:
            for idx, eq_ref in enumerate(beat.visual_track.display_latex):
                ok, detail = verify_math_expr(eq_ref.latex)
                if not ok:
                    label = eq_ref.eq_id or f"display_latex[{idx}]"
                    _add(
                        findings,
                        "L10",
                        "ERROR",
                        f"Equation {label} ({eq_ref.latex!r}) failed TeX-free Typst dry-run: "
                        f"{detail}",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )


def _extract_visible_motion_spec_texts(spec: dict[str, Any]) -> str:
    """Extract user-visible strings from ``html_motion`` / ``web_scene_spec`` (excl. internal IDs)."""
    parts: list[str] = []
    for key in (
        "title",
        "act_label",
        "subtitle",
        "eyebrow",
        "badge",
        "caption",
        "before_badge",
        "after_badge",
        "before_text",
        "after_text",
        "outro_label",
        "horizon_label",
        "target_label",
        "disclosure_label",
    ):
        val = spec.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val.strip())
    hunks = spec.get("hunks")
    if isinstance(hunks, list):
        for hunk in hunks:
            if isinstance(hunk, dict):
                for key in ("section_title", "before", "after"):
                    val = hunk.get(key)
                    if isinstance(val, str) and val.strip():
                        parts.append(val.strip())
    # World-map districts / pins (domain labels & stage tags ONLY — never internal chapter_id)
    for container_key in ("districts", "pins"):
        container = spec.get(container_key)
        entries = (
            list(container.values())
            if isinstance(container, dict)
            else (container if isinstance(container, list) else [])
        )
        for item in entries:
            if isinstance(item, dict):
                for key in ("label", "stage_tag", "subtitle", "caption", "title"):
                    val = item.get(key)
                    if isinstance(val, str) and val.strip():
                        parts.append(val.strip())
    return " ".join(parts)


def _extract_asset_l11_texts(asset: Any) -> tuple[str, str | None]:
    """Extract ``(body_text, source_citation_or_none)`` from an ``AssetSpec`` for L11 scanning."""
    spec = asset.spec
    raw_cit = spec.get("source_citation")
    citation = str(raw_cit).strip() if isinstance(raw_cit, str) and raw_cit.strip() else None

    if asset.producer == "html_card":
        return _extract_html_card_text(spec), citation
    if asset.producer == "d2_diagram":
        return str(spec.get("d2_source") or ""), citation
    if asset.producer == "mpl_chart":
        parts: list[str] = []
        for key in ("title", "xlabel", "ylabel"):
            val = spec.get(key)
            if isinstance(val, str) and val.strip():
                parts.append(val.strip())
        panels = spec.get("panels")
        if isinstance(panels, list):
            for panel in panels:
                if isinstance(panel, dict):
                    for key in ("title", "xlabel", "ylabel"):
                        val = panel.get(key)
                        if isinstance(val, str) and val.strip():
                            parts.append(val.strip())
        return " ".join(parts), citation
    if asset.producer == "html_motion":
        return _extract_visible_motion_spec_texts(spec), citation
    if asset.producer in ("editorial_plate", "icon_emblem"):
        # Scan ONLY user-visible fallback_card text (never spec["prompt"] / layer descriptions).
        parts = []
        fallback_card = spec.get("fallback_card")
        if isinstance(fallback_card, dict):
            for key in ("title", "subtitle"):
                val = fallback_card.get(key)
                if isinstance(val, str) and val.strip():
                    parts.append(val.strip())
        return " ".join(parts), citation
    return "", citation


def _scan_l11_pattern(
    findings: list[LintFinding],
    pattern: re.Pattern[str],
    text: str,
    *,
    sub_rule: str,
    severity: Literal["ERROR", "WARNING"],
    surface: str,
    detail: str,
    scene_id: str | None = None,
    beat_id: str | None = None,
) -> None:
    if not text:
        return
    for match in pattern.finditer(text):
        _add(
            findings,
            "L11",
            severity,
            f"[{sub_rule}] {detail} {match.group(0)!r} in {surface}.",
            scene_id=scene_id,
            beat_id=beat_id,
        )


def _check_l11_standalone_self_containment(
    storyboard: DirectorStoryboard,
    findings: list[LintFinding],
) -> int:
    """Enforce V3/V5 Rule L11 (`L11a`-`L11g`) Standalone YouTube Self-Containment Gate.

    Explicitly permits domain-framed Story World map visuals/outros (e.g. lighting up an
    "Automated Judges" district tower or posing a domain-level curiosity bridge) while
    strictly banning "Chapter N", "next chapter", "next video", "see the book", and
    "Further Reading".
    """
    before = len(findings)

    def _scan_title_or_card_body(
        text: str,
        *,
        surface: str,
        scene_id: str | None = None,
        beat_id: str | None = None,
        check_l11f: bool = True,
    ) -> None:
        _scan_l11_pattern(
            findings,
            _L11_HANDOUT_SHEET_RE,
            text,
            sub_rule="L11a",
            severity="ERROR",
            surface=surface,
            detail="Banned handout/sheet mention",
            scene_id=scene_id,
            beat_id=beat_id,
        )
        _scan_l11_pattern(
            findings,
            _L11_PAGE_REF_RE,
            text,
            sub_rule="L11b",
            severity="ERROR",
            surface=surface,
            detail="Page-number homework/reference leak",
            scene_id=scene_id,
            beat_id=beat_id,
        )
        _scan_l11_pattern(
            findings,
            _L11_BOOK_PUNT_RE,
            text,
            sub_rule="L11b",
            severity="ERROR",
            surface=surface,
            detail="Book-buddy / further-reading plug",
            scene_id=scene_id,
            beat_id=beat_id,
        )
        _scan_l11_pattern(
            findings,
            _L11_CHAPTER_FRAMING_RE,
            text,
            sub_rule="L11c",
            severity="ERROR",
            surface=surface,
            detail="Chapter-index / sequel-video framing leak",
            scene_id=scene_id,
            beat_id=beat_id,
        )
        _scan_l11_pattern(
            findings,
            _L11_FIG_TABLE_RE,
            text,
            sub_rule="L11d",
            severity="ERROR",
            surface=surface,
            detail="Book-internal figure/table/section numbering leak",
            scene_id=scene_id,
            beat_id=beat_id,
        )
        _scan_l11_pattern(
            findings,
            _L11_VISUAL_BANNER_RE,
            text,
            sub_rule="L11e",
            severity="ERROR",
            surface=surface,
            detail="Visual banner/header/badge leak",
            scene_id=scene_id,
            beat_id=beat_id,
        )
        if check_l11f:
            _scan_l11_pattern(
                findings,
                _L11_INTERNAL_ID_RE,
                text,
                sub_rule="L11f",
                severity="WARNING",
                surface=surface,
                detail="Unexplained book-internal example/trace ID",
                scene_id=scene_id,
                beat_id=beat_id,
            )

    # Global surface: storyboard.title
    _scan_title_or_card_body(storyboard.title, surface="storyboard.title")

    for scene in storyboard.scenes:
        asset_ids = {a.asset_id for a in scene.assets}

        # Scene title & YouTube chapter marker label
        for field_name, text_val in (
            ("scene.title", scene.title),
            ("scene.chapter_marker_label", scene.chapter_marker_label),
        ):
            _scan_title_or_card_body(text_val, surface=field_name, scene_id=scene.scene_id)

        # Optional V5 WebScene spec visible labels (e.g. world_map_flyin districts/pins)
        if isinstance(scene.web_scene_spec, dict):
            web_spec_text = _extract_visible_motion_spec_texts(scene.web_scene_spec)
            if web_spec_text:
                _scan_title_or_card_body(
                    web_spec_text,
                    surface="scene.web_scene_spec",
                    scene_id=scene.scene_id,
                    check_l11f=False,
                )

        # Scene assets (html_card, d2_diagram, mpl_chart, html_motion)
        for asset in scene.assets:
            body_text, citation = _extract_asset_l11_texts(asset)
            if citation:
                # L11a bans study/cheat sheets everywhere, including muted source_citation
                _scan_l11_pattern(
                    findings,
                    _L11_HANDOUT_SHEET_RE,
                    citation,
                    sub_rule="L11a",
                    severity="ERROR",
                    surface=f"asset[{asset.asset_id!r}].spec.source_citation",
                    detail="Banned handout/sheet mention",
                    scene_id=scene.scene_id,
                )

            asset_surface = f"asset[{asset.asset_id!r}].spec"
            if asset.producer == "html_card":
                _scan_title_or_card_body(body_text, surface=asset_surface, scene_id=scene.scene_id)
            elif asset.producer in ("html_motion", "editorial_plate", "icon_emblem"):
                _scan_title_or_card_body(
                    body_text,
                    surface=asset_surface,
                    scene_id=scene.scene_id,
                    check_l11f=False,
                )
            elif asset.producer in ("d2_diagram", "mpl_chart"):
                _scan_l11_pattern(
                    findings,
                    _L11_HANDOUT_SHEET_RE,
                    body_text,
                    sub_rule="L11a",
                    severity="ERROR",
                    surface=asset_surface,
                    detail="Banned handout/sheet mention",
                    scene_id=scene.scene_id,
                )
                _scan_l11_pattern(
                    findings,
                    _L11_PAGE_REF_RE,
                    body_text,
                    sub_rule="L11b",
                    severity="ERROR",
                    surface=asset_surface,
                    detail="Page-number homework/reference leak",
                    scene_id=scene.scene_id,
                )
                _scan_l11_pattern(
                    findings,
                    _L11_CHAPTER_FRAMING_RE,
                    body_text,
                    sub_rule="L11c",
                    severity="ERROR",
                    surface=asset_surface,
                    detail="Chapter-index framing leak",
                    scene_id=scene.scene_id,
                )
                _scan_l11_pattern(
                    findings,
                    _L11_FIG_TABLE_RE,
                    body_text,
                    sub_rule="L11d",
                    severity="ERROR",
                    surface=asset_surface,
                    detail="Book-internal figure/table/section numbering leak",
                    scene_id=scene.scene_id,
                )
                _scan_l11_pattern(
                    findings,
                    _L11_VISUAL_BANNER_RE,
                    body_text,
                    sub_rule="L11e",
                    severity="ERROR",
                    surface=asset_surface,
                    detail="Visual banner/header/badge leak",
                    scene_id=scene.scene_id,
                )

        # Scene beats: spoken_text, caption_text & layout_zones
        for beat in scene.beats:
            spoken_clean = strip_spoken_tags(beat.audio_track.spoken_text)
            caption = beat.audio_track.caption_text

            for field_name, text_val in (("spoken_text", spoken_clean), ("caption_text", caption)):
                _scan_l11_pattern(
                    findings,
                    _L11_HANDOUT_SHEET_RE,
                    text_val,
                    sub_rule="L11a",
                    severity="ERROR",
                    surface=field_name,
                    detail="Banned handout/sheet mention",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
                _scan_l11_pattern(
                    findings,
                    _L11_PAGE_REF_RE,
                    text_val,
                    sub_rule="L11b",
                    severity="ERROR",
                    surface=field_name,
                    detail="Page-number homework/reference leak",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
                _scan_l11_pattern(
                    findings,
                    _L11_BOOK_PUNT_RE,
                    text_val,
                    sub_rule="L11b",
                    severity="ERROR",
                    surface=field_name,
                    detail="Book-buddy / further-reading plug",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
                _scan_l11_pattern(
                    findings,
                    _L11_CHAPTER_FRAMING_RE,
                    text_val,
                    sub_rule="L11c",
                    severity="ERROR",
                    surface=field_name,
                    detail="Chapter-index framing leak",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
                _scan_l11_pattern(
                    findings,
                    _L11_FIG_TABLE_RE,
                    text_val,
                    sub_rule="L11d",
                    severity="ERROR",
                    surface=field_name,
                    detail="Book-internal figure/table/section numbering leak",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )
                _scan_l11_pattern(
                    findings,
                    _L11_INTERNAL_ID_RE,
                    text_val,
                    sub_rule="L11f",
                    severity="WARNING",
                    surface=field_name,
                    detail="Unexplained book-internal example/trace ID",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )

            lz = beat.visual_track.layout_zones
            for z_name, z_val in (
                ("layout_zones.top_header", lz.top_header),
                ("layout_zones.main_stage", lz.main_stage),
                ("layout_zones.left_zone", lz.left_zone),
                ("layout_zones.right_zone", lz.right_zone),
            ):
                if not z_val:
                    continue
                if z_val.strip() in asset_ids:
                    _scan_l11_pattern(
                        findings,
                        _L11_HANDOUT_SHEET_RE,
                        z_val,
                        sub_rule="L11a",
                        severity="ERROR",
                        surface=z_name,
                        detail="Banned handout/sheet mention",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )
                    continue
                _scan_title_or_card_body(
                    z_val,
                    surface=z_name,
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                    check_l11f=(z_name == "layout_zones.top_header"),
                )

        # L11g: Unclosed sibling crowding guard
        n_terms = len(scene.new_technical_terms)
        if n_terms >= 3:
            scene_words = sum(
                count_spoken_words(beat.audio_track.spoken_text) for beat in scene.beats
            )
            words_per_term = scene_words / n_terms
            sec_per_term = scene.estimated_duration_sec / n_terms
            if words_per_term < 100.0 or sec_per_term < 40.0:
                _add(
                    findings,
                    "L11",
                    "WARNING",
                    f"[L11g] Possible unclosed sibling crowding: {n_terms} new_technical_terms in "
                    f"{scene_words} words ({words_per_term:.1f} w/term, target >= 100) and "
                    f"{scene.estimated_duration_sec:.1f}s ({sec_per_term:.1f}s/term, target >= 40s); "
                    "give every named sibling >= 45s intuitive closure or omit silently.",
                    scene_id=scene.scene_id,
                )

    return len(findings) - before


def _is_v5_motion_storyboard(
    storyboard: DirectorStoryboard,
    strict_v5: bool = False,
) -> bool:
    """Return True when V5 motion grammar (`L12` ERROR + `L13`–`L15`) should run.

    Legacy V1–V4 storyboards (all V5 motion fields ``None`` and ``scene_engine == "manim"``
    without ``--v5``) retain legacy ``L12`` WARNING-only semantics.
    """
    if strict_v5:
        return True
    for scene in storyboard.scenes:
        if scene.scene_engine == "web":
            return True
        for beat in scene.beats:
            vt = beat.visual_track
            if (
                vt.shot_type is not None
                or vt.transition_in is not None
                or vt.camera_move is not None
            ):
                return True
    return False


def _check_l12_visual_cadence(
    storyboard: DirectorStoryboard,
    findings: list[LintFinding],
    *,
    is_v5: bool = False,
) -> int:
    """Enforce Rule L12 (`L12a`-`L12c` legacy WARNING; V5 ERROR + `L12d`/`L12e`)."""
    before = len(findings)
    severity: Literal["ERROR", "WARNING"] = "ERROR" if is_v5 else "WARNING"
    static_window_s = 20.0 if is_v5 else 45.0
    min_run_beats = 1 if is_v5 else 3

    for scene in storyboard.scenes:
        # L12a: Consecutive or repeated multi-box / multi-column slide layouts
        box_spam_beats: list[str] = []
        consec_box_beats: list[str] = []
        emitted_consec_box = False

        def _flush_box_run(run: list[str], sid: str) -> bool:
            if len(run) >= 2:
                _add(
                    findings,
                    "L12",
                    severity,
                    f"[L12a] Consecutive multi-box/column layout across {len(run)} beats "
                    f"({run[0]}..{run[-1]}); vary visual modality with editorial plates, "
                    "diagrams, equations, or kinetic choreography instead of repeated card grids.",
                    scene_id=sid,
                    beat_id=run[-1],
                )
                return True
            return False

        for beat in scene.beats:
            lz = beat.visual_track.layout_zones
            layout_parts = [
                lz.top_header,
                lz.main_stage,
                lz.left_zone,
                lz.right_zone,
                *(ev.action for ev in beat.visual_track.visual_events if ev.action),
            ]
            combined_layout = " ".join(p for p in layout_parts if p)
            if _L12_BOX_SPAM_RE.search(combined_layout):
                box_spam_beats.append(beat.beat_id)
                consec_box_beats.append(beat.beat_id)
            else:
                if _flush_box_run(consec_box_beats, scene.scene_id):
                    emitted_consec_box = True
                consec_box_beats = []

        if _flush_box_run(consec_box_beats, scene.scene_id):
            emitted_consec_box = True

        if len(box_spam_beats) >= 3 and not emitted_consec_box:
            _add(
                findings,
                "L12",
                severity,
                f"[L12a] Scene contains {len(box_spam_beats)} multi-box/column layout beats "
                f"({', '.join(box_spam_beats)}); alternate with visual demonstrations, diagrams, "
                "or focal single-subject compositions.",
                scene_id=scene.scene_id,
                beat_id=box_spam_beats[-1],
            )

        # L12b: Static single-asset freeze (> 45s legacy / > 20s V5, < 2 anchors/layer reveals)
        cur_asset_id: str | None = None
        cur_asset_beats: list[Any] = []

        def _flush_asset_run(aid: str | None, run: list[Any], sid: str) -> None:
            if aid is None or len(run) < min_run_beats:
                return
            run_sec = sum(
                float(b.audio_track.estimated_speech_sec) + float(b.audio_track.visual_hold_s)
                for b in run
            )
            distinct_anchors = {
                ev.target_anchor
                for b in run
                for ev in b.visual_track.visual_events
                if ev.target_anchor
            }
            if is_v5:
                distinct_layer_reveals = {
                    re.sub(r"[\s-]+", "_", m.group(0).strip().lower())
                    for b in run
                    for ev in b.visual_track.visual_events
                    if ev.action
                    for m in _L12_LAYER_REVEAL_RE.finditer(ev.action)
                }
                progression_count = len(distinct_anchors) + len(distinct_layer_reveals)
            else:
                progression_count = len(distinct_anchors)

            if run_sec > static_window_s and progression_count < 2:
                _add(
                    findings,
                    "L12",
                    severity,
                    f"[L12b] Static single-asset freeze on {aid!r} across {len(run)} consecutive "
                    f"beat(s) ({run_sec:.1f}s > {static_window_s:.1f}s) with only "
                    f"{progression_count} distinct target_anchor/layer progression(s); "
                    "add spotlight/anchor progression, layer reveals, or a visual cut.",
                    scene_id=sid,
                    beat_id=run[-1].beat_id,
                )

        for beat in scene.beats:
            refs = beat.visual_track.asset_refs
            single_aid = refs[0] if len(refs) == 1 else None
            if single_aid is not None and single_aid == cur_asset_id:
                cur_asset_beats.append(beat)
            else:
                _flush_asset_run(cur_asset_id, cur_asset_beats, scene.scene_id)
                cur_asset_id = single_aid
                cur_asset_beats = [beat] if single_aid is not None else []
        _flush_asset_run(cur_asset_id, cur_asset_beats, scene.scene_id)

        # L12c: Monotone text-wall run (>= 4 consecutive text-heavy non-dynamic beats)
        text_wall_run: list[str] = []

        def _flush_text_wall(run: list[str], sid: str) -> None:
            if len(run) >= 4:
                _add(
                    findings,
                    "L12",
                    severity,
                    f"[L12c] Monotone text-wall run across {len(run)} consecutive beats "
                    f"({run[0]}..{run[-1]}) with no equations, no assets, "
                    "on_screen_text_max_words >= 18, and no dynamic visual action; "
                    "introduce a visual metaphor, diagram, chart, or geometric animation.",
                    scene_id=sid,
                    beat_id=run[-1],
                )

        for beat in scene.beats:
            vt = beat.visual_track
            has_dynamic = any(
                _L12_DYNAMIC_ACTION_RE.search(ev.action or "") for ev in vt.visual_events
            )
            is_text_wall = (
                len(vt.display_latex) == 0
                and len(vt.asset_refs) == 0
                and vt.on_screen_text_max_words >= 18
                and not has_dynamic
            )
            if is_text_wall:
                text_wall_run.append(beat.beat_id)
            else:
                _flush_text_wall(text_wall_run, scene.scene_id)
                text_wall_run = []
        _flush_text_wall(text_wall_run, scene.scene_id)

        if not is_v5:
            continue

        # L12d (V5): Scenes with >= 4 beats require >= 3 distinct shot_types & >= 2 non-static camera_moves
        if len(scene.beats) >= 4:
            distinct_shots = {
                b.visual_track.shot_type
                for b in scene.beats
                if b.visual_track.shot_type is not None
            }
            if len(distinct_shots) < 3:
                _add(
                    findings,
                    "L12",
                    "ERROR",
                    f"[L12d] Scene has {len(scene.beats)} beats (>= 4) but uses only "
                    f"{len(distinct_shots)} distinct shot_type(s) {sorted(distinct_shots)} "
                    "(need >= 3 distinct shot_types).",
                    scene_id=scene.scene_id,
                )
            non_static_moves = sum(
                1
                for b in scene.beats
                if b.visual_track.camera_move is not None and b.visual_track.camera_move != "static"
            )
            if non_static_moves < 2:
                _add(
                    findings,
                    "L12",
                    "ERROR",
                    f"[L12d] Scene has {len(scene.beats)} beats (>= 4) but only "
                    f"{non_static_moves} beat(s) declare a non-'static' camera_move "
                    "(need >= 2 non-static camera_moves).",
                    scene_id=scene.scene_id,
                )

        # L12e (V5): Every editorial_plate asset must appear in >= 1 PARALLAX_PUSH or RACK_FOCUS_DETAIL beat
        for asset in scene.assets:
            if asset.producer != "editorial_plate":
                continue
            has_motion_shot = False
            for beat in scene.beats:
                vt = beat.visual_track
                referenced = asset.asset_id in vt.asset_refs or any(
                    ev.target_asset == asset.asset_id for ev in vt.visual_events
                )
                if referenced and vt.shot_type in _L12_EDITORIAL_MOTION_SHOTS:
                    has_motion_shot = True
                    break
            if not has_motion_shot:
                _add(
                    findings,
                    "L12",
                    "ERROR",
                    f"[L12e] Editorial plate {asset.asset_id!r} never appears in a "
                    "PARALLAX_PUSH or RACK_FOCUS_DETAIL beat; choreograph hero plates "
                    "with parallax push or rack-focus detail rather than static mounting.",
                    scene_id=scene.scene_id,
                )

    return len(findings) - before


def _beat_introduced_object_ids(beat: Any) -> set[str]:
    """Collect structured visual object IDs present or introduced in a beat."""
    vt = beat.visual_track
    ids: set[str] = set(vt.carry_objects)
    ids.update(vt.asset_refs)
    for eq in vt.display_latex:
        if eq.eq_id:
            ids.add(eq.eq_id)
    for ev in vt.visual_events:
        if ev.target_asset:
            ids.add(ev.target_asset)
        if ev.target_anchor:
            ids.add(ev.target_anchor)
    for slot in (vt.experiment_ref, vt.world_state_ref, vt.explorable_widget):
        if slot:
            ids.add(slot)
    return ids


def _check_l13_transition_continuity(
    storyboard: DirectorStoryboard,
    findings: list[LintFinding],
) -> None:
    """Enforce V5 Rule L13: Transition Continuity & Object Permanence (ERROR)."""
    for scene in storyboard.scenes:
        beats = scene.beats
        if len(beats) < 2:
            continue

        intra_beats = beats[1:]
        n_intra = len(intra_beats)

        carry_count = sum(1 for b in intra_beats if b.visual_track.transition_in == "carry_morph")
        carry_share = carry_count / n_intra
        if carry_share < 0.40 - 1e-9:
            _add(
                findings,
                "L13",
                "ERROR",
                f"[L13a] Intra-scene carry_morph share is {carry_share * 100:.1f}% "
                f"({carry_count}/{n_intra} beats b02..bN, need >= 40.0%); thread visual "
                "objects continuously instead of wiping between beats.",
                scene_id=scene.scene_id,
            )

        fade_count = sum(1 for b in intra_beats if b.visual_track.transition_in == "fade_clear")
        fade_share = fade_count / n_intra
        if fade_share > 0.20 + 1e-9:
            _add(
                findings,
                "L13",
                "ERROR",
                f"[L13b] Intra-scene fade_clear share is {fade_share * 100:.1f}% "
                f"({fade_count}/{n_intra} beats b02..bN, cap <= 20.0%); replace full-stage "
                "wipes with carry_morph, spatial_pan, or rack_handoff.",
                scene_id=scene.scene_id,
            )

        for idx in range(1, len(beats)):
            prev_beat = beats[idx - 1]
            curr_beat = beats[idx]
            prev_tr = prev_beat.visual_track.transition_in
            curr_tr = curr_beat.visual_track.transition_in

            if prev_tr == "fade_clear" and curr_tr == "fade_clear":
                _add(
                    findings,
                    "L13",
                    "ERROR",
                    f"[L13c] Consecutive fade_clear transitions on {prev_beat.beat_id} -> "
                    f"{curr_beat.beat_id}; never wipe the stage twice in a row.",
                    scene_id=scene.scene_id,
                    beat_id=curr_beat.beat_id,
                )

            if curr_tr in _L13_CARRY_TRANSITIONS:
                carry = [obj.strip() for obj in curr_beat.visual_track.carry_objects if obj.strip()]
                prev_ids = _beat_introduced_object_ids(prev_beat)
                if not carry:
                    _add(
                        findings,
                        "L13",
                        "ERROR",
                        f"[L13d] transition_in={curr_tr!r} requires non-empty carry_objects[] "
                        f"referencing an ID from previous beat {prev_beat.beat_id}.",
                        scene_id=scene.scene_id,
                        beat_id=curr_beat.beat_id,
                    )
                elif not (set(carry) & prev_ids):
                    _add(
                        findings,
                        "L13",
                        "ERROR",
                        f"[L13d] transition_in={curr_tr!r} carry_objects={carry} shares no "
                        f"object ID with previous beat {prev_beat.beat_id} "
                        f"(available: {sorted(prev_ids)}).",
                        scene_id=scene.scene_id,
                        beat_id=curr_beat.beat_id,
                    )


def _count_beat_boxed_containers(beat: Any, assets_by_id: dict[str, Any]) -> int:
    """Count boxed assets and explicitly declared boxed containers in a beat."""
    vt = beat.visual_track
    boxed_refs = sum(
        1
        for aid in vt.asset_refs
        if aid in assets_by_id and assets_by_id[aid].producer in _L14_BOXED_ASSET_PRODUCERS
    )

    lz = vt.layout_zones
    text_blob = " ".join(
        part
        for part in (
            lz.top_header,
            lz.main_stage,
            lz.left_zone,
            lz.right_zone,
            *(ev.action for ev in vt.visual_events if ev.action),
        )
        if part
    )
    explicit_max = 0
    for match in _L14_EXPLICIT_BOX_COUNT_RE.finditer(text_blob):
        num_str = match.group("num")
        word_str = match.group("word")
        val = int(num_str) if num_str else _L14_WORD_TO_INT.get((word_str or "").lower(), 0)
        explicit_max = max(explicit_max, val)

    ctor_mentions = len(_L14_BOX_CTOR_RE.findall(text_blob))
    return max(boxed_refs, explicit_max, ctor_mentions)


def _check_l14_anti_slide_deck(
    storyboard: DirectorStoryboard,
    findings: list[LintFinding],
) -> None:
    """Enforce V5 Rule L14: Anti-Slide-Deck Composition Cap (ERROR)."""
    synthesis_exception_used = False

    for scene in storyboard.scenes:
        assets_by_id = {a.asset_id: a for a in scene.assets}
        beats = scene.beats
        n_beats = len(beats)

        split_count = sum(1 for b in beats if b.visual_track.shot_type == "SPLIT_STAGE_COMPARE")
        split_share = split_count / n_beats if n_beats > 0 else 0.0
        if split_count > 0 and split_share > 0.20 + 1e-9:
            _add(
                findings,
                "L14",
                "ERROR",
                f"[L14a] SPLIT_STAGE_COMPARE share is {split_share * 100:.1f}% "
                f"({split_count}/{n_beats} beats, hard cap <= 20.0%); break out of "
                "split-stage slide loops with full-bleed dioramas or morph beats.",
                scene_id=scene.scene_id,
            )

        for idx in range(1, n_beats):
            if (
                beats[idx - 1].visual_track.shot_type == "SPLIT_STAGE_COMPARE"
                and beats[idx].visual_track.shot_type == "SPLIT_STAGE_COMPARE"
            ):
                _add(
                    findings,
                    "L14",
                    "ERROR",
                    f"[L14b] Consecutive SPLIT_STAGE_COMPARE beats ({beats[idx - 1].beat_id} -> "
                    f"{beats[idx].beat_id}); never chain two split-stage layouts back to back.",
                    scene_id=scene.scene_id,
                    beat_id=beats[idx].beat_id,
                )

        for beat in beats:
            boxed_count = _count_beat_boxed_containers(beat, assets_by_id)
            if boxed_count > 2:
                if scene.act == "act7_synthesis_callback" and not synthesis_exception_used:
                    synthesis_exception_used = True
                    continue
                _add(
                    findings,
                    "L14",
                    "ERROR",
                    f"[L14c] Beat stages {boxed_count} boxed assets/containers (hard cap <= 2 "
                    "per beat; single synthesis-grid exception allowed only on "
                    "act7_synthesis_callback).",
                    scene_id=scene.scene_id,
                    beat_id=beat.beat_id,
                )


def _check_l15_concrete_before_abstraction(
    storyboard: DirectorStoryboard,
    findings: list[LintFinding],
    *,
    strict: bool = False,
) -> None:
    """Enforce V5 Rule L15: Concrete-Before-Abstraction on first primary eq_id intro."""
    severity: Literal["ERROR", "WARNING"] = "ERROR" if strict else "WARNING"
    seen_eq_ids: set[str] = set()
    prev_beat: Any | None = None

    for scene in storyboard.scenes:
        for beat in scene.beats:
            vt = beat.visual_track
            for eq_ref in vt.display_latex:
                eq_id = (eq_ref.eq_id or "").strip()
                if not eq_id or eq_id in seen_eq_ids:
                    continue
                seen_eq_ids.add(eq_id)

                # Explicit synthesis/recap exemption
                if scene.act == "act7_synthesis_callback":
                    continue

                if vt.shot_type in _L15_CONCRETE_SHOTS:
                    continue

                preceding_concrete_carry = False
                if prev_beat is not None:
                    prev_vt = prev_beat.visual_track
                    prev_is_concrete = (
                        len(prev_vt.display_latex) == 0 and prev_vt.shot_type != "KINETIC_TYPO_BEAT"
                    ) or prev_vt.shot_type == "LIVE_PARAM_EXPLORER"
                    prev_carry_pool = set(prev_vt.carry_objects) | set(prev_vt.asset_refs)
                    shared_carry = bool(set(vt.carry_objects) & prev_carry_pool)
                    preceding_concrete_carry = prev_is_concrete and shared_carry

                if not preceding_concrete_carry:
                    _add(
                        findings,
                        "L15",
                        severity,
                        f"[L15] First introduction of primary equation {eq_id!r} lacks "
                        "concrete-before-abstraction staging; use "
                        "shot_type='CONCRETE_TO_SYMBOL_MORPH' or 'LIVE_PARAM_EXPLORER', "
                        "or follow a concrete visual beat sharing carry_objects[].",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )

            prev_beat = beat


def _is_experiment_data_ref(raw_ref: str) -> bool:
    """Return True when a ``data_ref`` string targets a Stage 2b experiment artifact."""
    ref = raw_ref.strip()
    if not ref:
        return False
    norm = ref.replace("\\", "/")
    if "/experiments/" in norm or norm.startswith("experiments/"):
        return True
    return "/" not in norm and "." not in norm


def _resolve_storyboard_exp_path(workspace: Path, raw_ref: str) -> Path:
    """Resolve slug, ``experiments/<id>.json``, workspace-relative, or absolute artifact path."""
    ref = raw_ref.strip()
    cand_path = Path(ref)
    if cand_path.is_absolute():
        return cand_path
    norm = ref.replace("\\", "/")
    if norm.startswith("experiments/"):
        cand_ped = workspace / "02_pedagogy" / ref
        if cand_ped.is_file():
            return cand_ped
        cand_direct = workspace / ref
        if cand_direct.is_file():
            return cand_direct
        return cand_ped
    return resolve_experiment_artifact_path(workspace, ref)


def _normalize_exp_key(raw_ref: str) -> str:
    """Normalize any experiment path or slug into its canonical ``exp_id`` stem."""
    ref = raw_ref.strip().replace("\\", "/")
    p = Path(ref)
    return p.stem if p.suffix.lower() == ".json" else p.name


def _as_optional_float(val: Any) -> float | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    return None


def _check_l16_computed_truth_and_media_guards(
    storyboard: DirectorStoryboard,
    workspace: Path | None,
    total_time_s: float,
    findings: list[LintFinding],
    *,
    strict: bool = False,
) -> float:
    """Enforce Phase 2 Rule L16 (`L16a`-`L16d`) for Computed-Truth & Omni video audio hygiene."""
    artifact_cache: dict[Path, ExperimentArtifact | Exception] = {}

    def _load_cached(exp_path: Path) -> ExperimentArtifact | Exception:
        key = exp_path.resolve() if exp_path.exists() else exp_path
        if key not in artifact_cache:
            try:
                artifact_cache[key] = load_and_verify_experiment(
                    exp_path,
                    require_assertions_passed=True,
                )
            except (FileNotFoundError, ExperimentIntegrityError, ValueError, OSError) as exc:
                artifact_cache[key] = exc
        return artifact_cache[key]

    demo_time_s = 0.0

    for scene in storyboard.scenes:
        scene_exp_refs: list[tuple[str, str, str | None]] = []
        asset_exp_keys: dict[str, set[str]] = {}
        web_spec_exp_keys: set[str] = set()

        if scene.experiment_ref and scene.experiment_ref.strip():
            scene_exp_refs.append((scene.experiment_ref.strip(), "scene.experiment_ref", None))

        if isinstance(scene.web_scene_spec, dict):
            raw_ws_data = scene.web_scene_spec.get("data_ref")
            if isinstance(raw_ws_data, str) and _is_experiment_data_ref(raw_ws_data):
                cleaned = raw_ws_data.strip()
                scene_exp_refs.append((cleaned, "scene.web_scene_spec.data_ref", None))
                web_spec_exp_keys.add(_normalize_exp_key(cleaned))
            raw_ws_exp = scene.web_scene_spec.get("experiment_ref")
            if isinstance(raw_ws_exp, str) and raw_ws_exp.strip():
                cleaned = raw_ws_exp.strip()
                scene_exp_refs.append((cleaned, "scene.web_scene_spec.experiment_ref", None))
                web_spec_exp_keys.add(_normalize_exp_key(cleaned))

        for asset in scene.assets:
            keys_for_asset: set[str] = set()
            if asset.data_ref and _is_experiment_data_ref(asset.data_ref):
                cleaned = asset.data_ref.strip()
                scene_exp_refs.append((cleaned, f"asset[{asset.asset_id!r}].data_ref", None))
                keys_for_asset.add(_normalize_exp_key(cleaned))
            raw_spec_data = asset.spec.get("data_ref")
            if isinstance(raw_spec_data, str) and _is_experiment_data_ref(raw_spec_data):
                cleaned = raw_spec_data.strip()
                scene_exp_refs.append((cleaned, f"asset[{asset.asset_id!r}].spec.data_ref", None))
                keys_for_asset.add(_normalize_exp_key(cleaned))
            raw_spec_exp = asset.spec.get("experiment_ref")
            if isinstance(raw_spec_exp, str) and raw_spec_exp.strip():
                cleaned = raw_spec_exp.strip()
                scene_exp_refs.append(
                    (cleaned, f"asset[{asset.asset_id!r}].spec.experiment_ref", None)
                )
                keys_for_asset.add(_normalize_exp_key(cleaned))
            if keys_for_asset:
                asset_exp_keys[asset.asset_id] = keys_for_asset

        beat_exp_keys: set[str] = set()
        for beat in scene.beats:
            b_exp = beat.visual_track.experiment_ref
            if b_exp and b_exp.strip():
                cleaned = b_exp.strip()
                scene_exp_refs.append((cleaned, "beat.visual_track.experiment_ref", beat.beat_id))
                beat_exp_keys.add(_normalize_exp_key(cleaned))

        # L16a: Verify existence, SHA-256 integrity, assertions & llm_simulated_raters disclosure
        verified_in_scene: dict[str, ExperimentArtifact] = {}
        reported_ref_errors: set[tuple[str, str | None]] = set()
        if workspace is not None:
            for raw_ref, surface, beat_id in scene_exp_refs:
                exp_path = _resolve_storyboard_exp_path(workspace, raw_ref)
                loaded = _load_cached(exp_path)
                if isinstance(loaded, Exception):
                    err_key = (raw_ref, beat_id)
                    if err_key in reported_ref_errors:
                        continue
                    reported_ref_errors.add(err_key)
                    if isinstance(loaded, FileNotFoundError):
                        _add(
                            findings,
                            "L16",
                            "ERROR",
                            f"[L16a] Referenced experiment artifact {raw_ref!r} ({surface}) "
                            f"not found at {exp_path}; run Stage 2b run_experiments.py before "
                            "compiling the storyboard.",
                            scene_id=scene.scene_id,
                            beat_id=beat_id,
                        )
                    else:
                        _add(
                            findings,
                            "L16",
                            "ERROR",
                            f"[L16a] Referenced experiment artifact {raw_ref!r} ({surface}) "
                            f"failed SHA-256 / assertion verification: {loaded}",
                            scene_id=scene.scene_id,
                            beat_id=beat_id,
                        )
                else:
                    verified_in_scene[loaded.exp_id] = loaded

        for exp_id, artifact in sorted(verified_in_scene.items()):
            if (
                artifact.source_type == "llm_simulated_raters"
                or artifact.epistemic_disclosure_required
            ):
                spoken_parts: list[str] = []
                for beat in scene.beats:
                    spoken_clean = strip_spoken_tags(beat.audio_track.spoken_text)
                    caption = beat.audio_track.caption_text
                    spoken_parts.append(spoken_clean)
                    for field_name, text_val in (
                        ("spoken_text", spoken_clean),
                        ("caption_text", caption),
                    ):
                        match = _L16_DECEPTIVE_HUMAN_CLAIM_RE.search(text_val)
                        if match:
                            _add(
                                findings,
                                "L16",
                                "ERROR",
                                f"[L16a] Scene references llm_simulated_raters experiment "
                                f"{exp_id!r} but {field_name} falsely claims human annotators "
                                f"({match.group(0)!r}); disclose simulated LLM raters "
                                "transparently.",
                                scene_id=scene.scene_id,
                                beat_id=beat.beat_id,
                            )
                combined_spoken = " ".join(spoken_parts)
                if not _L16_SIMULATED_DISCLOSURE_RE.search(combined_spoken):
                    _add(
                        findings,
                        "L16",
                        "ERROR",
                        f"[L16a] Scene references llm_simulated_raters experiment {exp_id!r} "
                        "without transparent disclosure wording in narration; explicitly state "
                        "that simulated/synthetic LLM models (not human annotators) produced "
                        "the ratings.",
                        scene_id=scene.scene_id,
                    )

        # L16c: If scene.experiment_ref is declared, verify at least one beat/asset/web binds it
        if scene.experiment_ref and scene.experiment_ref.strip():
            scene_exp_key = _normalize_exp_key(scene.experiment_ref)
            bound_by_beat = scene_exp_key in beat_exp_keys
            bound_by_asset = any(scene_exp_key in keys for keys in asset_exp_keys.values())
            bound_by_web = scene.scene_engine == "web" and (
                bool(scene.web_scene_template) or scene_exp_key in web_spec_exp_keys
            )
            if not (bound_by_beat or bound_by_asset or bound_by_web):
                _add(
                    findings,
                    "L16",
                    "ERROR",
                    f"[L16c] Scene declares experiment_ref={scene.experiment_ref!r} but no beat "
                    "(visual_track.experiment_ref), scene asset (data_ref), or WebScene template "
                    "displays/binds it (orphaned experiment).",
                    scene_id=scene.scene_id,
                )

        # L16b accumulation: Computed-Truth demo beats runtime
        scene_demo_beats: list[Any] = []
        for beat in scene.beats:
            vt = beat.visual_track
            beat_uses_exp = bool(vt.experiment_ref and vt.experiment_ref.strip()) or any(
                aid in asset_exp_keys for aid in vt.asset_refs
            )
            if not beat_uses_exp:
                beat_uses_exp = any(
                    ev.target_asset in asset_exp_keys
                    for ev in vt.visual_events
                    if ev.target_asset is not None
                )
            if beat_uses_exp:
                scene_demo_beats.append(beat)
        if (
            not scene_demo_beats
            and scene.scene_engine == "web"
            and (bool(scene.experiment_ref and scene.experiment_ref.strip()) or web_spec_exp_keys)
        ):
            scene_demo_beats = list(scene.beats)

        for beat in scene_demo_beats:
            demo_time_s += float(beat.audio_track.estimated_speech_sec) + float(
                beat.audio_track.visual_hold_s
            )

        # L16d: omni_video with strip_audio: false MUST have 0.0s overlap with spoken narration
        beat_windows: list[tuple[Any, float, float, float, bool]] = []
        cur_t = 0.0
        for beat in scene.beats:
            sp_s = float(beat.audio_track.estimated_speech_sec)
            hold_s = float(beat.audio_track.visual_hold_s)
            has_speech = count_spoken_words(beat.audio_track.spoken_text) > 0
            b_start = cur_t
            sp_end = (cur_t + sp_s) if has_speech else cur_t
            b_end = cur_t + sp_s + hold_s
            beat_windows.append((beat, b_start, sp_end, b_end, has_speech))
            cur_t = b_end

        for asset in scene.assets:
            if asset.producer != "omni_video":
                continue
            if asset.spec.get("strip_audio") is not False:
                continue

            explicit_start = _as_optional_float(asset.spec.get("start_s"))
            explicit_end = _as_optional_float(asset.spec.get("end_s"))
            explicit_dur = _as_optional_float(asset.spec.get("duration_s"))
            reported_overlap_beats: set[str] = set()

            if explicit_start is not None:
                slot_start = explicit_start
                if explicit_end is not None:
                    slot_end = explicit_end
                elif explicit_dur is not None:
                    slot_end = slot_start + max(0.0, explicit_dur)
                else:
                    slot_end = slot_start
                for b, b_start, sp_end, _, has_sp in beat_windows:
                    if not has_sp:
                        continue
                    overlap = min(slot_end, sp_end) - max(slot_start, b_start)
                    if overlap > 1e-6:
                        reported_overlap_beats.add(b.beat_id)
                        _add(
                            findings,
                            "L16",
                            "ERROR",
                            f"[L16d] omni_video asset {asset.asset_id!r} with strip_audio=False "
                            f"spans [{slot_start:.2f}s, {slot_end:.2f}s], overlapping spoken "
                            f"narration in beat {b.beat_id!r} [{b_start:.2f}s, {sp_end:.2f}s] by "
                            f"{overlap:.2f}s; strip_audio=False is allowed ONLY on silent cold "
                            "opens or stingers.",
                            scene_id=scene.scene_id,
                            beat_id=b.beat_id,
                        )
                continue

            referencing_windows = [
                win
                for win in beat_windows
                if asset.asset_id in win[0].visual_track.asset_refs
                or any(
                    ev.target_asset == asset.asset_id for ev in win[0].visual_track.visual_events
                )
            ]
            if not referencing_windows:
                if all(has_sp for _, _, _, _, has_sp in beat_windows):
                    _add(
                        findings,
                        "L16",
                        "ERROR",
                        f"[L16d] omni_video asset {asset.asset_id!r} sets strip_audio=False in "
                        f"scene {scene.scene_id!r}, which has no silent cold-open or stinger beat.",
                        scene_id=scene.scene_id,
                    )
                continue

            for beat, _, _, _, has_speech in referencing_windows:
                if not has_speech or beat.beat_id in reported_overlap_beats:
                    continue
                ref_evs = [
                    ev
                    for ev in beat.visual_track.visual_events
                    if ev.target_asset == asset.asset_id
                ]
                hold_s = float(beat.audio_track.visual_hold_s)
                if ref_evs and all(ev.trigger == "speech_end" for ev in ref_evs) and hold_s > 0.0:
                    ev_durs = [
                        float(ev.duration_hint_sec)
                        for ev in ref_evs
                        if ev.duration_hint_sec is not None
                    ]
                    clip_dur = (
                        max(ev_durs)
                        if ev_durs
                        else (explicit_dur if explicit_dur is not None else 0.0)
                    )
                    if clip_dur <= hold_s + 1e-6:
                        continue
                    _add(
                        findings,
                        "L16",
                        "ERROR",
                        f"[L16d] omni_video asset {asset.asset_id!r} with strip_audio=False "
                        f"on speech_end ({clip_dur:.2f}s) exceeds silent visual_hold_s "
                        f"({hold_s:.2f}s) in beat {beat.beat_id!r}; strip_audio=False must have "
                        "0.0s narration overlap.",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )
                else:
                    _add(
                        findings,
                        "L16",
                        "ERROR",
                        f"[L16d] omni_video asset {asset.asset_id!r} sets strip_audio=False on "
                        f"narrated beat {beat.beat_id!r} (non-empty spoken_text); "
                        "strip_audio=False is allowed ONLY on silent cold-open/stinger beats or "
                        "pure silent holds.",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )

    demo_ratio = (demo_time_s / total_time_s) if total_time_s > 0.0 else 0.0
    if demo_time_s > 0.0 and demo_ratio > _L16_DEMO_RUNTIME_CAP + 1e-9:
        l16b_severity: Literal["ERROR", "WARNING"] = "ERROR" if strict else "WARNING"
        _add(
            findings,
            "L16",
            l16b_severity,
            f"[L16b] Computed-Truth demo beats account for {demo_ratio * 100:.1f}% of total "
            f"chapter runtime ({demo_time_s:.1f}s / {total_time_s:.1f}s > 35.0% cap); keep "
            "empirical demos to <= 35% so the lecture stays conceptually driven.",
        )

    return demo_ratio


# ---------------------------------------------------------------------------
# V5 Phase 3 Rule L17: Concept-Named Deixis Accessibility Guard (WARNING-only)
# ---------------------------------------------------------------------------

_L17_COLORS_PAT = (
    r"red|blue|green|yellow|orange|purple|pink|teal|cyan|emerald|amber|coral|gold|white|gray|grey"
)
_L17_SHAPES_PAT = (
    r"box(?:es)?|squares?|rectangles?|bars?|lines?|circles?|dots?|arrows?|blocks?|cards?|panels?|"
    r"shapes?|regions?|areas?|corners?|cells?|columns?|rows?|curves?|slices?|wedges?|rings?|"
    r"triangles?|blobs?|badges?|pills?|tiles?"
)
_L17_SPATIAL_ADJ_PAT = (
    r"left|right|top|bottom|upper|lower|middle|center|centre|small|large|big|tiny|tall|short|"
    r"first|second|next|other|bright|dark|light|thin|thick"
)

_L17_DEIXIS_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Bare color + generic shape pointer (e.g. "the red box", "this yellow square", "the green bar")
    re.compile(
        rf"\b(?:the|this|that|these|those|a|an)\s+"
        rf"(?:(?:{_L17_SPATIAL_ADJ_PAT})\s+)?(?:{_L17_COLORS_PAT})\s+"
        rf"(?:(?:{_L17_SPATIAL_ADJ_PAT})\s+)?(?:{_L17_SHAPES_PAT})\b"
        rf"(?:\s+(?:on|at|to|in)\s+the\s+(?:(?:upper|lower|top|bottom)\s+)?(?:left|right|top|bottom))?",
        re.IGNORECASE,
    ),
    # Demonstrative/article + generic shape + bare spatial locator (e.g. "the box on the left")
    re.compile(
        rf"\b(?:the|this|that|these|those)\s+(?:(?:{_L17_SPATIAL_ADJ_PAT})\s+)?"
        rf"(?:{_L17_SHAPES_PAT})\s+(?:on|at|to|in)\s+the\s+"
        rf"(?:(?:upper|lower|top|bottom)\s+)?(?:left|right|top|bottom)\b",
        re.IGNORECASE,
    ),
    # Explicit bare spatial deixis cues (e.g. "over on the right", "look over there", "look on the left")
    re.compile(
        r"\b(?:over\s+on\s+the\s+(?:left|right|top|bottom)|"
        r"(?:look|see|watch|notice)\s+(?:over\s+)?(?:on|at|to)\s+the\s+"
        r"(?:(?:upper|lower|top|bottom)\s+)?(?:left|right|top|bottom)|"
        r"(?:look|see|watch|notice)\s+over\s+(?:here|there))\b",
        re.IGNORECASE,
    ),
)

_L17_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*")
_L17_GENERIC_NON_CONCEPT_WORDS: frozenset[str] = _OVERLAP_STOPWORDS | frozenset(
    {
        "red",
        "blue",
        "green",
        "yellow",
        "orange",
        "purple",
        "pink",
        "teal",
        "cyan",
        "emerald",
        "amber",
        "coral",
        "gold",
        "white",
        "gray",
        "grey",
        "box",
        "boxes",
        "square",
        "squares",
        "rectangle",
        "rectangles",
        "bar",
        "bars",
        "line",
        "lines",
        "circle",
        "circles",
        "dot",
        "dots",
        "arrow",
        "arrows",
        "block",
        "blocks",
        "card",
        "cards",
        "panel",
        "panels",
        "shape",
        "shapes",
        "region",
        "regions",
        "area",
        "areas",
        "corner",
        "corners",
        "cell",
        "cells",
        "column",
        "columns",
        "row",
        "rows",
        "curve",
        "curves",
        "slice",
        "slices",
        "wedge",
        "wedges",
        "ring",
        "rings",
        "triangle",
        "triangles",
        "blob",
        "blobs",
        "badge",
        "badges",
        "pill",
        "pills",
        "tile",
        "tiles",
        "left",
        "right",
        "top",
        "bottom",
        "upper",
        "lower",
        "middle",
        "center",
        "centre",
        "small",
        "large",
        "big",
        "tiny",
        "tall",
        "short",
        "first",
        "second",
        "next",
        "other",
        "bright",
        "dark",
        "light",
        "thin",
        "thick",
        "look",
        "see",
        "watch",
        "notice",
        "move",
        "moves",
        "drop",
        "drops",
        "grow",
        "grows",
        "climb",
        "climbs",
        "sit",
        "sits",
        "shift",
        "shifts",
        "screen",
        "side",
        "part",
        "thing",
        "things",
        "top-left",
        "top-right",
        "bottom-left",
        "bottom-right",
        "upper-left",
        "upper-right",
        "lower-left",
        "lower-right",
        "left-hand",
        "right-hand",
        "on-screen",
    }
)

_L17_DOMAIN_CONCEPT_NOUNS: frozenset[str] = frozenset(
    {
        "accuracy",
        "activation",
        "agreement",
        "alignment",
        "amplitude",
        "annotator",
        "annotators",
        "attention",
        "auc",
        "axiom",
        "baseline",
        "benchmark",
        "bias",
        "booth",
        "booths",
        "bound",
        "calibration",
        "chance",
        "classification",
        "cluster",
        "coefficient",
        "collusion",
        "confusion",
        "consensus",
        "constraint",
        "correlation",
        "cost",
        "covariance",
        "criteria",
        "critic",
        "denominator",
        "derivative",
        "diagonal",
        "disagreement",
        "distribution",
        "drift",
        "duplex",
        "eigenvalue",
        "eigenvector",
        "embedding",
        "entropy",
        "equation",
        "error",
        "errors",
        "eval",
        "evals",
        "evaluation",
        "evaluator",
        "evaluators",
        "expected",
        "f1",
        "fail",
        "failure",
        "formula",
        "fraction",
        "frequency",
        "function",
        "gradient",
        "harmonic",
        "hypothesis",
        "integral",
        "judge",
        "judges",
        "kappa",
        "latency",
        "layer",
        "lemma",
        "likelihood",
        "limit",
        "logit",
        "loss",
        "lufs",
        "mae",
        "margin",
        "marginal",
        "marginals",
        "matrix",
        "metric",
        "metrics",
        "model",
        "models",
        "mse",
        "negative",
        "noise",
        "numerator",
        "observed",
        "outlier",
        "overlap",
        "parameter",
        "parameters",
        "pass",
        "percent",
        "percentage",
        "phase",
        "pipeline",
        "policy",
        "population",
        "positive",
        "posterior",
        "precision",
        "prediction",
        "prior",
        "prism",
        "probability",
        "product",
        "prompt",
        "proof",
        "proportion",
        "quotient",
        "rate",
        "rater",
        "raters",
        "ratio",
        "recall",
        "regression",
        "residual",
        "reward",
        "rmse",
        "roc",
        "rubric",
        "sample",
        "score",
        "scores",
        "sensitivity",
        "series",
        "signal",
        "skew",
        "snr",
        "softmax",
        "specificity",
        "spectrum",
        "statistic",
        "summation",
        "tail",
        "theorem",
        "threshold",
        "throughput",
        "token",
        "tokens",
        "trace",
        "traces",
        "truth",
        "variance",
        "vector",
        "verdict",
        "verdicts",
        "verifier",
        "weight",
        "weights",
    }
)


def _extract_l17_semantic_vocab(
    storyboard: DirectorStoryboard,
    knowledge: ChapterKnowledge | None,
) -> set[str]:
    """Collect domain concept tokens from symbol_palette, new_technical_terms & chapter_knowledge."""
    vocab: set[str] = set(_L17_DOMAIN_CONCEPT_NOUNS)

    def _add_phrase(phrase: str | None) -> None:
        if not phrase:
            return
        for tok in _L17_TOKEN_RE.findall(phrase):
            low = tok.lower()
            if len(low) >= 3 and low not in _L17_GENERIC_NON_CONCEPT_WORDS:
                vocab.add(low)
                if "-" in low:
                    for part in low.split("-"):
                        if len(part) >= 3 and part not in _L17_GENERIC_NON_CONCEPT_WORDS:
                            vocab.add(part)

    for sym, entry in storyboard.symbol_palette.items():
        _add_phrase(sym)
        _add_phrase(entry.meaning)
        _add_phrase(entry.spoken_as)
    for term in storyboard.custom_vocabulary:
        _add_phrase(term)
    for k, v in storyboard.pronunciation_glossary.items():
        _add_phrase(k)
        _add_phrase(v)
    for scene in storyboard.scenes:
        for term in scene.new_technical_terms:
            _add_phrase(term)
    if knowledge is not None:
        for node in knowledge.concept_dag.nodes:
            _add_phrase(node.label)
        for prereq in knowledge.implicit_prerequisites:
            _add_phrase(prereq.name)

    return vocab


def _is_l17_compound_concept_modifier(token: str) -> bool:
    """Return True for explicit hyphenated concept modifiers (e.g. ``Pass-Pass``, ``false-positive``)."""
    if "-" not in token:
        return False
    low = token.lower()
    if low in _L17_GENERIC_NON_CONCEPT_WORDS:
        return False
    parts = [p for p in low.split("-") if p]
    if len(parts) < 2:
        return False
    return not all(p in _L17_GENERIC_NON_CONCEPT_WORDS for p in parts)


def _check_l17_concept_named_deixis(
    storyboard: DirectorStoryboard,
    knowledge: ChapterKnowledge | None,
    findings: list[LintFinding],
) -> int:
    """Enforce Phase 3 Rule L17 (WARNING-only): flag bare color/spatial deixis lacking concept names."""
    semantic_vocab = _extract_l17_semantic_vocab(storyboard, knowledge)
    warning_count = 0

    for scene in storyboard.scenes:
        for beat in scene.beats:
            clean_spoken = strip_spoken_tags(beat.audio_track.spoken_text)
            if not clean_spoken:
                continue

            token_spans = [
                (m.start(), m.end(), m.group(0)) for m in _L17_TOKEN_RE.finditer(clean_spoken)
            ]
            if not token_spans:
                continue

            raw_matches: list[tuple[int, int, str]] = []
            for pat in _L17_DEIXIS_PATTERNS:
                for m in pat.finditer(clean_spoken):
                    raw_matches.append((m.start(), m.end(), m.group(0)))

            if not raw_matches:
                continue

            # Deduplicate overlapping/adjacent matches within the same clause
            raw_matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))
            merged: list[tuple[int, int, str]] = []
            for start, end, text in raw_matches:
                if merged and start <= merged[-1][1] + 2:
                    prev_s, prev_e, _ = merged[-1]
                    new_e = max(prev_e, end)
                    merged[-1] = (prev_s, new_e, clean_spoken[prev_s:new_e])
                else:
                    merged.append((start, end, text))

            for m_start, m_end, phrase in merged:
                # Map match character span to word token index span
                tok_indices = [
                    idx
                    for idx, (ts, te, _) in enumerate(token_spans)
                    if te > m_start and ts < m_end
                ]
                if not tok_indices:
                    continue
                lo_idx = max(0, tok_indices[0] - 6)
                hi_idx = min(len(token_spans), tok_indices[-1] + 7)
                window_tokens = [token_spans[i][2] for i in range(lo_idx, hi_idx)]

                has_semantic_anchor = any(
                    (tok.lower() in semantic_vocab) or _is_l17_compound_concept_modifier(tok)
                    for tok in window_tokens
                )
                if not has_semantic_anchor:
                    warning_count += 1
                    _add(
                        findings,
                        "L17",
                        "WARNING",
                        f"[L17] Bare visual deixis ({phrase!r}) without a semantic concept noun "
                        "within ±6 words; name the underlying domain concept in the same clause "
                        "(e.g. 'the emerald agreement bar' or 'that blue Pass-Pass corner') for "
                        "audio-only and blind-viewer clarity.",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )

    return warning_count


def lint_storyboard_data(
    raw_data: Any,
    *,
    workspace: Path,
    strict: bool = False,
    strict_v5: bool = False,
    theme_id: str | None = None,
) -> StoryboardLintReport:
    """Run all 17 deterministic rules (`L01`-`L17`) over parsed storyboard JSON."""
    findings: list[LintFinding] = []
    knowledge, figure_policy, math_engine, resolved_theme_id = _load_workspace_context(
        workspace,
        findings,
        explicit_theme=theme_id,
    )

    try:
        storyboard = DirectorStoryboard.model_validate(raw_data)
    except ValidationError as exc:
        for err in exc.errors():
            loc_parts = [str(part) for part in err["loc"]]
            loc_str = ".".join(loc_parts) or "<root>"
            rule_id = "L09" if any(part in _L09_SCHEMA_FIELDS for part in loc_parts) else "L01"
            _add(findings, rule_id, "ERROR", f"{loc_str}: {err['msg']}")
        error_count = sum(1 for f in findings if f.severity == "ERROR")
        warning_count = sum(1 for f in findings if f.severity == "WARNING")
        return StoryboardLintReport(
            passed=False,
            error_count=error_count,
            warning_count=warning_count,
            metrics=LintMetrics(),
            findings=findings,
        )

    is_v5 = _is_v5_motion_storyboard(storyboard, strict_v5)

    block_coverage_ratio, omitted_topic_count = _check_l01_provenance(
        storyboard, knowledge, findings
    )
    (
        total_words,
        overall_wpm,
        active_wpm,
        silence_ratio,
        short_hold_beat_ratio,
        total_time_s,
    ) = _check_l02_pacing(storyboard, findings)
    (
        contractions_per_100w,
        vocal_tag_count,
        avg_sentence_words,
        direct_questions_per_4min,
    ) = _check_l03_l04_text_hygiene(storyboard, total_words, total_time_s, findings)
    words_per_new_term = _check_l05_terms_and_opening(storyboard, total_words, findings)
    first_formalism_pct = _check_l06_act_inversion(storyboard, findings)
    total_chunks = _check_l07_chunks(storyboard, findings)
    _check_l08_anchors_and_assets(storyboard, findings)
    (
        manim_card_runtime_ratio,
        max_consecutive_card_scenes,
        max_html_card_words,
    ) = _check_l09_visual_and_copyright(
        storyboard,
        knowledge,
        figure_policy,
        findings,
        theme_id=resolved_theme_id,
    )
    _check_l10_math_dry_run(storyboard, math_engine, findings)
    standalone_leak_count = _check_l11_standalone_self_containment(storyboard, findings)
    cadence_warning_count = _check_l12_visual_cadence(storyboard, findings, is_v5=is_v5)

    if is_v5:
        _check_l13_transition_continuity(storyboard, findings)
        _check_l14_anti_slide_deck(storyboard, findings)
        _check_l15_concrete_before_abstraction(storyboard, findings, strict=strict)

    computed_truth_runtime_ratio = _check_l16_computed_truth_and_media_guards(
        storyboard,
        workspace,
        total_time_s,
        findings,
        strict=strict,
    )
    deixis_warning_count = _check_l17_concept_named_deixis(
        storyboard,
        knowledge,
        findings,
    )

    error_count = sum(1 for f in findings if f.severity == "ERROR")
    warning_count = sum(1 for f in findings if f.severity == "WARNING")
    passed = (error_count == 0) and (not strict or warning_count == 0)

    metrics = LintMetrics(
        overall_wpm=round(overall_wpm, 2),
        active_wpm=round(active_wpm, 2),
        silence_ratio=round(silence_ratio, 4),
        total_words=total_words,
        total_chunks=total_chunks,
        words_per_new_term=round(words_per_new_term, 2),
        first_formalism_pct=(
            round(first_formalism_pct, 4) if first_formalism_pct is not None else None
        ),
        block_coverage_ratio=(
            round(block_coverage_ratio, 4) if block_coverage_ratio is not None else None
        ),
        omitted_topic_count=omitted_topic_count,
        standalone_leak_count=standalone_leak_count,
        short_hold_beat_ratio=round(short_hold_beat_ratio, 4),
        contractions_per_100w=round(contractions_per_100w, 2),
        vocal_tag_count=vocal_tag_count,
        avg_sentence_words=round(avg_sentence_words, 2),
        direct_questions_per_4min=round(direct_questions_per_4min, 2),
        manim_card_runtime_ratio=round(manim_card_runtime_ratio, 4),
        max_consecutive_card_scenes=max_consecutive_card_scenes,
        max_html_card_words=max_html_card_words,
        cadence_warning_count=cadence_warning_count,
        deixis_warning_count=deixis_warning_count,
        v5_motion_mode=is_v5,
        computed_truth_runtime_ratio=round(computed_truth_runtime_ratio, 4),
    )

    return StoryboardLintReport(
        passed=passed,
        error_count=error_count,
        warning_count=warning_count,
        metrics=metrics,
        findings=findings,
    )


def lint_workspace(
    workspace: Path,
    *,
    storyboard_path: Path | None = None,
    strict: bool = False,
    strict_v5: bool = False,
    theme_id: str | None = None,
) -> tuple[int, StoryboardLintReport | None, str | None]:
    """Lint a workspace's storyboard and write ``02_pedagogy/storyboard_lint_report.json``.

    Returns:
        ``(exit_code, report_or_none, fatal_error_message_or_none)``.
    """
    target = storyboard_path or (workspace / "02_pedagogy" / "director_storyboard.json")
    if not target.is_file():
        return 2, None, f"Storyboard file not found: {target}"

    try:
        raw_data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return 2, None, f"Failed to read/parse storyboard JSON: {exc}"

    report = lint_storyboard_data(
        raw_data,
        workspace=workspace,
        strict=strict,
        strict_v5=strict_v5,
        theme_id=theme_id,
    )
    report_path = workspace / "02_pedagogy" / "storyboard_lint_report.json"
    save_json_atomic(report_path, report)

    exit_code = 0 if report.passed else 1
    return exit_code, report, None


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lint_storyboard.py",
        description="Stage 2 deterministic storyboard linter (rules L01-L17).",
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        required=True,
        help="Path to the chapter workspace directory.",
    )
    parser.add_argument(
        "--storyboard",
        type=Path,
        default=None,
        help="Optional explicit path to director_storyboard.json.",
    )
    parser.add_argument(
        "--theme",
        default=None,
        help=(
            "Optional V6 theme override (warm_chalkboard, engineering_vellum, editorial_broadsheet)."
        ),
    )
    parser.add_argument(
        "--v5",
        action="store_true",
        help="Force V5 cinema motion grammar enforcement (L12 ERROR + L13-L15).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Fail with exit code 1 on warnings as well as errors (and upgrade L15 & L16b to ERROR)."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON lint report on stdout.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    exit_code, report, fatal_err = lint_workspace(
        workspace=args.workspace,
        storyboard_path=args.storyboard,
        strict=args.strict,
        strict_v5=args.v5,
        theme_id=args.theme,
    )

    if fatal_err is not None or report is None:
        if args.as_json:
            print(json.dumps({"passed": False, "error": fatal_err}, indent=2))
        else:
            print(f"ERROR: {fatal_err}", file=sys.stderr)
        return exit_code

    if args.as_json:
        print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
    else:
        verdict = "PASS" if report.passed else "FAIL"
        m = report.metrics
        print(
            f"[{verdict}] storyboard lint: {report.error_count} error(s), "
            f"{report.warning_count} warning(s) | "
            f"overall={m.overall_wpm:.1f} WPM, active={m.active_wpm:.1f} WPM, "
            f"silence={m.silence_ratio * 100:.1f}%, words={m.total_words}, "
            f"chunks={m.total_chunks}"
        )
        for f in report.findings:
            loc = "/".join(part for part in (f.scene_id, f.beat_id) if part) or "global"
            stream = sys.stderr if f.severity == "ERROR" else sys.stdout
            print(f"  - [{f.rule_id}] {f.severity} ({loc}): {f.message}", file=stream)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
