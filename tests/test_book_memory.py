"""Multi-chapter continuity tests for `BookMemory` (`../book_memory.json`).

Covers:
  1. Symbol-color ledger inheritance from Chapter 4 -> simulated Chapter 5.
  2. Notation collision detection & recording when a later chapter rebinds an existing symbol.
  3. Cumulative `completed_chapters` mastery & visual metaphor persistence.
  4. Cross-chapter `voice_config_ref` propagation via `tts_align.py`.
  5. DAG input hash reactivity & `schemas.py validate book_memory` CLI round-trip.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import schemas
import tts_align

_SEMANTIC_CYCLE: tuple[tuple[str, str], ...] = (
    ("BLUE", schemas.CANONICAL_3B1B_PALETTE["BLUE"]),
    ("YELLOW", schemas.CANONICAL_3B1B_PALETTE["YELLOW"]),
    ("TEAL", schemas.CANONICAL_3B1B_PALETTE["TEAL"]),
    ("GREEN", schemas.CANONICAL_3B1B_PALETTE["GREEN"]),
    ("RED", schemas.CANONICAL_3B1B_PALETTE["RED"]),
    ("ORANGE", schemas.CANONICAL_3B1B_PALETTE["ORANGE"]),
    ("PURPLE", schemas.CANONICAL_3B1B_PALETTE["PURPLE"]),
)


def _merge_chapter_symbols(
    memory: schemas.BookMemory,
    *,
    chapter_id: str,
    proposed: dict[str, dict[str, str]],
) -> dict[str, schemas.SymbolPaletteEntry]:
    """Inherit prior chapter symbol colors and record NotationCollision on meaning conflict."""
    resolved: dict[str, schemas.SymbolPaletteEntry] = {}
    used_hexes = {entry.hex.upper() for entry in memory.global_symbol_color_ledger.values()}

    for sym, spec in proposed.items():
        prior = memory.global_symbol_color_ledger.get(sym)
        if prior is None:
            color_name = spec["color_name"]
            hex_val = schemas.CANONICAL_3B1B_PALETTE[color_name]
            memory.global_symbol_color_ledger[sym] = schemas.SymbolLedgerEntry(
                hex=hex_val,
                color_name=color_name,  # type: ignore[arg-type]
                meaning=spec["meaning"],
                spoken_as=spec["spoken_as"],
                first_chapter=chapter_id,
            )
            used_hexes.add(hex_val.upper())
            resolved[sym] = schemas.SymbolPaletteEntry(
                hex=hex_val,
                color_name=color_name,  # type: ignore[arg-type]
                meaning=spec["meaning"],
                spoken_as=spec["spoken_as"],
            )
            continue

        if prior.meaning.strip().lower() == spec["meaning"].strip().lower():
            # Identical meaning -> strictly inherit prior chapter's color & spoken form
            resolved[sym] = schemas.SymbolPaletteEntry(
                hex=prior.hex,
                color_name=prior.color_name,
                meaning=prior.meaning,
                spoken_as=prior.spoken_as,
            )
            continue

        # Meaning conflict -> allocate a fresh non-colliding canonical _C color and record collision
        alt_name, alt_hex = next(
            (name, hx) for name, hx in _SEMANTIC_CYCLE if hx.upper() not in used_hexes
        )
        used_hexes.add(alt_hex.upper())
        memory.notation_collisions.append(
            schemas.NotationCollision(
                symbol=sym,
                prior_chapter=prior.first_chapter,
                prior_meaning=prior.meaning,
                new_chapter=chapter_id,
                new_meaning=spec["meaning"],
                assigned_hex=alt_hex,
                disambiguation_note=(
                    f"In {prior.first_chapter}, `{sym}` meant '{prior.meaning}' ({prior.hex}); "
                    f"in {chapter_id}, `{sym}` means '{spec['meaning']}' ({alt_hex})."
                ),
            )
        )
        resolved[sym] = schemas.SymbolPaletteEntry(
            hex=alt_hex,
            color_name=alt_name,  # type: ignore[arg-type]
            meaning=spec["meaning"],
            spoken_as=spec["spoken_as"],
        )

    return resolved


def _make_ch4_book_memory() -> schemas.BookMemory:
    return schemas.BookMemory(
        book_id="evals_for_ai_engineers",
        book_title="Evals for AI Engineers",
        authors=["Hamel Husain", "Shreya Shankar"],
        learner_profile=schemas.LearnerProfile(
            background_level="practitioner_engineer",
            goal="deep_intuition",
            preferred_runtime_band_min=(18, 25),
            figure_policy="redraw_first",
            known_concepts=["binary_classification", "confusion_matrix"],
        ),
        global_symbol_color_ledger={
            "P_o": schemas.SymbolLedgerEntry(
                hex="#83C167",
                color_name="GREEN",
                meaning="Observed annotator agreement",
                spoken_as="P sub oh",
                first_chapter="ch04_collaborative_eval",
            ),
            "P_e": schemas.SymbolLedgerEntry(
                hex="#FC6255",
                color_name="RED",
                meaning="Expected chance agreement",
                spoken_as="P sub e",
                first_chapter="ch04_collaborative_eval",
            ),
            "\\kappa": schemas.SymbolLedgerEntry(
                hex="#FFFF00",
                color_name="YELLOW",
                meaning="Cohen's kappa agreement score",
                spoken_as="kappa",
                first_chapter="ch04_collaborative_eval",
            ),
            "k": schemas.SymbolLedgerEntry(
                hex="#58C4DD",
                color_name="BLUE",
                meaning="Number of annotation categories",
                spoken_as="k",
                first_chapter="ch04_collaborative_eval",
            ),
        },
        completed_chapters=[
            schemas.CompletedChapterRecord(
                chapter_id="ch04_collaborative_eval",
                chapter_title="Collaborative Evaluation Practices",
                completed_at=datetime(2026, 12, 30, 1, 0, tzinfo=UTC),
                mastered_concepts=[
                    "cohens_kappa",
                    "chance_agreement",
                    "skewed_label_trap",
                    "rubric_alignment_loop",
                ],
                established_visual_metaphors={
                    "chance_agreement": "unit-square marginal product area",
                    "kappa_scale": "Landis & Koch color-banded SafeNumberLine",
                },
                reusable_scene_refs=[
                    "ch04_collaborative_eval/04_scenes/scene_03_skewed_trap_kappa"
                ],
                exported_mp4_path="ch04_collaborative_eval/05_output/lecture_final.mp4",
            )
        ],
    )


def test_symbol_ledger_inheritance_and_collision_detection(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "evals_for_ai_engineers"
    bm_path = book_dir / "book_memory.json"

    mem = _make_ch4_book_memory()
    schemas.save_book_memory(mem, bm_path)
    reloaded = schemas.load_book_memory(bm_path)

    # Simulated Chapter 5 reuses \kappa and P_o (must inherit Ch 4 colors verbatim),
    # rebinds `k` to a new meaning (must flag a NotationCollision with a fresh color),
    # and introduces a new symbol `TPR`.
    ch5_palette = _merge_chapter_symbols(
        reloaded,
        chapter_id="ch05_llm_as_judge",
        proposed={
            "\\kappa": {
                "color_name": "PURPLE",  # intentionally different; inheritance must win!
                "meaning": "Cohen's kappa agreement score",
                "spoken_as": "kappa",
            },
            "P_o": {
                "color_name": "ORANGE",
                "meaning": "Observed annotator agreement",
                "spoken_as": "P sub oh",
            },
            "k": {
                "color_name": "BLUE",
                "meaning": "Top-k retrieved context chunks",
                "spoken_as": "top k",
            },
            "TPR": {
                "color_name": "TEAL",
                "meaning": "Judge true positive rate",
                "spoken_as": "true positive rate",
            },
        },
    )

    # Inherited symbols keep Ch 4's locked hex colors
    assert ch5_palette["\\kappa"].hex == "#FFFF00"
    assert ch5_palette["\\kappa"].color_name == "YELLOW"
    assert ch5_palette["P_o"].hex == "#83C167"
    assert ch5_palette["P_o"].color_name == "GREEN"

    # Rebound symbol `k` triggers an explicit NotationCollision with distinct hex
    assert len(reloaded.notation_collisions) == 1
    collision = reloaded.notation_collisions[0]
    assert collision.symbol == "k"
    assert collision.prior_chapter == "ch04_collaborative_eval"
    assert collision.new_chapter == "ch05_llm_as_judge"
    assert collision.assigned_hex != "#58C4DD"
    assert ch5_palette["k"].hex == collision.assigned_hex
    assert "ch04_collaborative_eval" in collision.disambiguation_note

    # Newly introduced symbol `TPR` is added to the global ledger
    assert "TPR" in reloaded.global_symbol_color_ledger
    assert reloaded.global_symbol_color_ledger["TPR"].first_chapter == "ch05_llm_as_judge"

    # Persist and re-load atomically
    schemas.save_book_memory(reloaded, bm_path)
    persisted = schemas.load_book_memory(bm_path)
    assert len(persisted.notation_collisions) == 1
    assert persisted.notation_collisions[0].assigned_hex == collision.assigned_hex


def test_completed_chapters_mastery_triage_and_persistence(tmp_path: Path) -> None:
    bm_path = tmp_path / "evals_for_ai_engineers" / "book_memory.json"
    mem = _make_ch4_book_memory()
    schemas.save_book_memory(mem, bm_path)

    loaded = schemas.load_book_memory(bm_path)
    mastered = set(loaded.learner_profile.known_concepts)
    for rec in loaded.completed_chapters:
        mastered.update(rec.mastered_concepts)

    # Simulated Ch 5 implicit prerequisites triage against mastered concepts
    ch5_prereqs = [
        ("cohens_kappa", "RECAP_INLINE"),
        ("rubric_alignment_loop", "RECAP_INLINE"),
        ("rogan_gladen_bias_correction", "PRE_TRAINING_PRIMER"),
    ]
    resolved_treatment = {
        cid: ("KNOWN" if cid in mastered else default_tx) for cid, default_tx in ch5_prereqs
    }
    assert resolved_treatment["cohens_kappa"] == "KNOWN"
    assert resolved_treatment["rubric_alignment_loop"] == "KNOWN"
    assert resolved_treatment["rogan_gladen_bias_correction"] == "PRE_TRAINING_PRIMER"

    # Append Ch 5 completion and verify cumulative persistence
    loaded.completed_chapters.append(
        schemas.CompletedChapterRecord(
            chapter_id="ch05_llm_as_judge",
            chapter_title="Automated LLM-as-a-Judge Evaluators",
            completed_at=datetime(2026, 12, 30, 3, 0, tzinfo=UTC),
            mastered_concepts=["rogan_gladen_bias_correction", "judge_calibration"],
            established_visual_metaphors={"judge_calibration": "2x2 confusion flow bars"},
            reusable_scene_refs=["ch05_llm_as_judge/04_scenes/scene_02_calibration"],
            exported_mp4_path="ch05_llm_as_judge/05_output/lecture_final.mp4",
        )
    )
    schemas.save_book_memory(loaded, bm_path)

    final_mem = schemas.load_book_memory(bm_path)
    assert [c.chapter_id for c in final_mem.completed_chapters] == [
        "ch04_collaborative_eval",
        "ch05_llm_as_judge",
    ]
    all_mastered = {c for rec in final_mem.completed_chapters for c in rec.mastered_concepts}
    assert {"cohens_kappa", "rogan_gladen_bias_correction", "judge_calibration"}.issubset(
        all_mastered
    )


def test_cross_chapter_voice_config_ref_propagation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    book_dir = tmp_path / "lectures" / "evals_for_ai_engineers"
    ch4_ws = book_dir / "ch04_collaborative_eval"
    ch5_ws = book_dir / "ch05_llm_as_judge"
    ch6_ws = book_dir / "ch06_legacy_inherit"
    ch4_ws.mkdir(parents=True)
    ch5_ws.mkdir(parents=True)
    ch6_ws.mkdir(parents=True)

    bm_path = book_dir / "book_memory.json"
    schemas.save_book_memory(_make_ch4_book_memory(), bm_path)

    # Bootstrap voice in Chapter 4 -> writes canonical <BOOK_DIR>/voice_config.json and
    # records canonical voice_config_ref == "voice_config.json" in ../book_memory.json
    ch4_voice = tts_align.bootstrap_voice(
        ch4_ws,
        voice_preset="Aoede",
        display_name="Warm STEM Lecturer",
        language="en-US",
    )
    updated_bm = schemas.load_book_memory(bm_path)
    assert updated_bm.voice_config_ref == "voice_config.json"
    assert (book_dir / "voice_config.json").is_file()

    # Chapter 5 has no local voice_config.json yet -> inherits narrator via canonical book-root ref
    assert not (ch5_ws / "03_audio" / "voice_config.json").exists()
    ch5_voice = tts_align.resolve_voice_config(ch5_ws)
    assert ch5_voice.voice_id == ch4_voice.voice_id == "Aoede"
    assert ch5_voice.display_name == "Warm STEM Lecturer"
    assert ch5_voice.language == "en-US"
    assert (ch5_ws / "03_audio" / "voice_config.json").is_file()

    # Backwards-compatibility: legacy v1 relative voice_config_ref pointing to a chapter-local file
    # still inherits cleanly into subsequent chapters (including companion preview mirroring)
    (book_dir / "voice_config.json").unlink()
    legacy_preview = ch4_ws / "03_audio" / "voice_preview.wav"
    legacy_preview.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
    legacy_v1_payload = {
        "schema_version": "1.0",
        "mode": "designed",
        "model": "gemini-3.8-flash-tts",
        "voice_id": "voices/voice_legacy123",
        "display_name": "Legacy Designed Voice",
        "language": "en-US",
        "design_prompt": "A warm university professor.",
        "sample_preview_path": "03_audio/voice_preview.wav",
        "style_map": dict(tts_align._V1_DESIGNED_STYLE_MAP),
    }
    (ch4_ws / "03_audio" / "voice_config.json").write_text(
        json.dumps(legacy_v1_payload, indent=2), encoding="utf-8"
    )
    updated_bm.voice_config_ref = "ch04_collaborative_eval/03_audio/voice_config.json"
    schemas.save_book_memory(updated_bm, bm_path)

    ch6_voice = tts_align.resolve_voice_config(ch6_ws)
    assert ch6_voice.mode == "designed"
    assert ch6_voice.voice_id == "voice_legacy123"
    assert ch6_voice.schema_version == "2.0"
    assert ch6_voice.style_map_version == 2
    assert ch6_voice.sample_preview_path == "03_audio/voice_preview.wav"
    assert (ch6_ws / "03_audio" / "voice_preview.wav").is_file()
    assert (ch6_ws / "03_audio" / "voice_config.json").is_file()


def test_storyboard_dag_hash_reacts_to_book_memory_change(tmp_path: Path) -> None:
    bm_path = tmp_path / "book_memory.json"
    mem = _make_ch4_book_memory()
    schemas.save_book_memory(mem, bm_path)

    ck_hash = "sha256:" + "a" * 64
    h_before = schemas.compute_storyboard_input_hash(
        knowledge_sha256=ck_hash,
        book_memory_sha256=schemas.file_sha256(bm_path),
    )

    mem.voice_config_ref = "ch04_collaborative_eval/03_audio/voice_config.json"
    schemas.save_book_memory(mem, bm_path)
    h_after = schemas.compute_storyboard_input_hash(
        knowledge_sha256=ck_hash,
        book_memory_sha256=schemas.file_sha256(bm_path),
    )
    assert h_before != h_after


def test_book_memory_strict_model_and_cli_validation(tmp_path: Path) -> None:
    bm_path = tmp_path / "book_memory.json"
    mem = _make_ch4_book_memory()
    schemas.save_book_memory(mem, bm_path)

    # Valid CLI check
    ok_proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "schemas.py"),
            "validate",
            "book_memory",
            str(bm_path),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_proc.returncode == 0, ok_proc.stderr
    assert json.loads(ok_proc.stdout)["valid"] is True

    # Invalid hex color rejected by StrictModel
    with pytest.raises(ValidationError):
        schemas.SymbolLedgerEntry(
            hex="YELLOW",
            color_name="YELLOW",
            meaning="bad hex",
            spoken_as="bad",
            first_chapter="ch04",
        )

    # Extra unknown field rejected by StrictModel & CLI
    bad_payload: dict[str, Any] = json.loads(bm_path.read_text(encoding="utf-8"))
    bad_payload["unexpected_extra_key"] = True
    bad_path = tmp_path / "bad_book_memory.json"
    bad_path.write_text(json.dumps(bad_payload), encoding="utf-8")

    bad_proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "schemas.py"),
            "validate",
            "book_memory",
            str(bad_path),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_proc.returncode != 0
