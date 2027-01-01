"""Offline unit & mocked-API tests for V5 Phase 1 Milestone 1A.1-1A.3 (2027 GenMedia & Seam C).

Covers:
  1. `gemini_qa.py` (Seam C): 2027 rate table, `CallTelemetry`, `UsageLedger`,
     `extract_usage_telemetry()` (Interactions, generateContent, Decisions, Batch 50% off,
     estimate fallback), `run_decision_triage()`, `run_helium_structured_audit()` (incl.
     Spec 2 `system_instruction`, `media_processing`, `media_resolution`, `content_layers`,
     `previous_interaction_id`), transport retry, and secret redaction.
  2. `genmedia_assets.py` 2027 fixes: `MAX_NB3_LAYERS = 6` (`1..6` accepted, `0`/`7` rejected),
     default `thinking_level="medium"`, banned `service_tier="flex"`, stateless `generateContent`
     JSONL Batch builder/submitter/poller (`50%` off), `previous_interaction_id` & multi-layer
     routing to Standard Interactions, and real modality-split post-call billing.
  3. Gate B.5 migration: Stage 2 `gemini-decision-2` 7-question auto-pass fast path (`0` Helium
     calls, `~$0.0003`) vs selective Stage 3 escalation to `gemini-helium` (`thinking_level="low"`)
     on OCR failure, low confidence, or low `cohesion_score`, plus surgical retry chaining.
  4. `visual_bible.py`: default `thinking_level="medium"`, `--thinking-level {minimal,medium,high}`
     CLI flag, `NB3_THINKING_OVERHEAD_USD = 0.018`, and `gemini_qa.extract_usage_telemetry()` wiring.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
VISUAL_BIBLE_PY = SCRIPTS_DIR / "visual_bible.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import gemini_qa
import genmedia_assets
import schemas
import visual_bible


@pytest.fixture(autouse=True)
def _isolate_no_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee zero ambient GEMINI_API_KEY leakage in all offline tests."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


def _encode_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_chalk_opaque_plate(width: int = 200, height: int = 150) -> Image.Image:
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    arr[..., :3] = (25, 35, 31)
    arr[..., 3] = 255
    arr[40:115, 45:155, :3] = (37, 52, 46)
    arr[55:75, 60:105, :3] = (147, 210, 236)
    arr[85:100, 110:145, :3] = (141, 212, 160)
    return Image.fromarray(arr, mode="RGBA")


def _make_rgba_cutout_plate(
    width: int = 200,
    height: int = 150,
    *,
    accent_rgb: tuple[int, int, int] = (147, 210, 236),
    box: tuple[int, int, int, int] = (50, 35, 150, 115),
) -> Image.Image:
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    x0, y0, x1, y1 = box
    arr[y0:y1, x0:x1, :3] = (37, 52, 46)
    arr[y0:y1, x0:x1, 3] = 255
    ix0, iy0 = x0 + (x1 - x0) // 4, y0 + (y1 - y0) // 4
    ix1, iy1 = x1 - (x1 - x0) // 4, y1 - (y1 - y0) // 4
    arr[iy0:iy1, ix0:ix1, :3] = accent_rgb
    return Image.fromarray(arr, mode="RGBA")


def _make_mock_visual_bible(book_dir: Path) -> schemas.BookVisualBible:
    vb_dir = book_dir / "visual_bible"
    vb_dir.mkdir(parents=True, exist_ok=True)
    plate_defs: list[tuple[schemas.VisualBiblePlateId, bool, Image.Image, str]] = [
        ("ref_world_campus", False, _make_chalk_opaque_plate(128, 72), "World campus anchor"),
        ("ref_metaphor_object", True, _make_rgba_cutout_plate(96, 96, box=(20, 20, 76, 76)), "Obj"),
        (
            "ref_human_cast",
            True,
            _make_rgba_cutout_plate(96, 72, accent_rgb=(141, 212, 160), box=(24, 16, 72, 56)),
            "Human cast anchor",
        ),
        ("ref_backdrop_texture", False, _make_chalk_opaque_plate(128, 72), "Backdrop anchor"),
    ]
    records: dict[schemas.VisualBiblePlateId, schemas.ReferencePlateRecord] = {}
    for pid, is_rgba, im, role in plate_defs:
        p = vb_dir / f"{pid}.png"
        im.save(p, format="PNG")
        records[pid] = schemas.ReferencePlateRecord(
            plate_id=pid,
            path=f"visual_bible/{pid}.png",
            sha256=schemas.file_sha256(p),
            role=role,
            transparent_rgba=is_rgba,
            width_px=im.width,
            height_px=im.height,
        )
    sheet_path = vb_dir / "style_contact_sheet.png"
    _make_chalk_opaque_plate(192, 108).save(sheet_path, format="PNG")

    style_lock = schemas.VisualBibleStyleLock()
    palette = schemas.default_visual_bible_palette("warm_chalkboard")
    bible_sha = schemas.compute_visual_bible_sha256(
        aesthetic_preset="warm_chalkboard",
        palette_hex=palette,
        style_lock=style_lock,
        reference_plates=records,
        model_id="gemini-nano-banana-3",
    )
    return schemas.BookVisualBible(
        book_id="test_book_v6",
        aesthetic_preset="warm_chalkboard",
        palette_hex=palette,
        style_lock=style_lock,
        reference_plates=records,
        style_contact_sheet_path="visual_bible/style_contact_sheet.png",
        approved=True,
        created_at=datetime.now(UTC),
        visual_bible_sha256=bible_sha,
    )


def _make_interaction(
    images: list[Image.Image],
    *,
    interaction_id: str = "ix_v5",
    usage: Any | None = None,
) -> Any:
    steps = [
        SimpleNamespace(
            content=[
                SimpleNamespace(
                    type="image",
                    mime_type="image/png",
                    data=base64.b64encode(_encode_png(im)).decode("ascii"),
                )
            ]
        )
        for im in images
    ]
    return SimpleNamespace(id=interaction_id, steps=steps, usage=usage)


def _passing_decision_answers(
    *,
    text_noul: float = 0.04,
    text_conf: float = 0.96,
    binary_overrides: dict[str, tuple[float, float]] | None = None,
    score_probs: dict[str, float] | None = None,
) -> dict[str, Any]:
    overrides = binary_overrides or {}
    answers: dict[str, Any] = {
        "has_visible_text": SimpleNamespace(type="noul", noul=text_noul, confidence=text_conf),
    }
    for flag in genmedia_assets._COHESION_BINARY_FLAGS:
        noul_v, conf_v = overrides.get(flag, (0.92, 0.92))
        answers[flag] = SimpleNamespace(type="noul", noul=noul_v, confidence=conf_v)

    probs = score_probs or {"0": 0.0, "1": 0.0, "2": 0.0, "3": 0.4, "4": 0.6}
    raw_expected = sum(int(k) * v for k, v in probs.items())
    answers["cohesion_score"] = SimpleNamespace(
        type="score",
        score=raw_expected,
        confidence=0.88,
        probabilities=probs,
        legend={"0": "1", "1": "2", "2": "3", "3": "4", "4": "5"},
    )
    return answers


class Full2027MockClient:
    """Mock v1beta client exposing `.interactions`, `.decisions`, `.models`, `.files`, `.batches`."""

    def __init__(
        self,
        *,
        interaction_results: list[Any] | None = None,
        decision_results: list[Any] | None = None,
        helium_results: list[Any] | None = None,
    ) -> None:
        self._interaction_results = list(interaction_results or [])
        self._decision_results = list(decision_results or [])
        self._helium_results = list(helium_results or [])
        self.interaction_calls: list[dict[str, Any]] = []
        self.decision_calls: list[dict[str, Any]] = []
        self.helium_calls: list[dict[str, Any]] = []

        self.interactions = SimpleNamespace(create=self._create_interaction)
        self.decisions = SimpleNamespace(create=self._create_decision)
        self.models = SimpleNamespace(generate_content=self._generate_content)

    def _create_interaction(self, **kwargs: Any) -> Any:
        self.interaction_calls.append(kwargs)
        idx = min(len(self.interaction_calls) - 1, len(self._interaction_results) - 1)
        res = self._interaction_results[idx]
        if isinstance(res, BaseException):
            raise res
        return res

    def _create_decision(self, **kwargs: Any) -> Any:
        self.decision_calls.append(kwargs)
        idx = min(len(self.decision_calls) - 1, len(self._decision_results) - 1)
        res = self._decision_results[idx]
        if isinstance(res, BaseException):
            raise res
        return res

    def _generate_content(self, **kwargs: Any) -> Any:
        self.helium_calls.append(kwargs)
        idx = min(len(self.helium_calls) - 1, len(self._helium_results) - 1)
        res = self._helium_results[idx]
        if isinstance(res, BaseException):
            raise res
        return res


# ---------------------------------------------------------------------------
# 1. NB3 2027 Contracts: Medium Thinking, 1..6 Layers, Flex Ban & Routing
# ---------------------------------------------------------------------------


def test_nb3_default_medium_thinking_and_explicit_levels() -> None:
    assert genmedia_assets.DEFAULT_NB3_THINKING_LEVEL == "medium"
    assert genmedia_assets.NB3_THINKING_OVERHEAD_USD == pytest.approx(0.018)
    assert genmedia_assets.NB3_THINKING_ESTIMATE_USD == {
        "minimal": 0.004,
        "medium": 0.018,
        "high": 0.045,
    }
    assert genmedia_assets.VLM_QA_MODEL == "gemini-helium"
    assert genmedia_assets.DECISION_QA_MODEL == "gemini-decision-2"

    kw_default = genmedia_assets.build_nb3_request_kwargs(prompt="Chalkboard campus tower")
    assert kw_default["generation_config"]["thinking_level"] == "medium"

    for lvl in ("minimal", "medium", "high"):
        kw = genmedia_assets.build_nb3_request_kwargs(
            prompt="Chalkboard campus tower", thinking_level=lvl
        )
        assert kw["generation_config"]["thinking_level"] == lvl

    with pytest.raises(ValueError, match="thinking_level"):
        genmedia_assets.build_nb3_request_kwargs(prompt="Bad", thinking_level="ultra")  # type: ignore[arg-type]

    # Estimate helper honors thinking_level and halves under batch=True
    assert genmedia_assets.estimate_nb3_call_cost_usd(
        image_size="2K", layer_count=1, batch=False, thinking_level="minimal"
    ) == pytest.approx(0.0504 + 0.004, abs=1e-6)
    assert genmedia_assets.estimate_nb3_call_cost_usd(
        image_size="2K", layer_count=1, batch=False, thinking_level="high"
    ) == pytest.approx(0.0504 + 0.045, abs=1e-6)
    assert genmedia_assets.estimate_nb3_call_cost_usd(
        image_size="2K", layer_count=1, batch=True, thinking_level="medium"
    ) == pytest.approx(0.5 * (0.0504 + 0.018), abs=1e-6)


def test_nb3_layers_1_to_6_unlocked_and_0_7_rejected(tmp_path: Path) -> None:
    assert genmedia_assets.MAX_NB3_LAYERS == 6

    for n in range(1, 7):
        kw = genmedia_assets.build_nb3_request_kwargs(prompt="Layered scene", layers=n)
        if n == 1:
            assert kw["response_format"]["background"] == "opaque"
        else:
            assert "background" not in kw["response_format"]
            prompt = genmedia_assets.build_genmedia_prompt(
                spec={"prompt": "Parallax world"},
                producer="editorial_plate",
                visual_bible=None,
                layers=n,
            )
            assert f"Layer 0 .. Layer {n - 1}" in prompt

    for bad in (0, 7, -1, True):
        with pytest.raises(ValueError, match="layers"):
            genmedia_assets.build_nb3_request_kwargs(prompt="Bad", layers=bad)  # type: ignore[arg-type]

    # End-to-end 6-layer render produces layer_0..layer_5 files & anchors
    book_dir = tmp_path / "lectures" / "test_book_v6"
    out_dir = book_dir / "ch01" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    six_layers = [_make_chalk_opaque_plate(180, 120)] + [
        _make_rgba_cutout_plate(180, 120, box=(20 + i * 15, 25, 70 + i * 15, 95)) for i in range(5)
    ]
    client = Full2027MockClient(
        interaction_results=[_make_interaction(six_layers, interaction_id="ix_6layer")],
        decision_results=[
            SimpleNamespace(
                answers=_passing_decision_answers(),
                usage=SimpleNamespace(total_input_tokens=3000, total_output_tokens=0),
            )
        ],
    )
    raw_out = genmedia_assets.render_genmedia_asset(
        asset_id="parallax_six",
        producer="editorial_plate",
        spec={"prompt": "Six-layer warm chalkboard parallax diorama", "layers": 6},
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        client=client,
    )
    assert raw_out["fallback_used"] is False
    assert len(raw_out["layers"]) == 6
    assert raw_out["billing"]["genmedia_layers_billed"] == 6
    for idx in range(6):
        assert f"layer_{idx}" in raw_out["layers"]
        assert f"layer_{idx}" in raw_out["anchors"]
        assert (out_dir / f"parallax_six_layer_{idx}.png").is_file()


def test_nb3_service_tier_flex_banned_and_batch_fallback_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with pytest.raises(ValueError, match="flex"):
        genmedia_assets.build_nb3_request_kwargs(prompt="No flex", service_tier="flex")
    with pytest.raises(ValueError, match="flex"):
        genmedia_assets.build_nb3_request_kwargs(prompt="No flex", service_tier="FLEX")
    with pytest.raises(ValueError, match="flex"):
        genmedia_assets.estimate_nb3_call_cost_usd(service_tier="flex")

    with caplog.at_level(logging.WARNING):
        kw_ml = genmedia_assets.build_nb3_request_kwargs(prompt="Multi-layer", layers=4, batch=True)
        kw_chain = genmedia_assets.build_nb3_request_kwargs(
            prompt="Chain edit", previous_interaction_id="ix_prev", batch=True
        )
    assert "service_tier" not in kw_ml
    assert "service_tier" not in kw_chain
    assert kw_chain["previous_interaction_id"] == "ix_prev"
    assert any("Standard Interactions" in rec.message for rec in caplog.records)


# ---------------------------------------------------------------------------
# 2. Stateless `generateContent` JSONL Batch Builder, Submitter & Collector
# ---------------------------------------------------------------------------


def test_build_nb3_generate_content_request_standard_and_custom_size() -> None:
    ref_blobs = [_encode_png(_make_chalk_opaque_plate(16, 16)) for _ in range(18)]

    req_std = genmedia_assets.build_nb3_generate_content_request(
        prompt="Minimal prism cutout",
        ref_images_bytes=ref_blobs,
        transparent_rgba=True,
        aspect_ratio="1:1",
        image_size="1K",
    )
    parts = req_std["contents"][0]["parts"]
    assert parts[0] == {"text": "Minimal prism cutout"}
    assert len(parts) == 1 + 14  # capped at MAX_NB3_REFERENCE_IMAGES
    assert parts[1]["inlineData"]["mimeType"] == "image/png"
    gcfg = req_std["generationConfig"]
    assert gcfg["responseModalities"] == ["IMAGE"]
    assert gcfg["thinkingConfig"] == {"thinkingLevel": "MEDIUM"}
    assert gcfg["imageConfig"] == {
        "aspectRatio": "1:1",
        "imageSize": "1K",
        "background": "TRANSPARENT",
    }

    req_custom = genmedia_assets.build_nb3_generate_content_request(
        prompt="Hero 16:9 cutaway",
        transparent_rgba=False,
        custom_size="1920x1080",
        thinking_level="high",
    )
    img_cfg = req_custom["generationConfig"]["imageConfig"]
    assert "aspectRatio" not in img_cfg
    assert img_cfg == {"imageSize": "1920x1080", "background": "OPAQUE"}
    assert req_custom["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "HIGH"}


def test_submit_and_poll_nb3_batch_job_50pct_off_with_usage_metadata() -> None:
    plate_a = _encode_png(_make_chalk_opaque_plate(64, 48))
    plate_b = _encode_png(_make_rgba_cutout_plate(64, 64, box=(12, 12, 52, 52)))

    # Reject non-generateContent / Interactions payloads
    mock_empty = SimpleNamespace()
    with pytest.raises(ValueError, match="generateContent"):
        genmedia_assets.submit_nb3_batch_job([{"key": "bad", "prompt": "raw"}], client=mock_empty)
    with pytest.raises(ValueError, match="Interactions API"):
        genmedia_assets.submit_nb3_batch_job(
            [
                {
                    "key": "bad_ix",
                    "request": {"contents": [{"parts": []}], "service_tier": "flex"},
                }
            ],
            client=mock_empty,
        )

    out_jsonl_lines = [
        json.dumps(
            {
                "key": "plate_a",
                "response": {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "inlineData": {
                                            "mimeType": "image/png",
                                            "data": base64.b64encode(plate_a).decode("ascii"),
                                        }
                                    }
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 2000,
                        "thoughtsTokenCount": 1600,
                        "candidatesTokenCount": 1680,
                        "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 1680}],
                    },
                },
            }
        ),
        json.dumps(
            {
                "key": "plate_b",
                "response": {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "inlineData": {
                                            "mimeType": "image/png",
                                            "data": base64.b64encode(plate_b).decode("ascii"),
                                        }
                                    }
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 1000,
                        "thoughtsTokenCount": 800,
                        "candidatesTokenCount": 1120,
                        "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 1120}],
                    },
                },
            }
        ),
    ]
    result_bytes = ("\n".join(out_jsonl_lines) + "\n").encode("utf-8")

    states = [
        SimpleNamespace(name="batches/nb3_001", state="JOB_STATE_PENDING", dest=None),
        SimpleNamespace(name="batches/nb3_001", state="JOB_STATE_RUNNING", dest=None),
        SimpleNamespace(
            name="batches/nb3_001",
            state="JOB_STATE_SUCCEEDED",
            dest=SimpleNamespace(file_name="files/batch_out_001", inlined_responses=None),
        ),
    ]
    poll_idx = {"i": 0}
    sleeps: list[float] = []

    def _upload(*, file: str, config: dict[str, Any]) -> Any:
        assert config["mime_type"] == "application/jsonl"
        lines = Path(file).read_text(encoding="utf-8").splitlines()
        assert len(lines) == 2
        return SimpleNamespace(name="files/batch_in_001")

    def _create(**kwargs: Any) -> Any:
        assert kwargs["model"] == "gemini-nano-banana-3"
        assert kwargs["src"] == "files/batch_in_001"
        return states[0]

    def _get(*, name: str) -> Any:
        assert name == "batches/nb3_001"
        poll_idx["i"] = min(poll_idx["i"] + 1, len(states) - 1)
        return states[poll_idx["i"]]

    def _download(*, file: str) -> bytes:
        assert file == "files/batch_out_001"
        return result_bytes

    batch_client = SimpleNamespace(
        files=SimpleNamespace(upload=_upload, download=_download),
        batches=SimpleNamespace(create=_create, get=_get),
    )

    job = genmedia_assets.submit_nb3_batch_job(
        [
            {
                "key": "plate_a",
                "request": genmedia_assets.build_nb3_generate_content_request(
                    prompt="A", image_size="2K"
                ),
            },
            {
                "key": "plate_b",
                "request": genmedia_assets.build_nb3_generate_content_request(
                    prompt="B", image_size="1K", transparent_rgba=True
                ),
            },
        ],
        client=batch_client,
    )
    collected = genmedia_assets.poll_and_collect_nb3_batch_job(
        job,
        client=batch_client,
        poll_interval_s=2.0,
        timeout_s=30.0,
        sleep_fn=sleeps.append,
    )

    assert len(sleeps) == 2
    assert set(collected.keys()) == {"plate_a", "plate_b"}
    imgs_a, tel_a = collected["plate_a"]
    imgs_b, tel_b = collected["plate_b"]
    assert imgs_a == [plate_a]
    assert imgs_b == [plate_b]

    # Exact 50%-off Batch billing:
    # plate_a: 2000 * $0.75/1M ($0.0015) + 1600 * $3.75/1M ($0.0060) + 1680 * $15/1M ($0.0252) = $0.0327
    assert tel_a.endpoint == "batch_generate_content"
    assert tel_a.cost_source == "usage_metadata"
    assert tel_a.thought_tokens == 1600
    assert tel_a.media_output_tokens == 1680
    assert tel_a.cost_usd == pytest.approx(0.0327, abs=1e-6)

    # plate_b: 1000 * $0.75/1M ($0.00075) + 800 * $3.75/1M ($0.0030) + 1120 * $15/1M ($0.0168) = $0.02055
    assert tel_b.cost_usd == pytest.approx(0.02055, abs=1e-6)

    # Failed batch raises GenMediaError; timeout raises TimeoutError
    fail_client = SimpleNamespace(
        batches=SimpleNamespace(
            get=lambda name: SimpleNamespace(name=name, state="JOB_STATE_FAILED", error="quota")
        )
    )
    with pytest.raises(genmedia_assets.GenMediaError, match="JOB_STATE_FAILED"):
        genmedia_assets.poll_and_collect_nb3_batch_job(
            "batches/fail_1", client=fail_client, sleep_fn=lambda _: None
        )

    hang_client = SimpleNamespace(
        batches=SimpleNamespace(
            get=lambda name: SimpleNamespace(name=name, state="JOB_STATE_RUNNING", dest=None)
        )
    )
    with pytest.raises(TimeoutError):
        genmedia_assets.poll_and_collect_nb3_batch_job(
            "batches/hang_1",
            client=hang_client,
            poll_interval_s=5.0,
            timeout_s=10.0,
            sleep_fn=lambda _: None,
        )


# ---------------------------------------------------------------------------
# 3. Seam C (`gemini_qa.py`): Telemetry, UsageLedger, Decisions & Helium Audit
# ---------------------------------------------------------------------------


def test_extract_usage_telemetry_exact_2027_rates_all_endpoints() -> None:
    # 1) Interactions API NB3 3-layer call (live verified breakdown: 2716 in, 275 text, 3360 img, 9170 thought)
    ix_resp = SimpleNamespace(
        usage=SimpleNamespace(
            total_input_tokens=2716,
            total_cached_tokens=0,
            total_output_tokens=3635,
            total_thought_tokens=9170,
            output_tokens_by_modality=[SimpleNamespace(modality="image", tokens=3360)],
        )
    )
    tel_ix = gemini_qa.extract_usage_telemetry(
        ix_resp, model_id="gemini-nano-banana-3", endpoint="interactions"
    )
    assert tel_ix.cost_source == "usage_metadata"
    assert tel_ix.input_tokens == 2716
    assert tel_ix.output_tokens == 275
    assert tel_ix.thought_tokens == 9170
    assert tel_ix.media_output_tokens == 3360
    # 2716*1.5/1e6 + (275+9170)*7.5/1e6 + 3360*30/1e6 = 0.004074 + 0.0708375 + 0.1008 = 0.1757115
    assert tel_ix.cost_usd == pytest.approx(0.1757115, abs=1e-6)

    # 2) generateContent on gemini-helium with 95% implicit cache ($0.075/1M cached)
    gc_resp = SimpleNamespace(
        usage_metadata=SimpleNamespace(
            prompt_token_count=100_000,
            cached_content_token_count=90_000,
            candidates_token_count=500,
            thoughts_token_count=1_500,
        )
    )
    tel_hel = gemini_qa.extract_usage_telemetry(
        gc_resp, model_id="gemini-helium", endpoint="generate_content"
    )
    # 10_000*1.5/1e6 ($0.015) + 90_000*0.075/1e6 ($0.00675) + 2_000*7.5/1e6 ($0.015) = $0.03675
    assert tel_hel.cost_source == "usage_metadata"
    assert tel_hel.cached_input_tokens == 90_000
    assert tel_hel.thought_tokens == 1_500
    assert tel_hel.cost_usd == pytest.approx(0.03675, abs=1e-6)

    # 3) Decisions API gemini-decision-2 (0 output tokens, $0.10/1M in)
    dec_resp = SimpleNamespace(
        usage=SimpleNamespace(total_input_tokens=3000, total_output_tokens=0)
    )
    tel_dec = gemini_qa.extract_usage_telemetry(
        dec_resp, model_id="gemini-decision-2", endpoint="decisions"
    )
    assert tel_dec.output_tokens == 0
    assert tel_dec.thought_tokens == 0
    assert tel_dec.cost_usd == pytest.approx(0.0003, abs=1e-6)

    # 4) Estimate fallback when usage is absent
    tel_est = gemini_qa.extract_usage_telemetry(
        SimpleNamespace(),
        model_id="gemini-nano-banana-3",
        endpoint="interactions",
        fallback_image_count=2,
        fallback_image_size="2K",
        fallback_thinking_level="medium",
    )
    assert tel_est.cost_source == "estimate"
    assert tel_est.cost_usd == pytest.approx(2 * 0.0504 + 0.018, abs=1e-6)

    # 5) UsageLedger summary aggregation
    ledger = gemini_qa.UsageLedger()
    ledger.record(tel_ix)
    ledger.record(tel_hel)
    ledger.record(tel_dec)
    summary = ledger.summary(include_entries=True)
    assert summary["calls"] == 3
    assert summary["total_cost_usd"] == pytest.approx(
        round(tel_ix.cost_usd + tel_hel.cost_usd + tel_dec.cost_usd, 6), abs=1e-6
    )
    assert summary["total_thought_tokens"] == 9170 + 1500
    assert summary["cost_sources"] == {"usage_metadata": 3, "estimate": 0}
    assert set(summary["by_model"].keys()) == {
        "gemini-nano-banana-3",
        "gemini-helium",
        "gemini-decision-2",
    }
    assert len(summary["entries"]) == 3


def test_helium_structured_audit_spec2_kwargs_and_interactions_chaining() -> None:
    from google.genai import types

    class AuditOut(BaseModel):
        verdict: str
        score: float

    captured_gc: list[dict[str, Any]] = []
    captured_ix: list[dict[str, Any]] = []

    def _gc(**kwargs: Any) -> Any:
        captured_gc.append(kwargs)
        return SimpleNamespace(
            parsed=AuditOut(verdict="PASS", score=4.8),
            usage_metadata=SimpleNamespace(
                prompt_token_count=42_000,
                cached_content_token_count=0,
                candidates_token_count=120,
                thoughts_token_count=300,
            ),
        )

    def _ix(**kwargs: Any) -> Any:
        captured_ix.append(kwargs)
        return SimpleNamespace(
            id="ix_chain_2",
            outputs=[SimpleNamespace(type="text", text='{"verdict": "PASS", "score": 4.9}')],
            usage=SimpleNamespace(
                total_input_tokens=5000,
                total_cached_tokens=4000,
                total_output_tokens=40,
                total_thought_tokens=100,
            ),
        )

    mock_client = SimpleNamespace(
        models=SimpleNamespace(generate_content=_gc),
        interactions=SimpleNamespace(create=_ix),
    )

    video_part = types.Part(
        file_data=types.FileData(file_uri="files/scene01.mp4", mime_type="video/mp4")
    )
    parsed_gc, tel_gc = gemini_qa.run_helium_structured_audit(
        mock_client,
        [video_part, "Audit audio pronunciation."],
        AuditOut,
        thinking_level="low",
        system_instruction="You are a strict audio critic.",
        media_processing="STATIC",
        media_resolution="LOW",
        content_layers=["AUDIO"],
        start_offset="10s",
        end_offset="30s",
        fps=2.0,
    )
    assert parsed_gc == AuditOut(verdict="PASS", score=4.8)
    assert tel_gc.endpoint == "generate_content"
    assert tel_gc.cost_source == "usage_metadata"

    call0 = captured_gc[0]
    assert call0["model"] == "gemini-helium"
    assert call0["config"].system_instruction == "You are a strict audio critic."
    assert str(call0["config"].media_resolution).endswith("MEDIA_RESOLUTION_LOW")
    assert str(call0["config"].thinking_config.thinking_level).endswith("LOW")
    mutated_part = call0["contents"][0]
    assert str(mutated_part.media_processing).endswith("STATIC")
    assert [str(c).split(".")[-1] for c in mutated_part.video_metadata.content_layers] == ["AUDIO"]
    assert mutated_part.video_metadata.start_offset == "10s"
    assert mutated_part.video_metadata.end_offset == "30s"
    assert mutated_part.video_metadata.fps == 2.0

    # Stateful Interactions chaining via previous_interaction_id
    parsed_ix, tel_ix = gemini_qa.run_helium_structured_audit(
        mock_client,
        ["Follow-up zoom check"],
        AuditOut,
        previous_interaction_id="ix_chain_1",
        system_instruction="Verify zoom region.",
    )
    assert parsed_ix == AuditOut(verdict="PASS", score=4.9)
    assert tel_ix.endpoint == "interactions"
    assert captured_ix[0]["previous_interaction_id"] == "ix_chain_1"
    assert captured_ix[0]["system_instruction"] == "Verify zoom region."
    assert captured_ix[0]["model"] == "gemini-helium"


def test_make_v1beta_client_missing_key_and_transport_retry() -> None:
    with pytest.raises(gemini_qa.GeminiQAConfigError, match="GEMINI_API_KEY"):
        gemini_qa.make_v1beta_client()

    sleeps: list[float] = []
    attempts = {"n": 0}

    class _Http503(RuntimeError):
        status_code = 503

    class _Http400(RuntimeError):
        status_code = 400

    def _flaky() -> str:
        attempts["n"] += 1
        if attempts["n"] < 2:
            raise _Http503("Unavailable")
        return "ok"

    assert gemini_qa.call_with_transport_retry(_flaky, sleep_fn=sleeps.append) == "ok"
    assert len(sleeps) == 1

    with pytest.raises(_Http400):
        gemini_qa.call_with_transport_retry(
            lambda: (_ for _ in ()).throw(_Http400("Bad request")),
            sleep_fn=sleeps.append,
        )
    assert len(sleeps) == 1  # 400 fails fast with zero sleep


# ---------------------------------------------------------------------------
# 4. Gate B.5 Migration: Decision 2 Fast Path vs Selective Helium Escalation
# ---------------------------------------------------------------------------


def test_gate_b5_decision_auto_pass_fast_path_zero_helium_calls(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "test_book_v6"
    out_dir = book_dir / "ch01" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    plate = _make_chalk_opaque_plate(200, 150)
    nb3_usage = SimpleNamespace(
        total_input_tokens=1500,
        total_cached_tokens=0,
        total_output_tokens=1680,
        total_thought_tokens=1800,
        output_tokens_by_modality=[SimpleNamespace(modality="image", tokens=1680)],
    )
    decision_usage = SimpleNamespace(total_input_tokens=3000, total_output_tokens=0)

    client = Full2027MockClient(
        interaction_results=[_make_interaction([plate], interaction_id="ix_fast", usage=nb3_usage)],
        decision_results=[
            SimpleNamespace(answers=_passing_decision_answers(), usage=decision_usage)
        ],
    )

    raw_out = genmedia_assets.render_genmedia_asset(
        asset_id="fast_pass_plate",
        producer="editorial_plate",
        spec={"prompt": "Minimal warm chalkboard calibration hub"},
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        client=client,
    )

    assert raw_out["fallback_used"] is False
    # 1 Decision call, 0 Helium calls!
    assert len(client.decision_calls) == 1
    assert len(client.helium_calls) == 0
    assert client.decision_calls[0]["model"] == "gemini-decision-2"
    assert set(client.decision_calls[0]["questions"].keys()) == {
        "has_visible_text",
        "bas_theme_palette_match",
        "bas_accent_restraint",
        "bas_no_uncanny_faces",
        "dsg_subject_matches_prompt",
        "gqm_clean_edges_no_artifacts",
        "cohesion_score",
    }

    # Verify exact real modality-split NB3 + Decision billing persisted in raw_out & .qa.json
    # NB3: 1500*1.5/1e6 (0.00225) + 1800*7.5/1e6 (0.0135) + 1680*30/1e6 (0.0504) = 0.06615
    # Decision: 3000*0.1/1e6 = 0.0003 -> Total = 0.06645
    billing = raw_out["billing"]
    assert billing["cost_source"] == "usage_metadata"
    assert billing["decision_qa_calls"] == 1
    assert billing["helium_qa_calls"] == 0
    assert billing["genmedia_vlm_qa_calls"] == 1
    assert billing["nb3_input_tokens"] == 1500
    assert billing["nb3_thought_tokens"] == 1800
    assert billing["nb3_image_output_tokens"] == 1680
    assert billing["actual_api_cost_usd"] == pytest.approx(0.06645, abs=1e-6)
    assert raw_out["cohesion_score"] == pytest.approx(4.6, abs=1e-3)
    assert raw_out["gate_b5_metrics"]["qa_stage"] == "decision_fast_pass"

    qa_json = json.loads((out_dir / "fast_pass_plate.qa.json").read_text(encoding="utf-8"))
    assert qa_json["billing"]["nb3_thought_tokens"] == 1800
    assert qa_json["billing"]["cost_source"] == "usage_metadata"
    assert qa_json["billing"]["actual_api_cost_usd"] == pytest.approx(0.06645, abs=1e-6)


def test_gate_b5_decision_escalates_selectively_to_helium_on_ocr_and_low_conf(
    tmp_path: Path,
) -> None:
    book_dir = tmp_path / "lectures" / "test_book_v6"
    out_dir = book_dir / "ch01" / "assets"
    bible = _make_mock_visual_bible(book_dir)
    plate = _make_chalk_opaque_plate(200, 150)

    # Case A: Decision flags visible text (noul=0.72) while cohesion passes -> ONLY Helium OCR called!
    # Then surgical retry chains previous_interaction_id and passes Decision fast path on attempt 1!
    client_ocr = Full2027MockClient(
        interaction_results=[
            _make_interaction([plate], interaction_id="ix_ocr_0"),
            _make_interaction([plate], interaction_id="ix_ocr_1"),
        ],
        decision_results=[
            SimpleNamespace(
                answers=_passing_decision_answers(text_noul=0.72, text_conf=0.72),
                usage=SimpleNamespace(total_input_tokens=3000, total_output_tokens=0),
            ),
            SimpleNamespace(
                answers=_passing_decision_answers(text_noul=0.02, text_conf=0.98),
                usage=SimpleNamespace(total_input_tokens=3000, total_output_tokens=0),
            ),
        ],
        helium_results=[
            SimpleNamespace(
                parsed=genmedia_assets.OcrHygieneResult(
                    has_text=True, detected_tokens=["LABEL_42"]
                ),
                usage_metadata=SimpleNamespace(
                    prompt_token_count=2000,
                    cached_content_token_count=0,
                    candidates_token_count=20,
                    thoughts_token_count=100,
                ),
            )
        ],
    )

    raw_ocr = genmedia_assets.render_genmedia_asset(
        asset_id="ocr_escalate",
        producer="editorial_plate",
        spec={"prompt": "Minimal warm chalkboard workflow"},
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        batch=True,
        client=client_ocr,
    )
    assert raw_ocr["fallback_used"] is False
    assert len(client_ocr.decision_calls) == 2
    assert len(client_ocr.helium_calls) == 1  # ONLY OCR check escalated, zero Helium cohesion call!
    assert client_ocr.helium_calls[0]["model"] == "gemini-helium"
    assert client_ocr.interaction_calls[1]["previous_interaction_id"] == "ix_ocr_0"
    assert "LABEL_42" in client_ocr.interaction_calls[1]["input"][0]["text"]
    assert raw_ocr["billing"]["decision_qa_calls"] == 2
    assert raw_ocr["billing"]["helium_qa_calls"] == 1
    assert raw_ocr["billing"]["service_tier"] == "standard"
    assert (
        raw_ocr["billing"]["batch_fallback_reason"]
        == "previous_interaction_id_requires_standard_interactions"
    )

    # Case B: Low confidence on a binary cohesion flag (< 0.70) escalates ONLY Helium cohesion check!
    baked, tel = genmedia_assets.postprocess_genmedia_plate(plate, transparent_rgba=False)
    client_low_conf = Full2027MockClient(
        decision_results=[
            SimpleNamespace(
                answers=_passing_decision_answers(
                    binary_overrides={"bas_theme_palette_match": (0.80, 0.55)}
                ),
                usage=SimpleNamespace(total_input_tokens=3000, total_output_tokens=0),
            )
        ],
        helium_results=[
            SimpleNamespace(
                parsed=genmedia_assets.CohesionAuditResult(
                    cohesion_score=3.4,
                    bas_theme_palette_match=False,
                    critique="Background slightly too bright.",
                ),
                usage_metadata=SimpleNamespace(
                    prompt_token_count=4000,
                    cached_content_token_count=2000,
                    candidates_token_count=40,
                    thoughts_token_count=200,
                ),
            )
        ],
    )
    res_low = genmedia_assets.run_gate_b5_qa(
        baked_img=baked,
        telemetry=tel,
        transparent_rgba=False,
        subject_prompt="Chalkboard seminar scale",
        client=client_low_conf,
    )
    assert res_low.passed is False
    assert res_low.decision_qa_calls == 1
    assert res_low.helium_qa_calls == 1  # ONLY cohesion escalated; OCR trusted from Decision 2!
    assert res_low.vlm_qa_calls == 2
    assert "bas_theme_palette_match" in res_low.failed_checks
    assert "cohesion_score_low" in res_low.failed_checks
    assert client_low_conf.helium_calls[0]["model"] == "gemini-helium"


# ---------------------------------------------------------------------------
# 5. Visual Bible V6: Default Medium Thinking, `--thinking-level` CLI & Usage
# ---------------------------------------------------------------------------


def test_visual_bible_thinking_level_cli_flag_and_usage_telemetry(tmp_path: Path) -> None:
    assert visual_bible.DEFAULT_NB3_THINKING_LEVEL == "medium"
    assert visual_bible.NB3_THINKING_OVERHEAD_USD == pytest.approx(0.018)

    book_dir = tmp_path / "lectures" / "v6_hero_book"
    env = dict(os.environ)
    env.pop("GEMINI_API_KEY", None)

    # Dry-run CLI tests for default (medium) and explicit --thinking-level high / minimal
    for flag_args, expected_level, expected_cost in [
        ([], "medium", 0.2052),
        (["--thinking-level", "minimal"], "minimal", 0.1632),
        (["--thinking-level", "high"], "high", 0.2862),
    ]:
        proc = subprocess.run(
            [
                sys.executable,
                str(VISUAL_BIBLE_PY),
                "--book-dir",
                str(book_dir),
                "--init-book",
                "--dry-run",
                "--json",
                *flag_args,
            ],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        assert proc.returncode == 0, f"stderr={proc.stderr}"
        report = json.loads(proc.stdout)
        assert report["thinking_level"] == expected_level
        assert report["estimated_cost_usd"] == pytest.approx(expected_cost, abs=1e-4)
        nb3_plates = [p for p in report["plates"] if not p["deterministic"]]
        assert all(p["generation_config"] == {"thinking_level": expected_level} for p in nb3_plates)

    # Real usage telemetry wiring in init_book_visual_bible
    plate_usage = SimpleNamespace(
        total_input_tokens=1000,
        total_cached_tokens=0,
        total_output_tokens=1680,
        total_thought_tokens=2000,
        output_tokens_by_modality=[SimpleNamespace(modality="image", tokens=1680)],
    )
    plates_out = [
        _make_chalk_opaque_plate(320, 180),
        _make_rgba_cutout_plate(256, 256, box=(48, 48, 208, 208)),
        _make_rgba_cutout_plate(280, 210, box=(50, 40, 230, 170)),
    ]
    client = Full2027MockClient(
        interaction_results=[
            _make_interaction([im], interaction_id=f"ix_vb_{i}", usage=plate_usage)
            for i, im in enumerate(plates_out)
        ]
    )
    res = visual_bible.init_book_visual_bible(book_dir, client=client, thinking_level="medium")
    assert res["ok"] is True
    assert res["thinking_level"] == "medium"
    assert len(client.interaction_calls) == 3
    assert all(
        c["generation_config"] == {"thinking_level": "medium"} for c in client.interaction_calls
    )
    # Per plate: 1000*1.5/1e6 (0.0015) + 2000*7.5/1e6 (0.015) + 1680*30/1e6 (0.0504) = 0.0669
    # 3 plates = 0.2007
    assert res["actual_api_cost_usd"] == pytest.approx(0.2007, abs=1e-6)
    assert res["usage_summary"]["calls"] == 3
    assert res["usage_summary"]["total_thought_tokens"] == 6000
    assert res["usage_summary"]["cost_sources"] == {"usage_metadata": 3, "estimate": 0}
