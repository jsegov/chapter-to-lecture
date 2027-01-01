"""100% offline mocked tests for Phase 2 Wave 2-C / Milestone 2D (`critic_audit.py`).

Covers all assertions from Spec 2 §2.1 (Gate 1 H4 `visual_dynamism` floor = `2.51/4.0`),
§6.1-§6.4, and §7.3 with zero live Gemini API calls (`$0.00` spend, `GEMINI_API_KEY` unset):
  1. Stage 3.5 Ear Check: DSP `tts_align.measure_split_rms_dbfs` (`<= -36.0 dBFS`) + Check #4b
     boundary guard (`<= 0.60s`) fused with mocked `gemini-helium` `content_layers=["AUDIO"]`
     (`thinking_level="low"`), TTS-vs-script separation, and strict `natural_breath` filtering.
  2. Stage 4.5 Tiered Screening: single Files API upload reused across Tier 0 (12 atomic
     questions + Gate 1 H4 `< 2.51` floor), Tier 1a/1b/1c (STATIC LOW + FIXED `thinking_level`
     + identical `system_instruction` & URI + `BookMemory.learner_profile` closed-book quiz +
     3-persona visual honesty & anti-pause lock), and Tier 2 (`STATIC HIGH 2fps`,
     `thinking_level="low"`).
  3. `extract_ast_zoom_windows()`: catches `TracedPath`, `MoveAlongPath`, `trace_route`,
     `route_mobject`, `SafeAxes`, `SafeBarChart`, `mpl_chart`, dense D2 (`>= 5`), dense HTML
     (`> 45` words), Tier-B `WebScene`, and Tier-1 `visual_sync` timestamps with risk capping.
  4. Dual-Order (`AB` + `BA`) Template A/B Self-Play: neutralizes synthetic `+26pp` Clip B
     recency bias, auto-picks on order agreement or `P_debiased >= 0.70`, and escalates close
     margins (`|P_A - P_B| < 0.20`) to a single `gemini-helium` (`low` thinking) synthesis call.
  5. All 4 locked Neuro-Symbolic & Anti-Goodhart Guardrails:
     - `verify_ocr_finding_against_sources()` (suppresses `"personas"` / `"1."` hallucinations,
       passes real typos across `scene.py`, storyboard, HTML, and D2)
     - `enforce_temporal_persistence()` (downgrades `0.0s`/`0.5s` mid-morph ghost from `HIGH` to
       `LOW` advisory while preserving `>= 1.0s` defects and short audio splices)
     - `protect_pedagogical_invariants()` (suppresses `pacing_advisory` overlapping
       `pause_and_ponder=True`, formula double-read, operational scale calibration, and `[GREAT]`
       using `assemble.ReconciledTimeline` and storyboard fallback)
     - `write_cp2_digest()` (`<= 45` lines even under stress load, objective vs advisory split)
  6. Stage 6 Final Sanity (`run_final_sanity`), `CriticAuditReport` schema round-trip, and CLI.
"""

from __future__ import annotations

import io
import json
import math
import struct
import sys
import wave
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import assemble
import critic_audit
import gemini_qa
import schemas


@pytest.fixture(autouse=True)
def _isolate_no_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee zero ambient GEMINI_API_KEY in all offline critic-loop tests."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


# ---------------------------------------------------------------------------
# Deterministic Synthetic Audio, Workspace & Mock Client Fixtures
# ---------------------------------------------------------------------------


def _make_pcm16_wav_bytes(
    duration_s: float,
    *,
    sample_rate: int = 24_000,
    segments: list[tuple[float, float, float]] | None = None,
) -> bytes:
    """Create a 16-bit mono PCM WAV with specified ``(start_s, end_s, amplitude_0_to_1)`` tones."""
    nframes = max(1, round(duration_s * sample_rate))
    buf = io.BytesIO()
    samples = [0] * nframes
    for s0, s1, amp in segments or []:
        lo = max(0, round(s0 * sample_rate))
        hi = min(nframes, round(s1 * sample_rate))
        peak = max(0.0, min(0.99, amp)) * 32767.0
        for i in range(lo, hi):
            samples[i] = int(peak * math.sin(2.0 * math.pi * 440.0 * (i / sample_rate)))
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{nframes}h", *samples))
    return buf.getvalue()


def _make_sample_storyboard() -> schemas.DirectorStoryboard:
    """Create a realistic multi-scene storyboard exercising Pause & Ponder, formulas, scale & assets."""
    dense_html_body = " ".join(f"word{i}" for i in range(60))
    return schemas.DirectorStoryboard(
        book_id="evals_ai_eng",
        chapter_id="ch04_reliability",
        lesson_id="ch04_human_agreement",
        title="Why Raw Agreement Lies: Cohen's Kappa and Rubric Calibration",
        running_example="Real-Estate Investor Duplex assistant audit",
        target_duration_sec=180,
        pronunciation_glossary={"Koch": "Coke", "kappa": "KAP-uh"},
        scenes=[
            schemas.StoryboardScene(
                scene_id="scene_01_paradox",
                scene_index=1,
                act="act1_hook",
                title="The 80% Agreement Paradox",
                chapter_marker_label="The 80% Paradox",
                visual_modality="manim_diagram",
                estimated_duration_sec=60.0,
                new_technical_terms=["chance agreement", "skew paradox"],
                active_palette_keys=["BLUE", "YELLOW"],
                source_grounding=schemas.SourceGrounding(source_pages=[1, 2]),
                canvas_entry_state="Clean chalkboard stage",
                canvas_exit_state="Duplex agreement confusion grid",
                assets=[
                    schemas.AssetSpec(
                        asset_id="rubric_d2",
                        producer="d2_diagram",
                        spec={"d2_source": "a -> b\nb -> c\nc -> d\nd -> e\ne -> f"},
                        expected_anchors=["a", "b", "c"],
                        expected_routes=["r1", "r2", "r3"],
                    ),
                    schemas.AssetSpec(
                        asset_id="sparse_d2",
                        producer="d2_diagram",
                        spec={"d2_source": "x -> y"},
                        expected_anchors=["x", "y"],
                        expected_routes=["r1"],
                    ),
                    schemas.AssetSpec(
                        asset_id="dense_card",
                        producer="html_card",
                        template="trace_review_card",
                        spec={"title": "Trace Audit", "body": dense_html_body},
                    ),
                    schemas.AssetSpec(
                        asset_id="terse_card",
                        producer="html_card",
                        template="code_card",
                        spec={"title": "Short", "body": "Only five short words here"},
                    ),
                ],
                audio_manifest_ref="03_audio/scene_01_paradox_audio_manifest.json",
                beats=[
                    schemas.StoryboardBeat(
                        beat_id="s01_b01",
                        tts_chunk_id="s01_chunk_01",
                        pedagogical_intent="Hook with Notion production eval failure",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text=(
                                "When Notion shipped an AI assistant, raw agreement looked fine "
                                "until edge failures piled up on real user queries."
                            ),
                            caption_text="Raw agreement hid silent assistant failures.",
                            estimated_speech_sec=15.0,
                            visual_hold_s=0.0,
                        ),
                        visual_track=schemas.BeatVisualTrack(
                            on_screen_text_max_words=10,
                            asset_refs=["rubric_d2"],
                            visual_events=[
                                schemas.VisualEvent(trigger="beat_start", action="Show diagram")
                            ],
                        ),
                    ),
                    schemas.StoryboardBeat(
                        beat_id="s01_b02",
                        tts_chunk_id="s01_chunk_01",
                        pedagogical_intent="Pause and ponder whether 80% agreement is trustworthy",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text=(
                                "Pause for a moment: if two raters agree eighty percent of the "
                                "time, can we trust the rubric?"
                            ),
                            caption_text="Pause: is 80% raw agreement trustworthy?",
                            estimated_speech_sec=12.0,
                            visual_hold_s=3.5,
                            pause_and_ponder=True,
                        ),
                        visual_track=schemas.BeatVisualTrack(
                            on_screen_text_max_words=8,
                            asset_refs=["dense_card"],
                            visual_events=[
                                schemas.VisualEvent(trigger="beat_start", action="Hold question")
                            ],
                        ),
                    ),
                    schemas.StoryboardBeat(
                        beat_id="s01_b03",
                        tts_chunk_id="s01_chunk_02",
                        pedagogical_intent="Ordinary transition beat for pacing comparison",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text="Now let us check what happens on the investor duplex.",
                            caption_text="Inspecting the investor duplex trace.",
                            estimated_speech_sec=29.5,
                            visual_hold_s=0.0,
                        ),
                        visual_track=schemas.BeatVisualTrack(
                            on_screen_text_max_words=8,
                            asset_refs=["terse_card"],
                            visual_events=[
                                schemas.VisualEvent(trigger="beat_start", action="Show duplex")
                            ],
                        ),
                    ),
                ],
            ),
            schemas.StoryboardScene(
                scene_id="scene_02_kappa_scale",
                scene_index=2,
                act="act4_formalism_reveal",
                title="Cohen's Kappa Formula and Operational Scale",
                chapter_marker_label="Kappa & Scale",
                visual_modality="manim_chart",
                estimated_duration_sec=60.0,
                introduces_formalism=True,
                new_technical_terms=["Cohen's kappa", "Landis and Koch scale"],
                active_palette_keys=["BLUE", "GREEN", "YELLOW"],
                source_grounding=schemas.SourceGrounding(source_pages=[3, 4]),
                canvas_entry_state="Confusion table",
                canvas_exit_state="Reliability ruler",
                assets=[
                    schemas.AssetSpec(
                        asset_id="skew_plot",
                        producer="mpl_chart",
                        spec={"title": "Skew vs Kappa", "x": [0.5, 0.9], "y": [0.8, 0.25]},
                    )
                ],
                audio_manifest_ref="03_audio/scene_02_kappa_scale_audio_manifest.json",
                beats=[
                    schemas.StoryboardBeat(
                        beat_id="s02_b01",
                        tts_chunk_id="s02_chunk_01",
                        pedagogical_intent="Formula double-read of Cohen's kappa in plain English",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text=(
                                "Let's read the formula symbol by symbol in plain English: "
                                "kappa equals observed agreement minus chance agreement, divided "
                                "by the remaining headroom."
                            ),
                            caption_text="Kappa = (p_o - p_e) / (1 - p_e).",
                            estimated_speech_sec=28.0,
                            visual_hold_s=2.0,
                        ),
                        visual_track=schemas.BeatVisualTrack(
                            on_screen_text_max_words=10,
                            active_equation_lines=1,
                            display_latex=[
                                schemas.DisplayEquationRef(
                                    latex=r"\kappa = \frac{p_o - p_e}{1 - p_e}"
                                )
                            ],
                            asset_refs=["skew_plot"],
                            visual_events=[
                                schemas.VisualEvent(trigger="beat_start", action="Write equation")
                            ],
                        ),
                    ),
                    schemas.StoryboardBeat(
                        beat_id="s02_b02",
                        tts_chunk_id="s02_chunk_02",
                        pedagogical_intent="Operational scale calibration walkthrough (Landis & Koch)",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text=(
                                "Walk down the reliability ruler slowly: zero point four to six "
                                "is moderate, zero point six is the judge floor, and zero point "
                                "eight is the high-stakes bar per Landis and Koch."
                            ),
                            caption_text="Scale bands: 0.40-0.60 moderate, 0.60 judge floor.",
                            estimated_speech_sec=28.0,
                            visual_hold_s=2.0,
                        ),
                        visual_track=schemas.BeatVisualTrack(
                            on_screen_text_max_words=12,
                            visual_events=[
                                schemas.VisualEvent(trigger="beat_start", action="Reveal ruler")
                            ],
                        ),
                    ),
                ],
            ),
            schemas.StoryboardScene(
                scene_id="scene_03_web_replay",
                scene_index=3,
                act="act5_scale_nuance",
                title="Live Eval Harness Replay",
                chapter_marker_label="Eval Replay",
                visual_modality="web_scene",
                scene_engine="web",
                web_scene_template="custom",
                estimated_duration_sec=40.0,
                active_palette_keys=["BLUE", "GREEN"],
                source_grounding=schemas.SourceGrounding(source_pages=[5]),
                canvas_entry_state="Web replay stage",
                canvas_exit_state="Final summary",
                audio_manifest_ref="03_audio/scene_03_web_replay_audio_manifest.json",
                beats=[
                    schemas.StoryboardBeat(
                        beat_id="s03_b01",
                        tts_chunk_id="s03_chunk_01",
                        pedagogical_intent="Replay real model predictions on trace table",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text="Watch the live trace harness replay each verdict.",
                            caption_text="Live trace harness replay.",
                            estimated_speech_sec=40.0,
                            visual_hold_s=0.0,
                        ),
                        visual_track=schemas.BeatVisualTrack(
                            on_screen_text_max_words=6,
                            visual_events=[
                                schemas.VisualEvent(trigger="beat_start", action="Play web replay")
                            ],
                        ),
                    )
                ],
            ),
        ],
    )


def _make_sample_book_memory() -> schemas.BookMemory:
    return schemas.BookMemory(
        book_id="evals_ai_eng",
        book_title="AI Engineering Evals",
        learner_profile=schemas.LearnerProfile(
            background_level="practitioner_engineer",
            goal="engineering_application",
            known_concepts=["precision", "recall", "confusion matrix"],
            focus_requests=["rubric calibration"],
        ),
    )


def _write_workspace_fixtures(
    tmp_path: Path,
    *,
    hot_split: bool = False,
    boundary_violation: bool = False,
) -> tuple[Path, schemas.DirectorStoryboard, schemas.BookMemory]:
    """Populate a complete offline chapter workspace with audio WAVs, manifests, scenes & draft MP4."""
    book_dir = tmp_path / "book"
    ws = book_dir / "ch04_reliability"
    (ws / "02_pedagogy").mkdir(parents=True, exist_ok=True)
    (ws / "03_audio" / "scene_01_paradox").mkdir(parents=True, exist_ok=True)
    (ws / "03_audio" / "scene_02_kappa_scale").mkdir(parents=True, exist_ok=True)
    (ws / "03_audio" / "scene_03_web_replay").mkdir(parents=True, exist_ok=True)
    (ws / "04_scenes" / "scene_01_paradox" / "assets").mkdir(parents=True, exist_ok=True)
    (ws / "04_scenes" / "scene_02_kappa_scale" / "assets").mkdir(parents=True, exist_ok=True)
    (ws / "05_output").mkdir(parents=True, exist_ok=True)

    sb = _make_sample_storyboard()
    bm = _make_sample_book_memory()
    schemas.save_book_memory(bm, book_dir / "book_memory.json")
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", sb)

    # Chunk 1 in scene_01 spans two beats (s01_b01 -> s01_b02) with split at 1.0s
    # If hot_split=True, place loud tone right across t=1.0s (> -36 dBFS); else silence valley.
    if hot_split:
        c1_segments = [(0.0, 2.0, 0.5)]  # loud right through split_s=1.0s (~ -6 dBFS!)
    else:
        c1_segments = [(0.05, 0.85, 0.4), (1.15, 1.95, 0.4)]  # silent around 1.0s (-120 dBFS)

    c1_wav = ws / "03_audio" / "scene_01_paradox" / "aaaa1111bbbb2222.wav"
    c1_wav.write_bytes(_make_pcm16_wav_bytes(2.0, segments=c1_segments))
    (ws / "03_audio" / "scene_01_paradox" / "aaaa1111bbbb2222.qa.json").write_text(
        json.dumps(
            {
                "passed": not boundary_violation,
                "head_active_speech_s": 0.0,
                "tail_active_speech_s": 0.85 if boundary_violation else 0.12,
            }
        ),
        encoding="utf-8",
    )

    c2_wav = ws / "03_audio" / "scene_01_paradox" / "cccc3333dddd4444.wav"
    c2_wav.write_bytes(_make_pcm16_wav_bytes(1.5, segments=[(0.1, 1.4, 0.3)]))
    (ws / "03_audio" / "scene_01_paradox" / "cccc3333dddd4444.qa.json").write_text(
        json.dumps({"passed": True, "head_active_speech_s": 0.05, "tail_active_speech_s": 0.08}),
        encoding="utf-8",
    )

    m1 = schemas.SceneAudioManifest(
        scene_id="scene_01_paradox",
        total_frames=1800,
        total_scene_duration_s=60.0,
        beats=[
            schemas.BeatAudioTiming(
                beat_id="s01_b01",
                tts_chunk_id="s01_chunk_01",
                audio_file="03_audio/scene_01_paradox/aaaa1111bbbb2222.wav",
                chunk_audio_start_s=0.0,
                chunk_audio_end_s=1.0,
                timeline_start_s=0.0,
                speech_start_s=0.0,
                speech_end_s=15.0,
                visual_hold_s=0.0,
                pause_and_ponder=False,
                timeline_end_s=15.0,
                spoken_text=sb.scenes[0].beats[0].audio_track.spoken_text,
                caption_text=sb.scenes[0].beats[0].audio_track.caption_text,
            ),
            schemas.BeatAudioTiming(
                beat_id="s01_b02",
                tts_chunk_id="s01_chunk_01",
                audio_file="03_audio/scene_01_paradox/aaaa1111bbbb2222.wav",
                chunk_audio_start_s=1.0,
                chunk_audio_end_s=2.0,
                timeline_start_s=15.0,
                speech_start_s=15.0,
                speech_end_s=27.0,
                visual_hold_s=3.5,
                pause_and_ponder=True,
                timeline_end_s=30.5,
                spoken_text=sb.scenes[0].beats[1].audio_track.spoken_text,
                caption_text=sb.scenes[0].beats[1].audio_track.caption_text,
            ),
            schemas.BeatAudioTiming(
                beat_id="s01_b03",
                tts_chunk_id="s01_chunk_02",
                audio_file="03_audio/scene_01_paradox/cccc3333dddd4444.wav",
                chunk_audio_start_s=0.0,
                chunk_audio_end_s=1.5,
                timeline_start_s=30.5,
                speech_start_s=30.5,
                speech_end_s=60.0,
                visual_hold_s=0.0,
                pause_and_ponder=False,
                timeline_end_s=60.0,
                spoken_text=sb.scenes[0].beats[2].audio_track.spoken_text,
                caption_text=sb.scenes[0].beats[2].audio_track.caption_text,
            ),
        ],
    )
    schemas.save_json_atomic(ws / "03_audio" / "scene_01_paradox_audio_manifest.json", m1)

    s2_wav = ws / "03_audio" / "scene_02_kappa_scale" / "eeee5555ffff6666.wav"
    s2_wav.write_bytes(_make_pcm16_wav_bytes(1.0, segments=[(0.1, 0.9, 0.25)]))
    m2 = schemas.SceneAudioManifest(
        scene_id="scene_02_kappa_scale",
        total_frames=1800,
        total_scene_duration_s=60.0,
        beats=[
            schemas.BeatAudioTiming(
                beat_id="s02_b01",
                tts_chunk_id="s02_chunk_01",
                audio_file="03_audio/scene_02_kappa_scale/eeee5555ffff6666.wav",
                chunk_audio_start_s=0.0,
                chunk_audio_end_s=0.5,
                timeline_start_s=0.0,
                speech_start_s=0.0,
                speech_end_s=28.0,
                visual_hold_s=2.0,
                pause_and_ponder=False,
                timeline_end_s=30.0,
                spoken_text=sb.scenes[1].beats[0].audio_track.spoken_text,
                caption_text=sb.scenes[1].beats[0].audio_track.caption_text,
            ),
            schemas.BeatAudioTiming(
                beat_id="s02_b02",
                tts_chunk_id="s02_chunk_02",
                audio_file="03_audio/scene_02_kappa_scale/eeee5555ffff6666.wav",
                chunk_audio_start_s=0.5,
                chunk_audio_end_s=1.0,
                timeline_start_s=30.0,
                speech_start_s=30.0,
                speech_end_s=58.0,
                visual_hold_s=2.0,
                pause_and_ponder=False,
                timeline_end_s=60.0,
                spoken_text=sb.scenes[1].beats[1].audio_track.spoken_text,
                caption_text=sb.scenes[1].beats[1].audio_track.caption_text,
            ),
        ],
    )
    schemas.save_json_atomic(ws / "03_audio" / "scene_02_kappa_scale_audio_manifest.json", m2)

    # Scene Python files with real AST triggers + one real typo ("calibraton")
    (ws / "04_scenes" / "scene_01_paradox" / "scene.py").write_text(
        """
class Scene01Paradox:
    def construct(self):
        self.sync.begin_beat("s01_b01")
        label = Text("Rubric calibraton check")
        dot = Dot()
        trail = TracedPath(dot.get_center)
        self.play(MoveAlongPath(dot, route))
        self.trace_route(card, "r1")
        self.sync.begin_beat("s01_b03")
        rm = card.route_mobject("r2")
""",
        encoding="utf-8",
    )
    (ws / "04_scenes" / "scene_02_kappa_scale" / "scene.py").write_text(
        """
class Scene02Kappa:
    def construct(self):
        self.sync.begin_beat("s02_b01")
        ax = SafeAxes(x_range=[0, 1, 0.2], y_range=[0, 1, 0.2])
        self.sync.begin_beat("s02_b02")
        bars = SafeBarChart(values=[0.4, 0.6, 0.8])
""",
        encoding="utf-8",
    )
    (ws / "04_scenes" / "scene_01_paradox" / "assets" / "rubric_d2.d2").write_text(
        "a: Input Trace\nb: Rubric Gate\na -> b\nb -> c\nc -> d\nd -> e\ne -> f\n",
        encoding="utf-8",
    )
    (ws / "04_scenes" / "scene_01_paradox" / "assets" / "dense_card.html").write_text(
        "<html><body><div>Real HTML card with typo annotater_err</div></body></html>",
        encoding="utf-8",
    )

    # Synthetic draft & final MP4 bytes (offline mocked — never decoded by FFmpeg in unit tests)
    (ws / "05_output" / "lecture_draft.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42draft_bytes")
    (ws / "05_output" / "lecture_final.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42final_bytes")

    return ws, sb, bm


class MockCriticClient:
    """Offline mock Gemini v1beta client recording Files API, Decisions, and Helium calls."""

    def __init__(
        self,
        *,
        decision_responses: list[Any] | None = None,
        helium_responses: list[Any] | None = None,
    ) -> None:
        self._decision_responses = list(decision_responses or [])
        self._helium_responses = list(helium_responses or [])
        self.upload_calls: list[dict[str, Any]] = []
        self.decision_calls: list[dict[str, Any]] = []
        self.helium_calls: list[dict[str, Any]] = []

        self.files = SimpleNamespace(upload=self._upload, get=self._get_file)
        self.decisions = SimpleNamespace(create=self._create_decision)
        self.models = SimpleNamespace(generate_content=self._generate_content)

    def _upload(self, *, file: str, config: dict[str, Any] | None = None) -> Any:
        self.upload_calls.append({"file": file, "config": config})
        idx = len(self.upload_calls)
        mime = (config or {}).get("mime_type", "video/mp4")
        return SimpleNamespace(
            name=f"files/mock_{idx}",
            uri=f"https://generativelanguage.googleapis.com/v1beta/files/mock_{idx}",
            mime_type=mime,
            state="ACTIVE",
        )

    def _get_file(self, *, name: str) -> Any:
        return SimpleNamespace(
            name=name,
            uri=f"https://generativelanguage.googleapis.com/v1beta/{name}",
            state="ACTIVE",
        )

    def _create_decision(self, **kwargs: Any) -> Any:
        self.decision_calls.append(kwargs)
        idx = min(len(self.decision_calls) - 1, len(self._decision_responses) - 1)
        return self._decision_responses[idx]

    def _generate_content(self, **kwargs: Any) -> Any:
        self.helium_calls.append(kwargs)
        idx = min(len(self.helium_calls) - 1, len(self._helium_responses) - 1)
        return self._helium_responses[idx]


def _make_helium_response(
    model_obj: Any,
    *,
    prompt_tokens: int = 100_000,
    cached_tokens: int = 0,
    output_tokens: int = 1_200,
    thought_tokens: int = 800,
) -> Any:
    return SimpleNamespace(
        parsed=model_obj,
        text=model_obj.model_dump_json() if hasattr(model_obj, "model_dump_json") else None,
        usage_metadata=SimpleNamespace(
            prompt_token_count=prompt_tokens,
            cached_content_token_count=cached_tokens,
            candidates_token_count=output_tokens,
            thoughts_token_count=thought_tokens,
        ),
    )


def _make_tier0_decision_response(
    *,
    visual_dynamism: float = 3.05,
    visual_honesty: float = 3.2,
    hook_strength: float = 3.1,
    overrides: dict[str, float] | None = None,
    input_tokens: int = 150_000,
) -> Any:
    vals: dict[str, float] = {
        "has_unpacked_namedrop": 0.08,
        "has_book_or_chapter_plug": 0.02,
        "has_visual_readability_bug": 0.10,
        "has_audible_glitch": 0.05,
        "has_raw_ascii_math_leak": 0.01,
        "has_telegraphed_puzzle": 0.04,
        "formula_double_read_present": 0.95,
        "scale_calibration_unhurried": 0.92,
        "standalone_cold_outsider_clear": 0.94,
        "inline_preview_0_8s_clean": 0.96,
    }
    vals.update(overrides or {})
    answers: dict[str, Any] = {
        k: SimpleNamespace(type="noul", noul=v, confidence=0.95) for k, v in vals.items()
    }
    answers["visual_dynamism"] = SimpleNamespace(
        type="score", score=visual_dynamism, confidence=0.90
    )
    answers["visual_honesty_explanatory_ratio"] = SimpleNamespace(
        type="score", score=visual_honesty, confidence=0.90
    )
    answers["hook_first_30s_strength"] = SimpleNamespace(
        type="score", score=hook_strength, confidence=0.90
    )
    return SimpleNamespace(
        answers=answers,
        usage=SimpleNamespace(total_input_tokens=input_tokens, total_output_tokens=0),
    )


def _extract_thinking_level(call_kwargs: dict[str, Any]) -> str:
    cfg = call_kwargs["config"]
    tc = getattr(cfg, "thinking_config", None) or (
        cfg.get("thinking_config") if isinstance(cfg, dict) else None
    )
    val = getattr(tc, "thinking_level", None) or (
        tc.get("thinking_level") if isinstance(tc, dict) else None
    )
    raw = getattr(val, "value", val)
    return str(raw).upper()


def _extract_media_resolution(call_kwargs: dict[str, Any]) -> str:
    cfg = call_kwargs["config"]
    val = getattr(cfg, "media_resolution", None) or (
        cfg.get("media_resolution") if isinstance(cfg, dict) else None
    )
    raw = getattr(val, "value", val)
    return str(raw).upper()


def _extract_system_instruction(call_kwargs: dict[str, Any]) -> str:
    cfg = call_kwargs["config"]
    val = getattr(cfg, "system_instruction", None) or (
        cfg.get("system_instruction") if isinstance(cfg, dict) else None
    )
    return str(val or "")


def _extract_media_part_meta(call_kwargs: dict[str, Any]) -> dict[str, Any]:
    for item in call_kwargs["contents"]:
        file_data = getattr(item, "file_data", None) or (
            item.get("file_data") if isinstance(item, dict) else None
        )
        if file_data is not None:
            uri = getattr(file_data, "file_uri", None) or (
                file_data.get("file_uri") if isinstance(file_data, dict) else None
            )
            mp = getattr(item, "media_processing", None) or (
                item.get("media_processing") if isinstance(item, dict) else None
            )
            vm = getattr(item, "video_metadata", None) or (
                item.get("video_metadata") if isinstance(item, dict) else None
            )
            layers = None
            start_off = None
            end_off = None
            fps = None
            if vm is not None:
                raw_layers = getattr(vm, "content_layers", None) or (
                    vm.get("content_layers") if isinstance(vm, dict) else None
                )
                if raw_layers is not None:
                    layers = [str(getattr(x, "value", x)).upper() for x in raw_layers]
                start_off = getattr(vm, "start_offset", None) or (
                    vm.get("start_offset") if isinstance(vm, dict) else None
                )
                end_off = getattr(vm, "end_offset", None) or (
                    vm.get("end_offset") if isinstance(vm, dict) else None
                )
                fps = getattr(vm, "fps", None) or (vm.get("fps") if isinstance(vm, dict) else None)
            return {
                "uri": str(uri or ""),
                "media_processing": str(getattr(mp, "value", mp) or ""),
                "content_layers": layers,
                "start_offset": start_off,
                "end_offset": end_off,
                "fps": fps,
            }
    return {}


# ---------------------------------------------------------------------------
# 1. Stage 3.5 — Audio-Only Ear Check (DSP + Audio VLM Fusion + Breath Filter)
# ---------------------------------------------------------------------------


def test_stage35_ear_check_dsp_fusion_and_natural_breath_filter(tmp_path: Path) -> None:
    ws, sb, _ = _write_workspace_fixtures(tmp_path, hot_split=True, boundary_violation=True)

    ear_llm = critic_audit.EarCheckLlmOutput(
        issues=[
            # Overlaps with DSP hot split at ~15.0s -> should fuse cleanly into one verified HIGH!
            critic_audit.EarCheckIssueItem(
                issue_type="phoneme_splice_or_stutter",
                severity="HIGH",
                start_s=14.95,
                end_s=15.10,
                scene_id="scene_01_paradox",
                beat_id="s01_b01",
                tts_chunk_id="s01_chunk_01",
                heard_text="pau-",
                expected_text="Pause",
                summary="Clipped initial consonant at multi-beat splice",
                evidence="Audible click on beat transition",
            ),
            # TTS mispronunciation -> audio_defect + auto_fix_objective with glossary hint
            critic_audit.EarCheckIssueItem(
                issue_type="mispronunciation",
                severity="HIGH",
                start_s=95.0,
                end_s=96.0,
                scene_id="scene_02_kappa_scale",
                beat_id="s02_b02",
                tts_chunk_id="s02_chunk_02",
                heard_text="Cox",
                expected_text="Coke",
                suggested_glossary_entry="Koch: Coke",
                summary="Mispronounced 'Koch' as 'Cox'",
            ),
            # Scripted phrasing defect (NOT TTS flaw!) -> script_phrasing + hitl_cp2_advisory
            critic_audit.EarCheckIssueItem(
                issue_type="awkward_math_phrasing",
                severity="MED",
                start_s=92.0,
                end_s=93.5,
                scene_id="scene_02_kappa_scale",
                beat_id="s02_b02",
                tts_chunk_id="s02_chunk_02",
                heard_text="0.4 to 6",
                expected_text="0.4 to 0.6",
                summary="Ambiguous scripted math range '0.4 to 6' sounds like 6.0",
            ),
            # Organic breath -> MUST BE STRICTLY DISCARDED!
            critic_audit.EarCheckIssueItem(
                issue_type="natural_breath",
                severity="LOW",
                start_s=20.0,
                end_s=20.4,
                scene_id="scene_01_paradox",
                beat_id="s01_b02",
                summary="Soft organic inhale before Pause & Ponder",
            ),
        ]
    )

    client = MockCriticClient(
        helium_responses=[
            _make_helium_response(
                ear_llm,
                prompt_tokens=42_000,
                cached_tokens=0,
                output_tokens=600,
                thought_tokens=1_200,
            )
        ]
    )

    report = critic_audit.run_ear_check(ws, storyboard=sb, client=client)

    # Verify report persisted & validates against locked CriticAuditReport schema
    out_path = ws / "03_audio" / "ear_check_report.json"
    assert out_path.is_file()
    roundtrip = schemas.CriticAuditReport.model_validate_json(out_path.read_text(encoding="utf-8"))
    assert roundtrip == report
    assert report.stage == "ear_check"

    # Verify Files API uploaded once & Helium called on native audio/wav WITHOUT video_metadata
    # (live Gemini API rejects video_metadata on non-video MIME types like audio/wav!)
    assert len(client.upload_calls) == 1
    assert len(client.helium_calls) == 1
    meta = _extract_media_part_meta(client.helium_calls[0])
    assert meta["content_layers"] is None
    assert _extract_thinking_level(client.helium_calls[0]) == "LOW"

    # Verify prompt carried storyboard spoken_text and pronunciation_glossary
    prompt_text = str(client.helium_calls[0]["contents"][1])
    assert "Koch: Coke" in prompt_text
    assert "zero point four to six" in prompt_text

    # Verify natural_breath was strictly filtered out
    assert all("breath" not in f.summary.lower() for f in report.findings)
    assert all("natural_breath" not in f.evidence.lower() for f in report.findings)

    # Verify DSP hot split fused with VLM splice, Check #4b boundary caught, mispronunciation
    # mapped to audio_defect/auto_fix_objective, and awkward_math_phrasing mapped to script_phrasing
    by_cat = {f.category: [] for f in report.findings}
    for f in report.findings:
        by_cat[f.category].append(f)

    # 3 audio_defect findings: (1) fused DSP+VLM hot split, (2) DSP boundary 4b, (3) mispronunciation
    assert len(by_cat["audio_defect"]) == 3
    fused_splits = [f for f in by_cat["audio_defect"] if "split_rms_dbfs" in f.evidence]
    assert len(fused_splits) == 1
    assert "vlm_confirmed" in fused_splits[0].evidence
    assert fused_splits[0].severity == "HIGH"
    assert fused_splits[0].actionability == "auto_fix_objective"

    boundary_hits = [f for f in by_cat["audio_defect"] if "boundary_speech_4b" in f.evidence]
    assert len(boundary_hits) == 1
    assert "0.85" in boundary_hits[0].summary

    mispron = [f for f in by_cat["audio_defect"] if "Koch" in f.summary]
    assert len(mispron) == 1
    assert "Koch: Coke" in mispron[0].evidence
    assert mispron[0].actionability == "auto_fix_objective"

    assert len(by_cat["script_phrasing"]) == 1
    assert "0.4 to 6" in by_cat["script_phrasing"][0].summary
    assert by_cat["script_phrasing"][0].actionability == "hitl_cp2_advisory"

    # Verify 2027 billing telemetry recorded cleanly
    expected_cost = round((42_000 * 1.50 + (600 + 1_200) * 7.50) / 1_000_000.0, 6)
    assert report.cost_usd == pytest.approx(expected_cost, abs=1e-6)
    assert report.total_input_tokens == 42_000


def test_stage35_dsp_clean_audio_emits_zero_false_positives(tmp_path: Path) -> None:
    ws, sb, _ = _write_workspace_fixtures(tmp_path, hot_split=False, boundary_violation=False)
    report = critic_audit.run_ear_check(ws, storyboard=sb, skip_vlm=True)
    assert report.findings == []
    assert report.cost_usd == 0.0


# ---------------------------------------------------------------------------
# 2. Stage 4.5 — Tiered Screening, Fixed Thinking Cache Lock & Gate 1 H4 Floor
# ---------------------------------------------------------------------------


def test_stage45_draft_screen_tiered_cache_lock_h4_floor_and_guardrails(tmp_path: Path) -> None:
    ws, sb, bm = _write_workspace_fixtures(tmp_path)

    # Tier 0 returns visual_dynamism = 2.40 (< Gate 1 H4 locked floor 2.51!)
    t0_resp = _make_tier0_decision_response(visual_dynamism=2.40)

    t1a_resp = critic_audit.Tier1aWatchNotesOutput(
        findings=[
            # Hallucinated LOW-res typo NOT in source -> Guardrail 1 MUST suppress!
            critic_audit.Tier1aFindingItem(
                severity="HIGH",
                category="text_or_typo",
                start_s=10.0,
                end_s=14.0,
                scene_id="scene_01_paradox",
                beat_id="s01_b01",
                claimed_wrong_text="personas",
                summary='Typo "personas" instead of "raters" on title card',
            ),
            # Real typo present in scene_01_paradox/scene.py -> Guardrail 1 MUST verify!
            critic_audit.Tier1aFindingItem(
                severity="HIGH",
                category="text_or_typo",
                start_s=5.0,
                end_s=9.0,
                scene_id="scene_01_paradox",
                beat_id="s01_b01",
                claimed_wrong_text="calibraton",
                summary='Typo "calibraton" should be "calibration"',
            ),
            # Transient 0.5s mid-morph artifact -> Guardrail 2 MUST downgrade HIGH -> LOW!
            critic_audit.Tier1aFindingItem(
                severity="HIGH",
                category="visual_geometry",
                start_s=45.0,
                end_s=45.5,
                scene_id="scene_01_paradox",
                beat_id="s01_b03",
                summary="Brief green overlap ghost during mid-Create transition",
            ),
            # Tier-1 visual_sync timestamp -> auto-queued into Tier-2 AST zooms!
            critic_audit.Tier1aFindingItem(
                severity="MED",
                category="visual_sync",
                start_s=38.0,
                end_s=40.0,
                scene_id="scene_01_paradox",
                beat_id="s01_b03",
                summary="Audio arrow highlight leads route animation by 0.6s",
            ),
        ],
        protected_great_moments=[
            critic_audit.ProtectedGreatItem(
                start_s=62.0,
                end_s=75.0,
                scene_id="scene_02_kappa_scale",
                beat_id="s02_b01",
                summary="Plain-English headroom read of Cohen's kappa formula",
            )
        ],
    )

    t1b_resp = critic_audit.Tier1bQuizOutput(
        learner_background="practitioner_engineer",
        answers=[
            critic_audit.StudentQuizAnswerItem(
                question="What is Notion?",
                answered_from_video=False,
                gap_in_video="Notion's assistant architecture is namedropped without setup",
                start_s=2.0,
                end_s=10.0,
                scene_id="scene_01_paradox",
                beat_id="s01_b01",
                is_unpacked_namedrop=True,
            ),
            critic_audit.StudentQuizAnswerItem(
                question="Explain chance agreement.",
                answered_from_video=True,
                answer_summary="Chance agreement is expected agreement p_e under base rates.",
            ),
            critic_audit.StudentQuizAnswerItem(
                question="Explain Cohen's kappa.",
                answered_from_video=True,
                answer_summary="Normalized agreement above chance headroom.",
            ),
            critic_audit.StudentQuizAnswerItem(
                question="What is the operational judge floor?",
                answered_from_video=True,
                answer_summary="0.60 on the Landis and Koch scale.",
            ),
        ],
    )

    t1c_resp = critic_audit.Tier1cPersonasOutput(
        personas=[
            critic_audit.PersonaAuditItem(
                persona_name="Skeptical 3B1B Fan",
                findings=[
                    # Overlaps Pause & Ponder beat s01_b02 [15.0..30.5] -> Guardrail 3 suppresses!
                    critic_audit.PersonaFindingItem(
                        severity="MED",
                        category="pacing_advisory",
                        start_s=27.0,
                        end_s=30.0,
                        scene_id="scene_01_paradox",
                        beat_id="s01_b02",
                        summary="3.5s silence feels like a slow online course",
                    ),
                    # Ordinary beat s01_b03 [30.5..60.0] -> stays active advisory!
                    critic_audit.PersonaFindingItem(
                        severity="LOW",
                        category="pacing_advisory",
                        start_s=50.0,
                        end_s=54.0,
                        scene_id="scene_01_paradox",
                        beat_id="s01_b03",
                        summary="Could tighten transition into duplex reveal",
                    ),
                ],
            )
        ],
        plate_classifications=[
            critic_audit.PlateHonestyItem(
                scene_id="scene_01_paradox",
                start_s=0.0,
                end_s=15.0,
                plate_label="hero_1",
                classification="decorative_wallpaper",
            ),
            critic_audit.PlateHonestyItem(
                scene_id="scene_01_paradox",
                start_s=15.0,
                end_s=30.0,
                plate_label="hero_2",
                classification="decorative_wallpaper",
            ),
            critic_audit.PlateHonestyItem(
                scene_id="scene_02_kappa_scale",
                start_s=60.0,
                end_s=90.0,
                plate_label="kappa_plot",
                classification="explanatory",
            ),
        ],
    )

    t2_resp = critic_audit.Tier2ZoomOutput(
        findings=[
            critic_audit.Tier2ZoomFindingItem(
                severity="HIGH",
                category="visual_geometry",
                start_s=4.0,
                end_s=7.5,
                scene_id="scene_01_paradox",
                beat_id="s01_b01",
                summary="Route chamfer clips right border of rubric card by 6px",
            )
        ]
    )

    client = MockCriticClient(
        decision_responses=[t0_resp],
        helium_responses=[
            _make_helium_response(t1a_resp, prompt_tokens=140_000, cached_tokens=0),
            _make_helium_response(t1b_resp, prompt_tokens=141_000, cached_tokens=138_000),
            _make_helium_response(t1c_resp, prompt_tokens=141_500, cached_tokens=138_000),
            _make_helium_response(t2_resp, prompt_tokens=14_000, cached_tokens=0),
            _make_helium_response(critic_audit.Tier2ZoomOutput(), prompt_tokens=14_000),
            _make_helium_response(critic_audit.Tier2ZoomOutput(), prompt_tokens=14_000),
            _make_helium_response(critic_audit.Tier2ZoomOutput(), prompt_tokens=14_000),
        ],
    )

    report = critic_audit.run_draft_screen(
        ws,
        storyboard=sb,
        book_memory=bm,
        client=client,
        tier1_thinking_level="medium",
        max_zoom_clips=4,
    )

    # 1. Uploaded ONCE via Files API and reused across Tier 0, Tier 1a/1b/1c, and ALL Tier 2 zooms
    assert len(client.upload_calls) == 1
    assert len(client.decision_calls) == 1
    # Verify exact 13 atomic rubric questions in Tier 0 (10 binary noul incl. inline_preview_0_8s_clean + 3 score 0..4)
    q_sent = client.decision_calls[0]["questions"]
    assert len(q_sent) == 13
    assert sum(1 for q in q_sent.values() if q["type"] == "noul") == 10
    assert "inline_preview_0_8s_clean" in q_sent
    assert sum(1 for q in q_sent.values() if q["type"] == "score") == 3
    assert report.tier0_decisions["visual_dynamism"] == pytest.approx(2.40)
    assert any("2.51" in f.summary and "visual_dynamism" in f.summary for f in report.findings)

    # 2. Verify Tier 1a, 1b, 1c share IDENTICAL file_uri, system_instruction, STATIC, LOW, and thinking_level="MEDIUM"
    assert len(client.helium_calls) == 3 + len(report.ast_zoom_windows)
    assert 1 <= len(report.ast_zoom_windows) <= 4
    t1_calls = client.helium_calls[:3]
    t1_uris = {_extract_media_part_meta(c)["uri"] for c in t1_calls}
    t1_sys = {_extract_system_instruction(c) for c in t1_calls}
    t1_think = {_extract_thinking_level(c) for c in t1_calls}
    t1_res = {_extract_media_resolution(c) for c in t1_calls}
    t1_proc = {_extract_media_part_meta(c)["media_processing"] for c in t1_calls}
    assert len(t1_uris) == 1
    assert len(t1_sys) == 1 and next(iter(t1_sys)) == critic_audit.TIER1_SHARED_SYSTEM_INSTRUCTION
    assert t1_think == {"MEDIUM"}  # FIXED thinking_level across 1a/1b/1c!
    assert t1_res == {"MEDIA_RESOLUTION_LOW"}
    assert t1_proc == {"STATIC"}

    # Verify Pass 1b anchored to learner_profile & Pass 1c names all 3 personas + anti-pause lock
    p1b_text = str(t1_calls[1]["contents"][1])
    assert "practitioner_engineer" in p1b_text
    assert "confusion matrix" in p1b_text
    p1c_text = str(t1_calls[2]["contents"][1])
    for persona_name in critic_audit.LOCKED_THREE_PERSONAS:
        assert persona_name in p1c_text
    assert "Pause & Ponder" in p1c_text

    # 3. Verify EVERY Tier 2 zoom uses SAME URI, STATIC, HIGH, fps=2.0, offsets, and thinking_level="LOW"!
    t2_calls = client.helium_calls[3:]
    shared_uri = next(iter(t1_uris))
    for call in t2_calls:
        meta = _extract_media_part_meta(call)
        assert meta["uri"] == shared_uri
        assert meta["media_processing"] == "STATIC"
        assert _extract_media_resolution(call) == "MEDIA_RESOLUTION_HIGH"
        assert _extract_thinking_level(call) == "LOW"  # LOCKED LOW even when Tier 1 is MEDIUM!
        assert meta["fps"] == pytest.approx(2.0)
        assert meta["start_offset"] is not None and meta["end_offset"] is not None

    # 4. Verify metrics & cached token telemetry
    assert report.student_quiz_score == pytest.approx(75.0)
    assert len(report.student_quiz_gaps) == 1
    assert report.student_quiz_gaps[0].startswith("GAP IN VIDEO:")
    assert report.visual_honesty_decorative_pct == pytest.approx(66.67, abs=0.01)
    assert report.cached_input_tokens == 276_000
    assert report.total_input_tokens > report.cached_input_tokens

    # 5. Verify all 4 guardrails ran inside run_draft_screen
    by_summary = {f.summary: f for f in report.findings}
    hallucinated = by_summary['Typo "personas" instead of "raters" on title card']
    assert hallucinated.verified is False
    assert hallucinated.suppressed_reason == "unverified_lowres_ocr_hallucination"
    assert hallucinated.actionability == "hitl_cp2_advisory"

    real_typo = by_summary['Typo "calibraton" should be "calibration"']
    assert real_typo.verified is True
    assert real_typo.suppressed_reason is None
    assert real_typo.actionability == "auto_fix_objective"

    morph_ghost = by_summary["Brief green overlap ghost during mid-Create transition"]
    assert morph_ghost.severity == "LOW"
    assert morph_ghost.actionability == "hitl_cp2_advisory"

    pause_complaint = by_summary[
        "[Skeptical 3B1B Fan] 3.5s silence feels like a slow online course"
    ]
    assert pause_complaint.verified is False
    assert pause_complaint.suppressed_reason == "protected_pause_and_ponder"
    assert pause_complaint.actionability == "protected_keep"

    normal_pacing = by_summary["[Skeptical 3B1B Fan] Could tighten transition into duplex reveal"]
    assert normal_pacing.verified is True
    assert normal_pacing.suppressed_reason is None
    assert normal_pacing.actionability == "hitl_cp2_advisory"

    # 6. Verify CriticAuditReport & CP-2 digest artifacts on disk
    report_file = ws / "05_output" / "critic_audit_report.json"
    digest_file = ws / "05_output" / "critic_cp2_digest.md"
    assert report_file.is_file()
    assert digest_file.is_file()
    assert schemas.CriticAuditReport.model_validate_json(report_file.read_text("utf-8")) == report
    digest_lines = digest_file.read_text(encoding="utf-8").splitlines()
    assert len(digest_lines) <= 45


def test_tier0_visual_dynamism_h4_boundary_251(tmp_path: Path) -> None:
    """Gate 1 Hook H4 boundary check: 2.50 flags warning; 2.51 passes cleanly."""
    low_findings = critic_audit._evaluate_tier0_findings(
        {"visual_dynamism": 2.50}, stage="draft_tier0"
    )
    assert len(low_findings) == 1
    assert "2.51" in low_findings[0].summary

    pass_findings = critic_audit._evaluate_tier0_findings(
        {"visual_dynamism": 2.51}, stage="draft_tier0"
    )
    assert pass_findings == []


# ---------------------------------------------------------------------------
# 3. Tier 2 AST & Metadata Zoom Extractor (`extract_ast_zoom_windows`)
# ---------------------------------------------------------------------------


def test_extract_ast_zoom_windows_catches_all_triggers_and_caps(tmp_path: Path) -> None:
    ws, sb, _ = _write_workspace_fixtures(tmp_path)

    # Uncapped scan first to confirm every trigger class is detected
    all_windows = critic_audit.extract_ast_zoom_windows(
        ws,
        storyboard=sb,
        tier1_visual_sync_timestamps=[110.0],
        max_zoom_clips=10,
    )
    joined_reasons = " ".join(" ".join(w["reasons"]) for w in all_windows)
    for expected_token in (
        "ast:TracedPath",
        "ast:MoveAlongPath",
        "ast:trace_route",
        "ast:route_mobject",
        "ast:SafeAxes",
        "ast:SafeBarChart",
        "asset:mpl_chart:skew_plot",
        "asset:dense_d2:rubric_d2",
        "asset:dense_html:dense_card",
        "web_scene:tier_b_custom",
        "tier1:visual_sync@110.0s",
    ):
        assert expected_token in joined_reasons, f"Missing AST zoom trigger: {expected_token}"

    # Sparse D2 (< 5 anchors/routes) and terse HTML (<= 45 words) must NOT trigger zooms
    assert "sparse_d2" not in joined_reasons
    assert "terse_card" not in joined_reasons

    # Every interval must satisfy 20..30s duration and fps=2.0
    for w in all_windows:
        dur = w["end_s"] - w["start_s"]
        assert 20.0 <= dur <= 30.0
        assert w["fps"] == 2.0
        assert w["start_offset"].endswith("s") and w["end_offset"].endswith("s")

    # Capped to max_zoom_clips=2 -> returns top 2 risk windows sorted chronologically
    capped = critic_audit.extract_ast_zoom_windows(
        ws,
        storyboard=sb,
        tier1_visual_sync_timestamps=[110.0],
        max_zoom_clips=2,
    )
    assert len(capped) == 2
    assert capped[0]["start_s"] <= capped[1]["start_s"]


# ---------------------------------------------------------------------------
# 4. Dual-Order Position-Debiased Template A/B Self-Play (`AB` + `BA`)
# ---------------------------------------------------------------------------


def _make_ab_choice_response(p_clip1: float, p_clip2: float) -> Any:
    choice = "clip_1" if p_clip1 >= p_clip2 else "clip_2"
    ans = SimpleNamespace(
        type="choice",
        choice=choice,
        confidence=max(p_clip1, p_clip2),
        probabilities={"clip_1": p_clip1, "clip_2": p_clip2},
    )
    return SimpleNamespace(
        answers={
            "visual_craft": ans,
            "pedagogical_clarity": ans,
            "overall_winner": ans,
        },
        usage=SimpleNamespace(total_input_tokens=30_000, total_output_tokens=0),
    )


def test_ab_compare_neutralizes_26pp_clip_b_recency_bias(tmp_path: Path) -> None:
    """Synthetic +26pp Clip B recency bias flips naive AB to B, but AB+BA recovers true winner A."""
    clip_a = tmp_path / "variant_a.mp4"
    clip_b = tmp_path / "variant_b.mp4"
    clip_a.write_bytes(b"variant_a_bytes")
    clip_b.write_bytes(b"variant_b_bytes")

    # True quality: P_true(A)=0.72, P_true(B)=0.28.
    # Synthetic +26pp Position-2 recency bias:
    #   Order AB (Clip1=A, Clip2=B): P_AB(clip1=A)=0.46, P_AB(clip2=B)=0.54 -> naive AB picks B!
    #   Order BA (Clip1=B, Clip2=A): P_BA(clip1=B)=0.02, P_BA(clip2=A)=0.98 -> BA picks A!
    # Debiased: P_debiased(A) = 0.5*(0.46 + 0.98) = 0.72 >= 0.70 -> auto-picks A, 0 Helium calls!
    client = MockCriticClient(
        decision_responses=[
            _make_ab_choice_response(0.46, 0.54),
            _make_ab_choice_response(0.02, 0.98),
        ]
    )

    res = critic_audit.run_ab_template_compare(clip_a, clip_b, client=client)
    assert len(client.decision_calls) == 2
    assert len(client.helium_calls) == 0
    assert res.order_ab_winner == "B"
    assert res.order_ba_winner == "A"
    assert res.orders_agree is False
    assert res.p_debiased_a == pytest.approx(0.72, abs=1e-4)
    assert res.p_debiased_b == pytest.approx(0.28, abs=1e-4)
    assert res.position_bias_pp == pytest.approx(26.0, abs=0.1)
    assert res.winner == "A"
    assert res.decision_reason == "debiased_threshold_met"
    assert res.escalated_to_helium is False


def test_ab_compare_orders_agree_autopicks_without_helium(tmp_path: Path) -> None:
    clip_a = tmp_path / "a.mp4"
    clip_b = tmp_path / "b.mp4"
    clip_a.write_bytes(b"aaa")
    clip_b.write_bytes(b"bbb")

    # Both orders pick B even though P_debiased(B)=0.64 < 0.70 -> orders agree, no Helium call!
    client = MockCriticClient(
        decision_responses=[
            _make_ab_choice_response(0.32, 0.68),  # AB -> Clip2=B
            _make_ab_choice_response(0.60, 0.40),  # BA -> Clip1=B
        ]
    )
    res = critic_audit.run_ab_template_compare(clip_a, clip_b, client=client)
    assert res.orders_agree is True
    assert res.winner == "B"
    assert res.decision_reason == "orders_agree"
    assert res.escalated_to_helium is False
    assert len(client.helium_calls) == 0


def test_ab_compare_escalates_close_margin_to_single_helium_synthesis(tmp_path: Path) -> None:
    clip_a = tmp_path / "a.mp4"
    clip_b = tmp_path / "b.mp4"
    clip_a.write_bytes(b"aaa")
    clip_b.write_bytes(b"bbb")

    # True ~52/48 + +26pp Clip-2 bias: AB=(0.26, 0.74), BA=(0.22, 0.78)
    # P_debiased(A)=0.52, P_debiased(B)=0.48, margin=0.04 < 0.20 -> escalate to 1 Helium call!
    synth = critic_audit.AbSynthesisOutput(
        winner="hybrid",
        hybrid_recipe="Use Variant A's full-bleed stage width with Variant B's cyan callout pacing.",
        rationale="Both layouts excel on different axes; hybrid captures both.",
    )
    client = MockCriticClient(
        decision_responses=[
            _make_ab_choice_response(0.26, 0.74),
            _make_ab_choice_response(0.22, 0.78),
        ],
        helium_responses=[_make_helium_response(synth, prompt_tokens=20_000)],
    )
    res = critic_audit.run_ab_template_compare(
        clip_a, clip_b, context_prompt="30s cold open layout", client=client
    )
    assert res.escalated_to_helium is True
    assert res.decision_reason == "escalated_close_margin"
    assert res.margin == pytest.approx(0.04, abs=1e-4)
    assert res.winner == "hybrid"
    assert "Variant A" in (res.hybrid_recipe or "")
    assert len(client.helium_calls) == 1
    assert _extract_thinking_level(client.helium_calls[0]) == "LOW"


# ---------------------------------------------------------------------------
# 5. All 4 Locked Neuro-Symbolic & Anti-Goodhart Guardrails
# ---------------------------------------------------------------------------


def test_guardrail1_ocr_grep_suppresses_hallucinations_and_passes_real_typos(
    tmp_path: Path,
) -> None:
    ws, sb, _ = _write_workspace_fixtures(tmp_path)

    # Hallucinated "personas" (not in scene.py, storyboard, HTML, or D2)
    f_halluc_word = schemas.CriticFinding(
        finding_id="ocr_1",
        stage="draft_tier1",
        severity="HIGH",
        category="text_or_typo",
        start_s=10.0,
        end_s=13.0,
        scene_id="scene_01_paradox",
        summary='Typo "personas" should be "raters"',
        evidence='claimed_wrong_text="personas"',
        actionability="auto_fix_objective",
    )
    res_word = critic_audit.verify_ocr_finding_against_sources(f_halluc_word, ws, storyboard=sb)
    assert res_word.verified is False
    assert res_word.suppressed_reason == "unverified_lowres_ocr_hallucination"
    assert res_word.actionability == "hitl_cp2_advisory"

    # Hallucinated cropped "1." must NOT falsely match "schema_version": "1.0" or float 1.5!
    f_halluc_num = schemas.CriticFinding(
        finding_id="ocr_2",
        stage="draft_tier1",
        severity="HIGH",
        category="text_or_typo",
        start_s=10.0,
        end_s=13.0,
        scene_id="scene_01_paradox",
        summary='Cropped number "1." rendered on slide',
        evidence='claimed_wrong_text="1."',
        actionability="auto_fix_objective",
    )
    res_num = critic_audit.verify_ocr_finding_against_sources(f_halluc_num, ws, storyboard=sb)
    assert res_num.verified is False
    assert res_num.suppressed_reason == "unverified_lowres_ocr_hallucination"

    # Real typo in scene.py ("calibraton") -> passes verified + auto_fix_objective!
    f_real_py = schemas.CriticFinding(
        finding_id="ocr_3",
        stage="draft_tier1",
        severity="HIGH",
        category="text_or_typo",
        start_s=2.0,
        end_s=6.0,
        scene_id="scene_01_paradox",
        summary='Misspelled "calibraton" instead of "calibration"',
        evidence="Visible in scene header",
        actionability="hitl_cp2_advisory",
    )
    res_py = critic_audit.verify_ocr_finding_against_sources(f_real_py, ws, storyboard=sb)
    assert res_py.verified is True
    assert res_py.suppressed_reason is None
    assert res_py.actionability == "auto_fix_objective"
    assert "scene.py" in res_py.evidence

    # Real typo in rendered HTML asset ("annotater_err") -> passes verified!
    f_real_html = schemas.CriticFinding(
        finding_id="ocr_4",
        stage="draft_tier1",
        severity="MED",
        category="text_or_typo",
        start_s=16.0,
        end_s=20.0,
        scene_id="scene_01_paradox",
        summary='Typo "annotater_err" on HTML trace card',
        evidence="Card label",
        actionability="hitl_cp2_advisory",
    )
    res_html = critic_audit.verify_ocr_finding_against_sources(f_real_html, ws, storyboard=sb)
    assert res_html.verified is True
    assert res_html.actionability == "auto_fix_objective"
    assert "dense_card.html" in res_html.evidence


def test_guardrail2_temporal_persistence_downgrades_sub_1s_ghosts() -> None:
    single_frame = schemas.CriticFinding(
        finding_id="p_0",
        stage="draft_tier2_zoom",
        severity="HIGH",
        category="visual_geometry",
        start_s=105.0,
        end_s=105.0,
        summary="Single-frame morph ghost",
        evidence="t=105.0s",
        actionability="auto_fix_objective",
    )
    half_sec_ghost = schemas.CriticFinding(
        finding_id="p_1",
        stage="draft_tier2_zoom",
        severity="HIGH",
        category="visual_geometry",
        start_s=289.0,
        end_s=289.5,
        summary="0.5s mid-Create green bar overlap",
        evidence="t=289.0..289.5",
        actionability="auto_fix_objective",
    )
    persistent_clip = schemas.CriticFinding(
        finding_id="p_2",
        stage="draft_tier2_zoom",
        severity="HIGH",
        category="visual_geometry",
        start_s=287.0,
        end_s=290.5,
        summary="Persistent 3.5s border clip",
        evidence="t=287.0..290.5",
        actionability="auto_fix_objective",
    )
    short_audio_splice = schemas.CriticFinding(
        finding_id="p_3",
        stage="ear_check_3_5",
        severity="HIGH",
        category="audio_defect",
        start_s=15.0,
        end_s=15.05,
        summary="50ms hot audio splice must stay HIGH",
        evidence="split_rms_dbfs=-18.0",
        actionability="auto_fix_objective",
    )

    out = critic_audit.enforce_temporal_persistence(
        [single_frame, half_sec_ghost, persistent_clip, short_audio_splice]
    )
    assert out[0].severity == "LOW" and out[0].actionability == "hitl_cp2_advisory"
    assert out[1].severity == "LOW" and out[1].actionability == "hitl_cp2_advisory"
    assert out[2].severity == "HIGH" and out[2].actionability == "auto_fix_objective"
    assert out[3].severity == "HIGH" and out[3].actionability == "auto_fix_objective"

    # Endpoint confirmation overrides <1.0s downgrade when confirmed at t-0.5s & t+0.5s
    confirmed = critic_audit.enforce_temporal_persistence(
        [half_sec_ghost], endpoint_confirm_fn=lambda f: f.finding_id == "p_1"
    )
    assert confirmed[0].severity == "HIGH"


def test_guardrail3_protect_pedagogical_invariants_with_reconciled_timeline(
    tmp_path: Path,
) -> None:
    ws, sb, _ = _write_workspace_fixtures(tmp_path)

    # Construct a real assemble.ReconciledTimeline with Pause & Ponder, Double-Read, Scale beats
    def _dummy_probe(dur_s: float) -> assemble.VideoStreamProbe:
        return assemble.VideoStreamProbe(
            path=ws / "05_output" / "lecture_draft.mp4",
            codec_name="h264",
            profile="high",
            pix_fmt="yuv420p",
            width=854,
            height=480,
            r_frame_rate="15/1",
            fps=15.0,
            time_base="1/15360",
            color_primaries="bt709",
            nb_frames=int(dur_s * 15),
            duration_s=dur_s,
            has_audio=False,
        )

    m1 = schemas.SceneAudioManifest.model_validate_json(
        (ws / "03_audio" / "scene_01_paradox_audio_manifest.json").read_text("utf-8")
    )
    m2 = schemas.SceneAudioManifest.model_validate_json(
        (ws / "03_audio" / "scene_02_kappa_scale_audio_manifest.json").read_text("utf-8")
    )

    def _rbeats(manifest: schemas.SceneAudioManifest) -> list[assemble.ReconciledBeat]:
        return [
            assemble.ReconciledBeat(
                beat_id=b.beat_id,
                tts_chunk_id=b.tts_chunk_id,
                audio_file=b.audio_file,
                style_cue=b.style_cue,
                chunk_audio_start_s=b.chunk_audio_start_s or 0.0,
                chunk_audio_end_s=b.chunk_audio_end_s or 1.0,
                chunk_rms_dbfs=-20.0,
                planned_timeline_start_s=b.timeline_start_s,
                planned_timeline_end_s=b.timeline_end_s,
                effective_timeline_start_s=b.timeline_start_s,
                effective_timeline_end_s=b.timeline_end_s,
                effective_speech_start_s=b.speech_start_s,
                effective_speech_end_s=b.speech_end_s,
                visual_hold_s=b.visual_hold_s,
                pause_and_ponder=b.pause_and_ponder,
                overrun_s=0.0,
                delta_s=0.0,
                spoken_text=b.spoken_text,
                caption_text=b.caption_text,
                cues={},
                words=[],
                caption_words=[],
            )
            for b in manifest.beats
        ]

    timeline = assemble.ReconciledTimeline(
        quality="draft",
        fps=15,
        samples_per_frame=3200,
        total_frames=1800,
        scenes=[
            assemble.ReconciledScene(
                scene=sb.scenes[0],
                audio_manifest=m1,
                video_probe=_dummy_probe(60.0),
                render_meta=None,
                has_overrun=False,
                total_overrun_s=0.0,
                max_overrun_s=0.0,
                scene_frames=900,
                global_start_frame=0,
                global_end_frame=900,
                fps=15,
                beats=_rbeats(m1),
            ),
            assemble.ReconciledScene(
                scene=sb.scenes[1],
                audio_manifest=m2,
                video_probe=_dummy_probe(60.0),
                render_meta=None,
                has_overrun=False,
                total_overrun_s=0.0,
                max_overrun_s=0.0,
                scene_frames=900,
                global_start_frame=900,
                global_end_frame=1800,
                fps=15,
                beats=_rbeats(m2),
            ),
        ],
    )

    findings = [
        # 1. Overlaps Pause & Ponder (s01_b02: 15..30.5)
        schemas.CriticFinding(
            finding_id="g_pause",
            stage="draft_tier1",
            severity="MED",
            category="pacing_advisory",
            start_s=26.0,
            end_s=29.5,
            summary="Silence hold feels slow",
            evidence="persona",
            actionability="hitl_cp2_advisory",
        ),
        # 2. Overlaps Formula Double-Read (s02_b01: 60..90)
        schemas.CriticFinding(
            finding_id="g_formula",
            stage="draft_tier1",
            severity="MED",
            category="pacing_advisory",
            start_s=68.0,
            end_s=74.0,
            summary="Reading equation terms takes too long",
            evidence="persona",
            actionability="hitl_cp2_advisory",
        ),
        # 3. Overlaps Operational Scale Calibration (s02_b02: 90..120)
        schemas.CriticFinding(
            finding_id="g_scale",
            stage="draft_tier1",
            severity="LOW",
            category="pacing_advisory",
            start_s=100.0,
            end_s=108.0,
            summary="Ruler threshold walkthrough is unhurried",
            evidence="persona",
            actionability="hitl_cp2_advisory",
        ),
        # 4. Protected [GREAT] moment at 42..46 + overlapping pacing complaint
        schemas.CriticFinding(
            finding_id="g_great",
            stage="draft_tier1",
            severity="GREAT",
            category="protected_great",
            start_s=42.0,
            end_s=46.0,
            summary="Crisp intuition payoff",
            evidence="great",
            actionability="protected_keep",
        ),
        schemas.CriticFinding(
            finding_id="g_great_overlap",
            stage="draft_tier1",
            severity="LOW",
            category="pacing_advisory",
            start_s=43.0,
            end_s=45.0,
            summary="Slightly slow beat during payoff",
            evidence="persona",
            actionability="hitl_cp2_advisory",
        ),
        # 5. Ordinary beat pacing complaint (52..55) -> MUST NOT be suppressed!
        schemas.CriticFinding(
            finding_id="g_normal",
            stage="draft_tier1",
            severity="LOW",
            category="pacing_advisory",
            start_s=52.0,
            end_s=55.0,
            summary="Trim redundant bridge sentence",
            evidence="persona",
            actionability="hitl_cp2_advisory",
        ),
        # 6. Real visual_geometry bug DURING Pause & Ponder -> MUST NOT be suppressed!
        schemas.CriticFinding(
            finding_id="g_real_geom",
            stage="draft_tier2_zoom",
            severity="HIGH",
            category="visual_geometry",
            start_s=20.0,
            end_s=25.0,
            summary="Card clips left margin during pause",
            evidence="zoom",
            actionability="auto_fix_objective",
        ),
    ]

    guarded = {
        f.finding_id: f
        for f in critic_audit.protect_pedagogical_invariants(
            findings, storyboard=sb, timeline=timeline
        )
    }

    assert guarded["g_pause"].suppressed_reason == "protected_pause_and_ponder"
    assert guarded["g_pause"].verified is False
    assert guarded["g_formula"].suppressed_reason == "protected_formula_double_read"
    assert guarded["g_scale"].suppressed_reason == "protected_scale_calibration"
    assert guarded["g_great_overlap"].suppressed_reason == "protected_great_moment"
    assert guarded["g_normal"].suppressed_reason is None and guarded["g_normal"].verified is True
    assert guarded["g_real_geom"].suppressed_reason is None
    assert guarded["g_real_geom"].actionability == "auto_fix_objective"


def test_guardrail4_cp2_digest_strictly_le_45_lines_even_under_heavy_load(tmp_path: Path) -> None:
    """90-second CP-2 digest stays <= 45 lines even with 70+ mixed findings."""
    findings: list[schemas.CriticFinding] = []
    for i in range(25):
        findings.append(
            schemas.CriticFinding(
                finding_id=f"obj_{i}",
                stage="draft_tier2_zoom",
                severity="HIGH",
                category="visual_geometry",
                start_s=float(i * 5),
                end_s=float(i * 5 + 3),
                scene_id="scene_01_paradox",
                summary=f"Objective border clip #{i} requiring surgical coordinate fix",
                evidence="verified",
                actionability="auto_fix_objective",
            )
        )
    for i in range(35):
        findings.append(
            schemas.CriticFinding(
                finding_id=f"adv_{i}",
                stage="draft_tier1",
                severity="LOW",
                category="pacing_advisory",
                start_s=float(i * 4),
                end_s=float(i * 4 + 2),
                scene_id="scene_02_kappa_scale",
                summary=f"Advisory taste note #{i} for human reviewer consideration only",
                evidence="persona",
                actionability="hitl_cp2_advisory",
            )
        )
    for i in range(10):
        findings.append(
            schemas.CriticFinding(
                finding_id=f"great_{i}",
                stage="draft_tier1",
                severity="GREAT",
                category="protected_great",
                start_s=float(i * 10),
                end_s=float(i * 10 + 4),
                summary=f"Protected great moment #{i}",
                evidence="great",
                actionability="protected_keep",
            )
        )
    findings.append(
        schemas.CriticFinding(
            finding_id="sup_0",
            stage="draft_tier1",
            severity="HIGH",
            category="text_or_typo",
            start_s=1.0,
            end_s=2.0,
            summary="Hallucinated typo",
            evidence="none",
            verified=False,
            suppressed_reason="unverified_lowres_ocr_hallucination",
            actionability="hitl_cp2_advisory",
        )
    )

    dummy_mp4 = tmp_path / "draft.mp4"
    dummy_mp4.write_bytes(b"mp4")
    report = schemas.CriticAuditReport(
        stage="draft_screen",
        media_path="05_output/lecture_draft.mp4",
        media_sha256=schemas.file_sha256(dummy_mp4),
        tier0_decisions={"visual_dynamism": 3.12},
        student_quiz_score=92.0,
        student_quiz_gaps=[],
        visual_honesty_decorative_pct=18.5,
        ast_zoom_windows=[{"window_id": "zoom_01"}],
        findings=findings,
        cost_usd=0.3412,
        cached_input_tokens=276_000,
        total_input_tokens=420_000,
        wall_time_s=81.2,
        created_at=datetime.now(UTC),
    )

    digest_path = critic_audit.write_cp2_digest(report, tmp_path / "critic_cp2_digest.md")
    text = digest_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert len(lines) <= 45
    assert "Objective Auto-Fix Queue" in text
    assert "HITL Advisory Notes" in text
    assert "Protected [GREAT] Moments" in text
    assert "Suppressed `1`" in text
    assert "Hallucinated typo" not in text  # suppressed findings must not pollute auto-fix queue!


# ---------------------------------------------------------------------------
# 6. Stage 6 Final Sanity, Schema Registry Validation & CLI Secret Redaction
# ---------------------------------------------------------------------------


def test_stage6_final_sanity_and_schema_roundtrip(tmp_path: Path) -> None:
    ws, _, _ = _write_workspace_fixtures(tmp_path)
    client = MockCriticClient(
        decision_responses=[_make_tier0_decision_response(visual_dynamism=3.2)]
    )

    report = critic_audit.run_final_sanity(ws, client=client)
    assert report.stage == "final_sanity"
    assert len(client.upload_calls) == 1
    assert len(client.decision_calls) == 1
    assert len(client.helium_calls) == 0
    assert report.findings == []
    assert report.tier0_decisions["visual_dynamism"] == pytest.approx(3.2)

    out_path = ws / "05_output" / "final_sanity_report.json"
    assert out_path.is_file()
    code, val_report = schemas.validate_artifact("critic_audit_report", out_path)
    assert code == 0 and val_report["valid"] is True


def test_cli_redacts_api_key_on_runtime_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ws, _, _ = _write_workspace_fixtures(tmp_path)
    fake_secret = "AIzaSyTestSecretKeyNeverEcho123456"
    monkeypatch.setenv("GEMINI_API_KEY", fake_secret)

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise gemini_qa.GeminiQAError(f"Transport failed with key={fake_secret}")

    monkeypatch.setattr(critic_audit, "make_v1beta_client", _boom)
    rc = critic_audit.main(["--workspace", str(ws), "--stage", "final-sanity"])
    captured = capsys.readouterr()
    assert rc == critic_audit.EXIT_RUNTIME_ERROR
    assert fake_secret not in captured.err
    assert "[REDACTED]" in captured.err


def test_cli_dispatch_ear_check_draft_screen_and_ab_compare(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ws, _, _ = _write_workspace_fixtures(tmp_path)
    clip_a = tmp_path / "a.mp4"
    clip_b = tmp_path / "b.mp4"
    clip_a.write_bytes(b"clip_a")
    clip_b.write_bytes(b"clip_b")

    mock_client = MockCriticClient(
        decision_responses=[
            _make_ab_choice_response(0.80, 0.20),
            _make_ab_choice_response(0.20, 0.80),
        ]
    )
    monkeypatch.setattr(critic_audit, "make_v1beta_client", lambda **_kw: mock_client)

    out_ab = tmp_path / "ab.json"
    rc = critic_audit.main(
        [
            "--workspace",
            str(ws),
            "--stage",
            "ab-compare",
            "--ab-compare",
            str(clip_a),
            str(clip_b),
            "--output",
            str(out_ab),
            "--json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["winner"] == "A"
    assert payload["orders_agree"] is True
    assert out_ab.is_file()


def test_stage35_metallic_artifact_and_upload_fn_di(tmp_path: Path) -> None:
    ws, sb, _ = _write_workspace_fixtures(tmp_path)
    uploaded_paths: list[tuple[Path, str]] = []

    def _custom_upload(path: Path, mime: str) -> critic_audit.MediaUploadHandle:
        uploaded_paths.append((path, mime))
        return critic_audit.MediaUploadHandle(
            uri="https://generativelanguage.googleapis.com/v1beta/files/di_audio",
            mime_type=mime,
            name="files/di_audio",
            local_path=path,
        )

    ear_llm = critic_audit.EarCheckLlmOutput(
        issues=[
            critic_audit.EarCheckIssueItem(
                issue_type="metallic_artifact",
                severity="HIGH",
                start_s=62.0,
                end_s=62.6,
                scene_id="scene_02_kappa_scale",
                beat_id="s02_b01",
                tts_chunk_id="s02_chunk_01",
                heard_text="five",
                expected_text="five",
                summary="Metallic vocoder ringing on vowel 'five'",
            ),
            critic_audit.EarCheckIssueItem(
                issue_type="natural_breath",
                severity="LOW",
                start_s=63.0,
                end_s=63.2,
                summary="Natural conversational inhale",
            ),
        ]
    )
    client = MockCriticClient(helium_responses=[_make_helium_response(ear_llm)])
    report = critic_audit.run_ear_check(ws, storyboard=sb, client=client, upload_fn=_custom_upload)
    assert len(uploaded_paths) == 1
    assert len(client.upload_calls) == 0  # DI upload_fn bypassed client.files.upload
    assert len(report.findings) == 1
    assert report.findings[0].category == "audio_defect"
    assert report.findings[0].actionability == "auto_fix_objective"
    assert "metallic_artifact" in report.findings[0].evidence


def test_build_student_quiz_questions_mines_entities_and_respects_known_concepts() -> None:
    sb = _make_sample_storyboard()
    bm = _make_sample_book_memory()
    # Mark "chance agreement" as already known so quiz skips it
    bm.learner_profile.known_concepts.append("chance agreement")

    questions = critic_audit.build_student_quiz_questions(sb, bm)
    assert 5 <= len(questions) <= 8
    joined = "\n".join(questions)
    assert "Notion" in joined
    assert "Landis and Koch" in joined
    assert "Explain 'chance agreement'" not in joined


def test_stage45_fixed_tier1_low_thinking_and_upload_fn_di(tmp_path: Path) -> None:
    ws, sb, bm = _write_workspace_fixtures(tmp_path)
    di_calls: list[Path] = []

    def _di_upload(path: Path, mime: str) -> dict[str, str]:
        di_calls.append(path)
        return {
            "uri": "https://generativelanguage.googleapis.com/v1beta/files/di_video",
            "mime_type": mime,
            "name": "files/di_video",
        }

    client = MockCriticClient(
        decision_responses=[_make_tier0_decision_response(visual_dynamism=3.05)],
        helium_responses=[
            _make_helium_response(critic_audit.Tier1aWatchNotesOutput()),
            _make_helium_response(critic_audit.Tier1bQuizOutput()),
            _make_helium_response(critic_audit.Tier1cPersonasOutput()),
        ],
    )
    report = critic_audit.run_draft_screen(
        ws,
        storyboard=sb,
        book_memory=bm,
        client=client,
        upload_fn=_di_upload,
        tier1_thinking_level="low",
        skip_tier2=True,
    )
    assert len(di_calls) == 1
    assert len(client.upload_calls) == 0
    assert len(client.helium_calls) == 3
    assert {_extract_thinking_level(c) for c in client.helium_calls} == {"LOW"}
    assert {_extract_media_part_meta(c)["uri"] for c in client.helium_calls} == {
        "https://generativelanguage.googleapis.com/v1beta/files/di_video"
    }
    assert report.ast_zoom_windows == []


def test_guardrail1_ocr_grep_matches_d2_and_storyboard_json(tmp_path: Path) -> None:
    ws, sb, _ = _write_workspace_fixtures(tmp_path)

    # Inject a real typo into D2 diagram and into storyboard caption_text
    d2_path = ws / "04_scenes" / "scene_01_paradox" / "assets" / "rubric_d2.d2"
    d2_path.write_text("a: Input Traec\nb: Rubric Gate\na -> b\n", encoding="utf-8")
    sb.scenes[0].beats[0].audio_track.caption_text = "Raw agreemnt hid silent failures."
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", sb)

    f_d2 = schemas.CriticFinding(
        finding_id="d2_typo",
        stage="draft_tier1",
        severity="HIGH",
        category="text_or_typo",
        start_s=2.0,
        end_s=5.0,
        scene_id="scene_01_paradox",
        summary='Typo "Traec" instead of "Trace"',
        evidence="D2 node label",
        actionability="hitl_cp2_advisory",
    )
    f_sb = schemas.CriticFinding(
        finding_id="sb_typo",
        stage="draft_tier1",
        severity="HIGH",
        category="text_or_typo",
        start_s=2.0,
        end_s=5.0,
        scene_id="scene_01_paradox",
        summary='Caption misspells "agreemnt"',
        evidence="Bottom caption",
        actionability="hitl_cp2_advisory",
    )
    r_d2 = critic_audit.verify_ocr_finding_against_sources(f_d2, ws, storyboard=sb)
    r_sb = critic_audit.verify_ocr_finding_against_sources(f_sb, ws, storyboard=sb)
    assert r_d2.verified is True and r_d2.actionability == "auto_fix_objective"
    assert "rubric_d2.d2" in r_d2.evidence
    assert r_sb.verified is True and r_sb.actionability == "auto_fix_objective"
    assert "director_storyboard.json" in r_sb.evidence


def test_guardrail3_storyboard_only_fallback_without_timeline() -> None:
    sb = _make_sample_storyboard()
    # Pause & Ponder is s01_b02: estimated [15.0 .. 30.5]
    # Formula double-read is s02_b01: estimated [60.0 .. 90.0]
    # Scale calibration is s02_b02: estimated [90.0 .. 120.0]
    findings = [
        schemas.CriticFinding(
            finding_id="fb_pause",
            stage="draft_tier1",
            severity="MED",
            category="pacing_advisory",
            start_s=24.0,
            end_s=28.0,
            summary="Silence pause too long",
            evidence="persona",
            actionability="hitl_cp2_advisory",
        ),
        schemas.CriticFinding(
            finding_id="fb_formula",
            stage="draft_tier1",
            severity="LOW",
            category="pacing_advisory",
            start_s=70.0,
            end_s=75.0,
            summary="Formula walkthrough drags",
            evidence="persona",
            actionability="hitl_cp2_advisory",
        ),
        schemas.CriticFinding(
            finding_id="fb_scale",
            stage="draft_tier1",
            severity="LOW",
            category="pacing_advisory",
            start_s=105.0,
            end_s=110.0,
            summary="Scale ruler spends too much time",
            evidence="persona",
            actionability="hitl_cp2_advisory",
        ),
    ]
    out = {
        f.finding_id: f
        for f in critic_audit.protect_pedagogical_invariants(findings, storyboard=sb)
    }
    assert out["fb_pause"].suppressed_reason == "protected_pause_and_ponder"
    assert out["fb_formula"].suppressed_reason == "protected_formula_double_read"
    assert out["fb_scale"].suppressed_reason == "protected_scale_calibration"


def test_seam_c_binding_and_zero_scipy_imports() -> None:
    """Verify critic_audit.py binds directly to gemini_qa Seam C and imports zero scipy."""
    assert critic_audit.make_v1beta_client is gemini_qa.make_v1beta_client
    assert critic_audit.extract_usage_telemetry is gemini_qa.extract_usage_telemetry
    assert critic_audit.run_decision_triage is gemini_qa.run_decision_triage
    assert critic_audit.run_helium_structured_audit is gemini_qa.run_helium_structured_audit
    assert critic_audit.CallTelemetry is gemini_qa.CallTelemetry
    assert critic_audit.UsageLedger is gemini_qa.UsageLedger
    assert critic_audit.MODEL_RATES_2027_USD_PER_1M is gemini_qa.MODEL_RATES_2027_USD_PER_1M

    src = (SCRIPTS_DIR / "critic_audit.py").read_text(encoding="utf-8")
    assert "scipy" not in src


def test_ear_check_video_container_attaches_audio_content_layer_and_gemini_qa_guards_audio_mime(
    tmp_path: Path,
) -> None:
    """Regression test: video/mp4 gets content_layers=['AUDIO'], while audio/wav never gets video_metadata."""
    ws = tmp_path / "ch_ear_video"
    (ws / "05_output").mkdir(parents=True, exist_ok=True)
    mp4_path = ws / "05_output" / "lecture_draft.mp4"
    mp4_path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)

    sb = _make_sample_storyboard()
    ear_llm = critic_audit.EarCheckLlmOutput(issues=[])
    client = MockCriticClient(
        helium_responses=[
            _make_helium_response(ear_llm, prompt_tokens=5_000, output_tokens=50, thought_tokens=0)
        ]
    )
    out_json = tmp_path / "external_out" / "ear_check_report.json"
    report = critic_audit.run_ear_check(
        ws,
        storyboard=sb,
        audio_path=mp4_path,
        output_path=out_json,
        client=client,
    )
    assert report.stage == "ear_check"
    assert out_json.is_file()
    meta = _extract_media_part_meta(client.helium_calls[0])
    assert meta["content_layers"] == ["AUDIO"]

    # Direct Seam C guard: _prepare_helium_contents skips video_metadata for audio/wav parts
    audio_part = {"file_data": {"file_uri": "https://files/a1", "mime_type": "audio/wav"}}
    prepared = gemini_qa._prepare_helium_contents([audio_part, "audit"], content_layers=["AUDIO"])
    assert "video_metadata" not in prepared[0]


def test_draft_screen_explicit_output_path_routes_sibling_cp2_digest_without_mutating_workspace(
    tmp_path: Path,
) -> None:
    """Regression test: explicit output_path writes sibling critic_cp2_digest.md outside source workspace."""
    ws = tmp_path / "ch_readonly_src"
    (ws / "05_output").mkdir(parents=True, exist_ok=True)
    draft_mp4 = ws / "05_output" / "lecture_draft.mp4"
    draft_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)

    sb = _make_sample_storyboard()
    client = MockCriticClient(
        decision_responses=[_make_tier0_decision_response()],
        helium_responses=[
            _make_helium_response(
                critic_audit.Tier1aWatchNotesOutput(findings=[], protected_great_moments=[]),
                prompt_tokens=20_000,
                output_tokens=100,
                thought_tokens=0,
            ),
            _make_helium_response(
                critic_audit.Tier1bQuizOutput(answers=[], quiz_score_pct=100.0),
                prompt_tokens=20_000,
                cached_tokens=18_000,
                output_tokens=100,
                thought_tokens=0,
            ),
            _make_helium_response(
                critic_audit.Tier1cPersonasOutput(
                    personas=[], plate_classifications=[], overall_decorative_pct=5.0
                ),
                prompt_tokens=20_000,
                cached_tokens=18_000,
                output_tokens=100,
                thought_tokens=0,
            ),
        ],
    )
    ext_dir = tmp_path / "isolated_reports"
    ext_report = ext_dir / "critic_audit_report.json"
    report = critic_audit.run_draft_screen(
        ws,
        video_path=draft_mp4,
        storyboard=sb,
        client=client,
        output_path=ext_report,
        skip_tier2=True,
    )
    assert ext_report.is_file()
    assert (ext_dir / "critic_cp2_digest.md").is_file()
    assert not (ws / "05_output" / "critic_cp2_digest.md").exists()
    assert not (ws / "05_output" / "critic_audit_report.json").exists()
    assert report.cp2_digest_path.endswith("critic_cp2_digest.md")
