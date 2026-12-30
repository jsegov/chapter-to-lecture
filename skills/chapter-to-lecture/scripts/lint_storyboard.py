"""Stage 2 deterministic pre-render storyboard linter (`lint_storyboard.py`).

Enforces all 10 deterministic rules (`L01`-`L10`) from ``plan_ingestion_ir.md`` §3.5
at $0 API cost before Stage 3 TTS synthesis begins:
  - L01: Schema & Provenance Integrity (`DirectorStoryboard` + `chapter_knowledge.json`)
  - L02: Empirical 3b1b WPM & Silence Budget (165-185 overall, 185-200 active, 10-15% silence)
  - L03: Spoken-Math & TTS Tag Hygiene (bans LaTeX, Unicode math, SSML, `<long pause>`, caption leaks)
  - L04: Forbidden Condescending Language (`obviously`, `clearly`, `trivially`, etc.)
  - L05: Term Budget (`>= 150` w/term) & Jargon-Free Opening (`act1_hook` first 150w)
  - L06: 7-Act Inversion & Formalism Gate (no Act-1 formalism/equations, `>= 30%` arrival, monotonic acts)
  - L07: Goldilocks `tts_chunk_id` (75-150w, contiguous, uniform `style_cue`, `<= 90` RPD, `?` hold guard)
  - L08: Audio <-> Visual Anchor & Asset Parity (strict 1:1 `<anchor/>` <-> `anchor:`, asset refs/anchors)
  - L09: Visual Design, Safe Zone & Copyright Policy (`<= 4` colors, `RESERVED_EMPTY`, `redraw_first`)
  - L10: TeX-Free Math Dry-Run Gate (`tex2typst` + `typst.compile()` when `math_engine == "typst"`)

CLI usage:
    python lint_storyboard.py --workspace <chapter_dir> [--strict] [--json]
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

from schemas import (
    ACT_ORDER,
    ANCHOR_TAG_RE,
    CANONICAL_3B1B_PALETTE,
    ChapterKnowledge,
    DirectorStoryboard,
    StrictModel,
    load_project_manifest,
    save_json_atomic,
    verify_math_expr,
)

LECTURE_SAFE_VOCAL_TAGS: frozenset[str] = frozenset({"<short pause>", "<breath>", "<chuckle>"})

_LONG_PAUSE_RE = re.compile(r"<\s*long\s+pause\s*>", re.IGNORECASE)
_VOCAL_TAG_STRIP_RE = re.compile(r"<(?:short pause|breath|chuckle)>", re.IGNORECASE)
_ANY_ANGLE_TAG_RE = re.compile(r"<[^<>]+>")
_CAPTION_LEAK_TAG_RE = re.compile(r"</?[a-zA-Z][^<>]*>")
_LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+")
_RAW_MATH_SYNTAX_RE = re.compile(r"[\$\{\}\^]|_[A-Za-z0-9]")
_UNICODE_MATH_RE = re.compile(r"[∫∑∏√∇∂∀∃∈≤≥≠≈∞±×÷→←↔κλσθαβγμπαΩℝℕℤℚℂ]")
_LITERAL_SYNTAX_PROSE_RE = re.compile(
    r"\b(backslash|open paren|close paren|superscript|subscript)\b", re.IGNORECASE
)
_FORBIDDEN_WORDS_RE = re.compile(
    r"\b(obviously|clearly|trivially|trivial|simply memorize|"
    r"as is easily seen|it is easy to see|needless to say)\b",
    re.IGNORECASE,
)
_WORD_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")

_L09_SCHEMA_FIELDS: frozenset[str] = frozenset(
    {
        "bottom_caption_safe_zone",
        "active_palette_keys",
        "on_screen_text_max_words",
        "active_equation_lines",
    }
)
_REQUIRED_FULL_LECTURE_ACTS: frozenset[str] = frozenset(
    {
        "act1_hook",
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
) -> tuple[ChapterKnowledge | None, str, str]:
    """Load optional ``chapter_knowledge.json`` and ``project.json`` config defaults."""
    figure_policy = "redraw_first"
    math_engine = "typst"

    project_path = workspace / "project.json"
    if project_path.is_file():
        try:
            manifest = load_project_manifest(project_path)
            figure_policy = manifest.config.figure_policy
            math_engine = manifest.config.math_engine
        except (OSError, ValidationError, ValueError) as exc:
            _add(
                findings,
                "L01",
                "WARNING",
                f"Could not parse project.json ({exc}); defaulting to redraw_first & typst.",
            )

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

    return knowledge, figure_policy, math_engine


def _check_l01_provenance(
    storyboard: DirectorStoryboard,
    knowledge: ChapterKnowledge | None,
    findings: list[LintFinding],
) -> None:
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


def _check_l02_pacing(
    storyboard: DirectorStoryboard,
    findings: list[LintFinding],
) -> tuple[int, float, float, float]:
    total_words = 0
    total_speech_s = 0.0
    total_silence_s = 0.0
    ponder_count = 0

    for scene in storyboard.scenes:
        for beat in scene.beats:
            total_words += count_spoken_words(beat.audio_track.spoken_text)
            total_speech_s += beat.audio_track.estimated_speech_sec
            total_silence_s += beat.audio_track.visual_hold_s
            if beat.audio_track.pause_and_ponder:
                ponder_count += 1
                if beat.audio_track.visual_hold_s < 3.0:
                    _add(
                        findings,
                        "L02",
                        "ERROR",
                        f"pause_and_ponder=True requires visual_hold_s >= 3.0s "
                        f"(got {beat.audio_track.visual_hold_s:.2f}s).",
                        scene_id=scene.scene_id,
                        beat_id=beat.beat_id,
                    )

    total_time_s = total_speech_s + total_silence_s
    overall_wpm = (total_words / (total_time_s / 60.0)) if total_time_s > 0 else 0.0
    active_wpm = (total_words / (total_speech_s / 60.0)) if total_speech_s > 0 else 0.0
    silence_ratio = (total_silence_s / total_time_s) if total_time_s > 0 else 0.0

    # Overall WPM: ERROR outside [150, 200], WARNING outside [165, 185]
    if overall_wpm < 150.0 or overall_wpm > 200.0:
        _add(
            findings,
            "L02",
            "ERROR",
            f"Overall WPM {overall_wpm:.1f} outside hard bounds [150, 200].",
        )
    elif overall_wpm < 165.0 or overall_wpm > 185.0:
        _add(
            findings,
            "L02",
            "WARNING",
            f"Overall WPM {overall_wpm:.1f} outside 3b1b target band [165, 185].",
        )

    # Active WPM: ERROR outside [165, 220], WARNING outside [185, 200]
    if active_wpm < 165.0 or active_wpm > 220.0:
        _add(
            findings,
            "L02",
            "ERROR",
            f"Active WPM {active_wpm:.1f} outside hard bounds [165, 220].",
        )
    elif active_wpm < 185.0 or active_wpm > 200.0:
        _add(
            findings,
            "L02",
            "WARNING",
            f"Active WPM {active_wpm:.1f} outside 3b1b target band [185, 200].",
        )

    # Silence ratio: ERROR < 0.08 or > 0.25; WARNING outside [0.10, 0.15] (or 0.18 dense math)
    upper_warn = 0.18 if storyboard.pacing_profile.dense_math_mode else 0.15
    if silence_ratio < 0.08 or silence_ratio > 0.25:
        _add(
            findings,
            "L02",
            "ERROR",
            f"Silence ratio {silence_ratio:.3f} outside hard bounds [0.08, 0.25].",
        )
    elif silence_ratio < 0.10 or silence_ratio > upper_warn:
        _add(
            findings,
            "L02",
            "WARNING",
            f"Silence ratio {silence_ratio:.3f} outside target band [0.10, {upper_warn:.2f}].",
        )

    if not storyboard.is_vertical_slice and ponder_count == 0:
        _add(
            findings,
            "L02",
            "WARNING",
            "Full lecture has 0 pause_and_ponder beats; add at least one >= 3.0s reflection pause.",
        )

    return total_words, overall_wpm, active_wpm, silence_ratio


def _check_l03_l04_text_hygiene(
    storyboard: DirectorStoryboard,
    findings: list[LintFinding],
) -> None:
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

            stripped = strip_spoken_tags(_LONG_PAUSE_RE.sub(" ", spoken))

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
    for scene in storyboard.scenes:
        if scene.act == "act1_hook" and cumulative_words < 150 and scene.new_technical_terms:
            _add(
                findings,
                "L05",
                "ERROR",
                f"act1_hook introduces technical terms {scene.new_technical_terms} within the "
                "first 150 spoken words; keep opening jargon-free.",
                scene_id=scene.scene_id,
            )
        for beat in scene.beats:
            cumulative_words += count_spoken_words(beat.audio_track.spoken_text)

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

        if scene.act == "act1_hook":
            if scene.introduces_formalism:
                _add(
                    findings,
                    "L06",
                    "ERROR",
                    "act1_hook scene must have introduces_formalism=False.",
                    scene_id=scene.scene_id,
                )
            for beat in scene.beats:
                if beat.visual_track.display_latex:
                    _add(
                        findings,
                        "L06",
                        "ERROR",
                        "act1_hook beat must have zero display_latex equations.",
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
        missing_acts = sorted(_REQUIRED_FULL_LECTURE_ACTS - seen_acts)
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
) -> None:
    for sym, entry in storyboard.symbol_palette.items():
        canonical_hex = CANONICAL_3B1B_PALETTE.get(entry.color_name)
        if canonical_hex and entry.hex.upper() != canonical_hex.upper():
            _add(
                findings,
                "L09",
                "WARNING",
                f"symbol_palette[{sym!r}] hex {entry.hex} differs from canonical "
                f"{entry.color_name} ({canonical_hex}).",
            )

    figures_by_id = {fig.fig_id: fig for fig in knowledge.figures} if knowledge is not None else {}

    for scene in storyboard.scenes:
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


def lint_storyboard_data(
    raw_data: Any,
    *,
    workspace: Path,
    strict: bool = False,
) -> StoryboardLintReport:
    """Run all 10 deterministic rules (`L01`-`L10`) over parsed storyboard JSON."""
    findings: list[LintFinding] = []
    knowledge, figure_policy, math_engine = _load_workspace_context(workspace, findings)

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

    _check_l01_provenance(storyboard, knowledge, findings)
    total_words, overall_wpm, active_wpm, silence_ratio = _check_l02_pacing(storyboard, findings)
    _check_l03_l04_text_hygiene(storyboard, findings)
    words_per_new_term = _check_l05_terms_and_opening(storyboard, total_words, findings)
    first_formalism_pct = _check_l06_act_inversion(storyboard, findings)
    total_chunks = _check_l07_chunks(storyboard, findings)
    _check_l08_anchors_and_assets(storyboard, findings)
    _check_l09_visual_and_copyright(storyboard, knowledge, figure_policy, findings)
    _check_l10_math_dry_run(storyboard, math_engine, findings)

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
    except (OSError, json.JSONDecodeError) as exc:
        return 2, None, f"Failed to read/parse storyboard JSON: {exc}"

    report = lint_storyboard_data(raw_data, workspace=workspace, strict=strict)
    report_path = workspace / "02_pedagogy" / "storyboard_lint_report.json"
    save_json_atomic(report_path, report)

    exit_code = 0 if report.passed else 1
    return exit_code, report, None


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lint_storyboard.py",
        description="Stage 2 deterministic storyboard linter (rules L01-L10).",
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
        "--strict",
        action="store_true",
        help="Fail with exit code 1 on warnings as well as errors.",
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
