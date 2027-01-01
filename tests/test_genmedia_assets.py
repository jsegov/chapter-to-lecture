"""Comprehensive 100%-offline unit tests for skills/chapter-to-lecture/scripts/genmedia_assets.py.

Covers:
  1. 5-Stage Deterministic Unification Baker exact math (pure Pillow + NumPy).
  2. Verified ``gemini-nano-banana-3`` Interactions API request builder (single RGBA, custom
     ``WIDTHxHEIGHT``, multi-layer ``layers=2|3``, ``<= 14`` ref cap, banned param guard, ``--batch``).
  3. Multi-layer ``interaction.steps`` extraction (inline base64 + URI download) & per-layer billing.
  4. Gate B.5 automated cohesion QA (free NumPy short-circuit, ``gemini-3.8-flash`` OCR surgical
     retry chaining ``previous_interaction_id``, VLM cohesion rubric, safety-filter rewrite).
  5. Zero-crash clean fallback on retry exhaustion, missing ``GEMINI_API_KEY``, ``--no-genmedia``,
     ``visual_tier="deterministic_pro"``, and missing ``BookVisualBible``, plus schema round-trip
     and zero-secret-leakage checks.
"""

from __future__ import annotations

import base64
import io
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import genmedia_assets
import schemas

# ---------------------------------------------------------------------------
# Fixtures & Synthetic Image / Mock Client Helpers (100% Offline)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolate_no_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee zero live network calls or ambient GEMINI_API_KEY leakage in all tests."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


def _encode_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_chalk_opaque_plate(width: int = 240, height: int = 180) -> Image.Image:
    """Create a realistic warm_chalkboard opaque plate matching #19231F + pastel chalk accents."""
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    arr[..., 0] = 25
    arr[..., 1] = 35
    arr[..., 2] = 31
    arr[..., 3] = 255
    # Elevated matte green-slate block (#25342E)
    arr[45:135, 55:185, :3] = (37, 52, 46)
    # Restrained chalk sky blue (#93D2EC) and sage green (#8DD4A0) accent strips
    arr[60:80, 70:120, :3] = (147, 210, 236)
    arr[95:115, 125:170, :3] = (141, 212, 160)
    return Image.fromarray(arr, mode="RGBA")


def _make_rgba_cutout_plate(
    width: int = 200,
    height: int = 200,
    *,
    accent_rgb: tuple[int, int, int] = (147, 210, 236),
    box: tuple[int, int, int, int] = (50, 50, 150, 150),
) -> Image.Image:
    """Create a clean centered warm_chalkboard matte slate + pastel chalk accent RGBA cutout."""
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    x0, y0, x1, y1 = box
    arr[y0:y1, x0:x1, :3] = (37, 52, 46)
    arr[y0:y1, x0:x1, 3] = 255
    # Inner accent core
    ix0, iy0 = x0 + (x1 - x0) // 4, y0 + (y1 - y0) // 4
    ix1, iy1 = x1 - (x1 - x0) // 4, y1 - (y1 - y0) // 4
    arr[iy0:iy1, ix0:ix1, :3] = accent_rgb
    return Image.fromarray(arr, mode="RGBA")


def _make_mock_visual_bible(book_dir: Path) -> schemas.BookVisualBible:
    """Create a valid V6 4-plate BookVisualBible + style_contact_sheet.png on disk."""
    vb_dir = book_dir / "visual_bible"
    vb_dir.mkdir(parents=True, exist_ok=True)

    plate_defs: list[tuple[schemas.VisualBiblePlateId, bool, Image.Image, str]] = [
        ("ref_world_campus", False, _make_chalk_opaque_plate(128, 72), "World campus anchor"),
        ("ref_metaphor_object", True, _make_rgba_cutout_plate(96, 96), "Object anchor"),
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
        book_id="test_book",
        aesthetic_preset="warm_chalkboard",
        palette_hex=palette,
        style_lock=style_lock,
        reference_plates=records,
        style_contact_sheet_path="visual_bible/style_contact_sheet.png",
        approved=True,
        created_at=datetime.now(UTC),
        visual_bible_sha256=bible_sha,
    )


def _make_interaction_from_images(
    images: list[Image.Image],
    *,
    interaction_id: str = "ix_001",
    multi_step: bool = True,
) -> Any:
    """Build a mock ``gemini-nano-banana-3`` interaction object with ``steps``."""
    steps = []
    if multi_step:
        for im in images:
            b64 = base64.b64encode(_encode_png(im)).decode("ascii")
            steps.append(
                SimpleNamespace(
                    content=[SimpleNamespace(type="image", mime_type="image/png", data=b64)]
                )
            )
    else:
        items = [
            SimpleNamespace(
                type="image",
                mime_type="image/png",
                data=base64.b64encode(_encode_png(im)).decode("ascii"),
            )
            for im in images
        ]
        steps.append(SimpleNamespace(content=items))
    # Intentionally expose ONLY the last image as output_image to prove steps iteration works!
    last_b64 = base64.b64encode(_encode_png(images[-1])).decode("ascii")
    return SimpleNamespace(
        id=interaction_id,
        steps=steps,
        output_image=SimpleNamespace(type="image", mime_type="image/png", data=last_b64),
    )


class ScriptedMockClient:
    """Deterministic offline mock for ``google.genai.Client`` (interactions + models + files)."""

    def __init__(
        self,
        *,
        interaction_results: list[Any],
        vlm_responses: list[Any] | None = None,
        uri_blobs: dict[str, bytes] | None = None,
    ) -> None:
        self._interaction_results = list(interaction_results)
        self._vlm_responses = list(vlm_responses or [])
        self._uri_blobs = dict(uri_blobs or {})
        self.interaction_calls: list[dict[str, Any]] = []
        self.vlm_calls: list[dict[str, Any]] = []
        self.downloaded_uris: list[str] = []

        self.interactions = SimpleNamespace(create=self._create_interaction)
        self.models = SimpleNamespace(generate_content=self._generate_content)
        self.files = SimpleNamespace(download=self._download_file)

    def _create_interaction(self, **kwargs: Any) -> Any:
        self.interaction_calls.append(kwargs)
        idx = min(len(self.interaction_calls) - 1, len(self._interaction_results) - 1)
        res = self._interaction_results[idx]
        if isinstance(res, BaseException):
            raise res
        return res

    def _generate_content(self, **kwargs: Any) -> Any:
        self.vlm_calls.append(kwargs)
        if not self._vlm_responses:
            # Default clean pass based on schema
            cfg = kwargs.get("config")
            schema = getattr(cfg, "response_schema", None)
            if schema is None and isinstance(cfg, dict):
                schema = cfg.get("response_schema")
            if schema is genmedia_assets.OcrHygieneResult:
                return SimpleNamespace(
                    parsed=genmedia_assets.OcrHygieneResult(has_text=False, detected_tokens=[])
                )
            return SimpleNamespace(
                parsed=genmedia_assets.CohesionAuditResult(cohesion_score=4.7, critique="")
            )
        idx = min(len(self.vlm_calls) - 1, len(self._vlm_responses) - 1)
        res = self._vlm_responses[idx]
        if isinstance(res, BaseException):
            raise res
        return res

    def _download_file(self, *, file: str) -> bytes:
        self.downloaded_uris.append(file)
        return self._uri_blobs[file]


# ---------------------------------------------------------------------------
# 1. Dual-Polarity 5-Stage Deterministic Unification Baker Exact Math Tests
# ---------------------------------------------------------------------------


def test_baker_stage1_opaque_slate_floor_toe_and_36px_vignette() -> None:
    arr = np.zeros((200, 200, 4), dtype=np.uint8)
    # Interior pure black pixels (< 20) should lift cleanly to #19231F = (25, 35, 31)
    arr[..., :3] = (0, 0, 0)
    # Bright chalk sky-blue strip reaching the top-left border so vignette feather is observable
    arr[0:10, 0:10, :3] = (147, 210, 236)
    arr[..., 3] = 128  # Should be forced to 255 in opaque mode

    baked, tel = genmedia_assets.postprocess_genmedia_plate(
        Image.fromarray(arr, mode="RGBA"),
        transparent_rgba=False,
        saturation_boost=1.0,
        hue_pull_strength=0.0,
        vignette_feather_px=36,
    )
    out = np.asarray(baked)

    # Interior dark pixel lifted cleanly to warm_chalkboard matte slate #19231F (25, 35, 31)
    assert tuple(int(c) for c in out[100, 100, :3]) == (25, 35, 31)
    # Exact border corner (0, 0) blended to #19231F = (25, 35, 31)
    assert tuple(int(c) for c in out[0, 0, :3]) == (25, 35, 31)
    # Opaque plate forces full alpha=255 everywhere
    assert int(out[..., 3].min()) == 255
    assert tel.min_alpha == 255
    assert 0.05 <= tel.black_floor_p05 <= 0.18


def test_baker_stage1_rgba_micro_alpha_fringe_cleanup_and_interior_preservation() -> None:
    arr = np.zeros((100, 100, 4), dtype=np.uint8)
    # Micro-alpha dust (< 8) with bright white RGB halo
    arr[5:15, 5:15, :3] = (255, 255, 255)
    arr[5:15, 5:15, 3] = 5
    # Semi-transparent fringe (alpha=14 in [8, 32)) with bright white halo
    arr[20:30, 20:30, :3] = (255, 255, 255)
    arr[20:30, 20:30, 3] = 14
    # Solid interior matte green-slate block (#25342E, alpha=255)
    arr[40:70, 40:70, :3] = (37, 52, 46)
    arr[40:70, 40:70, 3] = 255

    baked, tel = genmedia_assets.postprocess_genmedia_plate(
        Image.fromarray(arr, mode="RGBA"),
        transparent_rgba=True,
        saturation_boost=1.0,
        hue_pull_strength=0.0,
    )
    out = np.asarray(baked)

    # alpha < 8 zeroed AND RGB zeroed to prevent BICUBIC halo bleed
    assert int(out[10, 10, 3]) == 0
    assert tuple(int(c) for c in out[10, 10, :3]) == (0, 0, 0)
    # Semi-transparent fringe attenuated heavily toward matte slate #19231F
    assert int(out[25, 25, 0]) < 95
    assert int(out[25, 25, 3]) == 14
    # Solid matte slate interior untouched
    assert tuple(int(c) for c in out[55, 55, :3]) == (37, 52, 46)
    assert int(out[55, 55, 3]) == 255
    assert tel.min_alpha == 0


def test_baker_stage2_soft_luminance_ceiling_and_mean_dominance_guard() -> None:
    # 1) Pure white hotspot inside matte green-slate plate -> peak_luma <= 0.90
    arr_hot = np.zeros((160, 160, 4), dtype=np.uint8)
    arr_hot[..., :3] = (25, 35, 31)
    arr_hot[70:90, 70:90, :3] = (255, 255, 255)
    arr_hot[..., 3] = 255

    _, tel_hot = genmedia_assets.postprocess_genmedia_plate(
        Image.fromarray(arr_hot, mode="RGBA"),
        transparent_rgba=False,
        saturation_boost=1.0,
    )
    assert tel_hot.post_peak_luma <= 0.90

    # 2) Overly bright mean_luma = 0.55 plate -> compresses cleanly to post_mean_luma in [0.08, 0.45]
    arr_bright = np.full((160, 160, 4), 140, dtype=np.uint8)  # 140/255 = 0.549
    arr_bright[..., 3] = 255
    _, tel_bright = genmedia_assets.postprocess_genmedia_plate(
        Image.fromarray(arr_bright, mode="RGBA"),
        transparent_rgba=False,
        saturation_boost=1.0,
        vignette_feather_px=0,
    )
    assert 0.53 <= tel_bright.pre_mean_luma <= 0.57
    assert 0.08 <= tel_bright.post_mean_luma <= 0.45


def test_baker_stage3_chromatic_pull_shifts_offbrand_magenta_leaves_slate_untouched() -> None:
    arr = np.zeros((120, 120, 4), dtype=np.uint8)
    arr[..., 3] = 255
    # Left half: matte green-slate substrate #19231F
    arr[:, :60, :3] = (25, 35, 31)
    # Right half: saturated off-brand magenta (255, 0, 200) -> hue ~313 deg (nearest chalk lavender 265.7 deg)
    arr[40:80, 70:110, :3] = (255, 0, 200)

    src_rgb = np.array([[[255 / 255.0, 0.0, 200 / 255.0]]], dtype=np.float32)
    h_before, _, _ = genmedia_assets._rgb_to_hsv(src_rgb)

    baked, _ = genmedia_assets.postprocess_genmedia_plate(
        Image.fromarray(arr, mode="RGBA"),
        transparent_rgba=True,
        saturation_boost=1.0,
        hue_pull_strength=0.25,
        peak_luma_cap=1.0,
        mean_luma_max=1.0,
    )
    out = np.asarray(baked)

    # Matte green-slate #19231F stays within +-1 LSB (zero chromatic tint!)
    slate_px = out[60, 30, :3].astype(int)
    assert np.max(np.abs(slate_px - np.array([25, 35, 31]))) <= 1

    # Off-brand magenta shifts measurably toward warm_chalkboard lavender (265.7 deg)
    mag_px = out[60, 90, :3].astype(np.float32) / 255.0
    h_after, _, _ = genmedia_assets._rgb_to_hsv(mag_px[None, None, :])
    dist_before = abs(float(h_before[0, 0]) - 265.7)
    dist_after = abs(float(h_after[0, 0]) - 265.7)
    assert dist_after < dist_before - 4.0


def test_baker_stage4_dynamic_saturation_precomp_roundtrip_and_noop() -> None:
    arr = np.zeros((100, 100, 4), dtype=np.uint8)
    arr[..., 3] = 255
    # Chalk sky blue (#93D2EC) patch on matte green-slate (#19231F)
    arr[:, :, :3] = (25, 35, 31)
    arr[25:75, 25:75, :3] = (147, 210, 236)
    src = Image.fromarray(arr, mode="RGBA")

    # With V6 warm_chalkboard saturation_boost=1.04, applying exact 1.04x boost recovers chroma!
    baked_104, tel_104 = genmedia_assets.postprocess_genmedia_plate(
        src,
        transparent_rgba=True,
        saturation_boost=1.04,
        hue_pull_strength=0.0,
        peak_luma_cap=1.0,
        mean_luma_max=1.0,
    )
    assert tel_104.saturation_precomp_applied == pytest.approx(1.0 / 1.04, abs=1e-4)

    px_baked = np.asarray(baked_104)[50, 50, :3].astype(np.float32) / 255.0
    y_val = 0.2126 * px_baked[0] + 0.7152 * px_baked[1] + 0.0722 * px_baked[2]
    px_restored = np.clip(y_val + 1.04 * (px_baked - y_val), 0.0, 1.0)
    px_orig = np.array([147, 210, 236], dtype=np.float32) / 255.0
    assert float(np.max(np.abs(px_restored - px_orig))) <= 0.02

    # With saturation_boost=1.0, chroma stays unchanged
    baked_100, tel_100 = genmedia_assets.postprocess_genmedia_plate(
        src,
        transparent_rgba=True,
        saturation_boost=1.0,
        hue_pull_strength=0.0,
        peak_luma_cap=1.0,
        mean_luma_max=1.0,
    )
    assert tel_100.saturation_precomp_applied == pytest.approx(1.0, abs=1e-5)
    px_100 = np.asarray(baked_100)[50, 50, :3].astype(np.float32) / 255.0
    assert float(np.max(np.abs(px_100 - px_orig))) <= 0.01


def test_baker_stage5_tight_alpha_bbox_exact_coordinates() -> None:
    arr = np.zeros((1000, 1000, 4), dtype=np.uint8)
    # Faint alpha=10 dust outside bbox (ignored by alpha >= 16 threshold)
    arr[10:20, 10:20, :] = (147, 210, 236, 10)
    # Exact centered 200x100 opaque sprite: x in [400, 600), y in [450, 550)
    arr[450:550, 400:600, :3] = (147, 210, 236)
    arr[450:550, 400:600, 3] = 255

    _, tel = genmedia_assets.postprocess_genmedia_plate(
        Image.fromarray(arr, mode="RGBA"),
        transparent_rgba=True,
        saturation_boost=1.04,
    )
    assert tel.subject_bounds == {"x": 0.4, "y": 0.45, "w": 0.2, "h": 0.1}


def test_baker_dual_polarity_light_paper_multiply_normalization() -> None:
    # Off-white drafting paper with pure-black ink lines -> white-point normalized + #FFFFFF edge + velvety ink floor
    arr = np.full((180, 240, 4), 240, dtype=np.uint8)
    arr[..., 3] = 255
    arr[50:130, 60:180, :3] = (
        0,
        0,
        0,
    )  # crushed ink block lifts cleanly toward #1A222D (26, 34, 45)
    arr[65:95, 85:155, :3] = (28, 77, 135)  # blueprint cobalt (#1C4D87)

    baked, tel = genmedia_assets.postprocess_genmedia_plate(
        Image.fromarray(arr, mode="RGBA"),
        transparent_rgba=False,
        theme="engineering_vellum",
        saturation_boost=1.02,
    )
    out = np.asarray(baked)
    # Outer multiply border fades cleanly to pure #FFFFFF (zero dark vignette!)
    assert tuple(int(c) for c in out[0, 0, :3]) == (255, 255, 255)
    # Crushed black interior lifted toward velvety iron-gall ink (#1A222D)
    assert int(out[55, 65, 2]) >= 35
    assert 0.62 <= tel.post_mean_luma <= 0.96
    ok, failed, _ = genmedia_assets.evaluate_baker_telemetry(
        tel, transparent_rgba=False, theme="engineering_vellum"
    )
    assert ok is True, failed


# ---------------------------------------------------------------------------
# 2. Verified `gemini-nano-banana-3` Request Builder & Multi-Layer Extraction
# ---------------------------------------------------------------------------


def test_build_nb3_request_kwargs_single_rgba_custom_size_multilayer_and_batch() -> None:
    ref_blobs = [_encode_png(_make_chalk_opaque_plate(16, 16)) for _ in range(20)]

    # Single RGBA cutout: caps refs at 14, sets background="transparent", zero banned params
    kw_single = genmedia_assets.build_nb3_request_kwargs(
        prompt="Isolated prism emblem",
        ref_images_bytes=ref_blobs,
        layers=1,
        transparent_rgba=True,
        aspect_ratio="1:1",
        image_size="1K",
    )
    assert kw_single["model"] == "gemini-nano-banana-3"
    assert len(kw_single["input"]) == 1 + 14  # 1 text + 14 capped image refs
    assert kw_single["response_format"] == {
        "type": "image",
        "mime_type": "image/png",
        "aspect_ratio": "1:1",
        "image_size": "1K",
        "background": "transparent",
    }
    assert kw_single["generation_config"] == {"thinking_level": "medium"}
    assert "service_tier" not in kw_single
    assert not (genmedia_assets.BANNED_NB3_PARAMS & set(kw_single))
    assert not (genmedia_assets.BANNED_NB3_PARAMS & set(kw_single["generation_config"]))

    # Custom WIDTHxHEIGHT: image_size in generation_config.image_config, omitted from response_format
    # batch=True on Interactions API warns & stays Standard (never emits banned service_tier="flex")
    kw_custom = genmedia_assets.build_nb3_request_kwargs(
        prompt="Widescreen editorial cutaway",
        ref_images_bytes=ref_blobs[:3],
        layers=1,
        transparent_rgba=False,
        custom_size="1920x1080",
        batch=True,
    )
    assert kw_custom["response_format"] == {
        "type": "image",
        "mime_type": "image/png",
        "background": "opaque",
    }
    assert "aspect_ratio" not in kw_custom["response_format"]
    assert "image_size" not in kw_custom["response_format"]
    assert kw_custom["generation_config"] == {
        "thinking_level": "medium",
        "image_config": {"image_size": "1920x1080"},
    }
    assert "service_tier" not in kw_custom

    # Explicit service_tier="flex" is hard-banned on NB3
    with pytest.raises(ValueError, match="flex"):
        genmedia_assets.build_nb3_request_kwargs(
            prompt="Forbidden flex",
            service_tier="flex",
        )

    # Multi-layer (layers=2..6): OMIT background from response_format
    for n_layers in (2, 3, 4, 5, 6):
        kw_multi = genmedia_assets.build_nb3_request_kwargs(
            prompt="Layered diagram",
            ref_images_bytes=ref_blobs[:3],
            layers=n_layers,
            aspect_ratio="4:3",
            image_size="2K",
        )
        assert "background" not in kw_multi["response_format"]
        assert kw_multi["response_format"]["mime_type"] == "image/png"
        assert kw_multi["response_format"]["image_size"] == "2K"

    for bad_layers in (0, 7):
        with pytest.raises(ValueError, match="layers"):
            genmedia_assets.build_nb3_request_kwargs(prompt="Bad", layers=bad_layers)


def test_extract_all_image_payloads_steps_and_uri_download() -> None:
    im0 = _make_chalk_opaque_plate(48, 36)
    im1 = _make_rgba_cutout_plate(48, 36, box=(8, 8, 40, 28))
    b0 = _encode_png(im0)
    b1 = _encode_png(im1)

    client = ScriptedMockClient(
        interaction_results=[],
        uri_blobs={"files/layer_1_uri": b1},
    )
    interaction = SimpleNamespace(
        steps=[
            SimpleNamespace(
                content=[
                    SimpleNamespace(
                        type="image",
                        mime_type="image/png",
                        data=base64.b64encode(b0).decode("ascii"),
                    )
                ]
            ),
            SimpleNamespace(
                content=[
                    SimpleNamespace(
                        type="image",
                        mime_type="image/png",
                        uri="files/layer_1_uri",
                    )
                ]
            ),
        ]
    )
    payloads = genmedia_assets.extract_all_image_payloads(interaction, client=client)
    assert len(payloads) == 2
    assert payloads[0] == b0
    assert payloads[1] == b1
    assert client.downloaded_uris == ["files/layer_1_uri"]


def test_render_genmedia_asset_single_rgba_emblem_and_schema_roundtrip(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "test_book"
    ws_dir = book_dir / "ch01"
    out_dir = ws_dir / "04_scenes" / "scene_01_intro" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    emblem = _make_rgba_cutout_plate(200, 200, box=(40, 50, 160, 150))
    client = ScriptedMockClient(
        interaction_results=[_make_interaction_from_images([emblem], interaction_id="ix_emblem")],
    )

    raw_out = genmedia_assets.render_genmedia_asset(
        asset_id="prism_emblem",
        producer="icon_emblem",
        spec={
            "prompt": "Minimal dry chalk balance scale icon with sky-blue highlights",
            "accent_hexes": ["#93D2EC"],
        },
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        workspace_dir=ws_dir,
        spec_hash_short="abcdef0123456789",
        saturation_boost=1.04,
        client=client,
    )

    assert raw_out["fallback_used"] is False
    assert raw_out["cohesion_score"] == 4.7
    assert raw_out["layers"] == {}
    assert raw_out["billing"]["genmedia_images_generated"] == 1
    assert raw_out["billing"]["genmedia_layers_billed"] == 1
    assert raw_out["billing"]["genmedia_vlm_qa_calls"] == 2
    assert raw_out["billing"]["thinking_level"] == "medium"
    assert raw_out["billing"]["cost_source"] == "estimate"
    # 1K standard = 0.0336 + 0.018 medium thinking + 2 * 0.002 Helium VLM = 0.0556
    assert raw_out["billing"]["estimated_api_cost_usd"] == pytest.approx(0.0556, abs=1e-6)

    # Verify request injected 3 Bible reference images + strict zero-text ban + background="transparent"
    assert len(client.interaction_calls) == 1
    call0 = client.interaction_calls[0]
    assert call0["response_format"]["background"] == "transparent"
    assert call0["response_format"]["image_size"] == "1K"
    assert len(call0["input"]) == 1 + 3
    assert "zero text, zero letters, zero numbers" in call0["input"][0]["text"].lower()

    # Verify tight subject_bounds and strict AssetAnchorsManifest round-trip
    assert raw_out["anchors"]["subject_bounds"] == {"x": 0.2, "y": 0.25, "w": 0.6, "h": 0.5}
    assert (out_dir / "prism_emblem.png").is_file()
    assert (out_dir / "prism_emblem.qa.json").is_file()

    manifest = schemas.AssetAnchorsManifest(
        asset_id="prism_emblem",
        producer="icon_emblem",
        spec_hash="sha256:" + "a" * 64,
        canvas_px=schemas.CanvasPx(**raw_out["canvas_px"]),
        anchors={k: schemas.NormalizedBox(**v) for k, v in raw_out["anchors"].items()},
        routes=raw_out["routes"],
        qa_checks=schemas.AssetQaChecks(**raw_out["qa_checks"]),
        layers=raw_out["layers"],
        fallback_used=raw_out["fallback_used"],
        cohesion_score=raw_out["cohesion_score"],
        gate_b5_metrics=raw_out["gate_b5_metrics"],
    )
    assert manifest.fallback_used is False


@pytest.mark.parametrize("n_layers", [2, 3])
def test_render_genmedia_asset_multilayer_extraction_and_batch_billing(
    tmp_path: Path, n_layers: int
) -> None:
    book_dir = tmp_path / "lectures" / "test_book"
    ws_dir = book_dir / "ch01"
    out_dir = ws_dir / "04_scenes" / "scene_01_intro" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    layer_imgs = [_make_chalk_opaque_plate(240, 180)]
    layer_imgs.append(
        _make_rgba_cutout_plate(240, 180, accent_rgb=(141, 212, 160), box=(30, 40, 110, 140))
    )
    if n_layers == 3:
        layer_imgs.append(
            _make_rgba_cutout_plate(240, 180, accent_rgb=(250, 169, 155), box=(130, 40, 210, 140))
        )

    client = ScriptedMockClient(
        interaction_results=[_make_interaction_from_images(layer_imgs, interaction_id="ix_ml")],
    )

    raw_out = genmedia_assets.render_genmedia_asset(
        asset_id="duplex_cutaway",
        producer="editorial_plate",
        spec={
            "prompt": "Warm chalkboard campus architectural cutaway",
            "layers": n_layers,
            "image_size": "2K",
            "aspect_ratio": "4:3",
            "layer_descriptions": [f"Layer {i} description" for i in range(n_layers)],
        },
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        workspace_dir=ws_dir,
        batch=True,
        client=client,
    )

    assert raw_out["fallback_used"] is False
    assert "background" not in client.interaction_calls[0]["response_format"]
    # Multi-layer plates never use banned service_tier="flex"; they fall back to Standard Interactions
    assert "service_tier" not in client.interaction_calls[0]

    # Verify all layer files exist + Layer 0 opaque, Layers 1..N-1 retain alpha
    assert len(raw_out["layers"]) == n_layers
    for idx in range(n_layers):
        key = f"layer_{idx}"
        assert key in raw_out["layers"]
        assert key in raw_out["anchors"]
        layer_file = out_dir / f"duplex_cutaway_layer_{idx}.png"
        assert layer_file.is_file()
        with Image.open(layer_file) as im:
            alpha = np.asarray(im.convert("RGBA"))[..., 3]
            if idx == 0:
                assert int(alpha.min()) == 255
            else:
                assert int(alpha.min()) == 0
                assert int(alpha.max()) == 255

    # Composite preview exists
    assert (out_dir / "duplex_cutaway.png").is_file()

    # Standard per-layer billing (multi-layer fallback): N * $0.0504 + $0.018 medium + 2 * $0.002 VLM
    expected_cost = round(n_layers * 0.0504 + 0.018 + 0.004, 6)
    assert raw_out["billing"]["genmedia_layers_billed"] == n_layers
    assert raw_out["billing"]["service_tier"] == "standard"
    assert (
        raw_out["billing"]["batch_fallback_reason"] == "multilayer_requires_standard_interactions"
    )
    assert raw_out["billing"]["unit_layer_cost_usd"] == pytest.approx(0.0504, abs=1e-6)
    assert raw_out["billing"]["estimated_api_cost_usd"] == pytest.approx(expected_cost, abs=1e-6)


# ---------------------------------------------------------------------------
# 3. Gate B.5 Automated Cohesion QA, Retries & Clean Fallback Tests
# ---------------------------------------------------------------------------


def test_gate_b5_ocr_failure_triggers_surgical_retry_with_previous_interaction_id(
    tmp_path: Path,
) -> None:
    book_dir = tmp_path / "lectures" / "test_book"
    out_dir = book_dir / "ch01" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    plate = _make_chalk_opaque_plate(200, 150)
    client = ScriptedMockClient(
        interaction_results=[
            _make_interaction_from_images([plate], interaction_id="ix_attempt_0"),
            _make_interaction_from_images([plate], interaction_id="ix_attempt_1"),
        ],
        vlm_responses=[
            # Attempt 0: OCR finds "HELLO", Cohesion passes (4.6) -> surgical retry!
            SimpleNamespace(
                parsed=genmedia_assets.OcrHygieneResult(has_text=True, detected_tokens=["HELLO"])
            ),
            SimpleNamespace(
                parsed=genmedia_assets.CohesionAuditResult(cohesion_score=4.6, critique="")
            ),
            # Attempt 1: OCR clean, Cohesion passes (4.8)
            SimpleNamespace(
                parsed=genmedia_assets.OcrHygieneResult(has_text=False, detected_tokens=[])
            ),
            SimpleNamespace(
                parsed=genmedia_assets.CohesionAuditResult(cohesion_score=4.8, critique="")
            ),
        ],
    )

    raw_out = genmedia_assets.render_genmedia_asset(
        asset_id="team_drift",
        producer="editorial_plate",
        spec={"prompt": "Minimalist chalk workflow diagram"},
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        client=client,
    )

    assert raw_out["fallback_used"] is False
    assert raw_out["cohesion_score"] == 4.8
    assert len(client.interaction_calls) == 2
    assert client.interaction_calls[1].get("previous_interaction_id") == "ix_attempt_0"
    assert "HELLO" in client.interaction_calls[1]["input"][0]["text"]
    assert raw_out["billing"]["genmedia_images_generated"] == 2
    assert raw_out["billing"]["genmedia_vlm_qa_calls"] == 4


def test_gate_b5_numpy_telemetry_catches_white_bg_and_short_circuits_vlm(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "test_book"
    out_dir = book_dir / "ch01" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    white_plate = Image.new("RGBA", (200, 150), (250, 250, 250, 255))
    good_plate = _make_chalk_opaque_plate(200, 150)

    client = ScriptedMockClient(
        interaction_results=[
            _make_interaction_from_images([white_plate], interaction_id="ix_white"),
            _make_interaction_from_images([good_plate], interaction_id="ix_good"),
        ],
    )

    raw_out = genmedia_assets.render_genmedia_asset(
        asset_id="chalk_prism",
        producer="editorial_plate",
        spec={"prompt": "Matte chalkboard seminar scale"},
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        client=client,
    )

    assert raw_out["fallback_used"] is False
    assert len(client.interaction_calls) == 2
    # VLM was SHORT-CIRCUITED on attempt 0 -> only 2 VLM calls total (for attempt 1)!
    assert len(client.vlm_calls) == 2
    assert raw_out["billing"]["genmedia_vlm_qa_calls"] == 2
    # Retry prompt received the warm_chalkboard matte slate critique
    retry_prompt = client.interaction_calls[1]["input"][0]["text"]
    assert "warm chalkboard" in retry_prompt.lower()
    assert "#19231f" in retry_prompt.lower()
    assert "CRITICAL FIX REQUIRED" in retry_prompt


def test_gate_b5_numpy_catches_solid_opaque_and_empty_rgba_bugs() -> None:
    solid_rgba = Image.new("RGBA", (120, 120), (25, 35, 31, 255))
    _, tel_solid = genmedia_assets.postprocess_genmedia_plate(solid_rgba, transparent_rgba=True)
    ok_solid, failed_solid, _ = genmedia_assets.evaluate_baker_telemetry(
        tel_solid, transparent_rgba=True
    )
    assert ok_solid is False
    assert "rgba_missing_transparency" in failed_solid

    empty_rgba = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
    _, tel_empty = genmedia_assets.postprocess_genmedia_plate(empty_rgba, transparent_rgba=True)
    ok_empty, failed_empty, _ = genmedia_assets.evaluate_baker_telemetry(
        tel_empty, transparent_rgba=True
    )
    assert ok_empty is False
    assert "rgba_empty_subject" in failed_empty


def test_gate_b5_exhaustion_writes_clean_fallback_without_raising(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "test_book"
    ws_dir = book_dir / "ch01"
    out_dir = ws_dir / "04_scenes" / "scene_01_intro" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    plate = _make_chalk_opaque_plate(200, 150)
    client = ScriptedMockClient(
        interaction_results=[
            _make_interaction_from_images([plate], interaction_id=f"ix_{i}") for i in range(3)
        ],
    )

    def _failing_vlm_qa(**_kwargs: Any) -> dict[str, Any]:
        return {
            "ocr": {"has_text": False, "detected_tokens": []},
            "cohesion": {
                "cohesion_score": 3.2,
                "bas_theme_palette_match": False,
                "critique": "Too glossy and bright.",
            },
        }

    raw_out = genmedia_assets.render_genmedia_asset(
        asset_id="hard_plate",
        producer="editorial_plate",
        spec={"prompt": "Complex scene"},
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        workspace_dir=ws_dir,
        expected_anchors=["subject_bounds", "layer_0", "layer_1"],
        client=client,
        qa_fn=_failing_vlm_qa,
    )

    assert raw_out["fallback_used"] is True
    assert raw_out["cohesion_score"] is None
    assert len(client.interaction_calls) == 3  # Initial + 2 retries
    assert raw_out["billing"]["genmedia_images_generated"] == 3
    assert raw_out["billing"]["genmedia_vlm_qa_calls"] == 6

    # Clean 64x64 transparent sentinel PNG written
    png_path = out_dir / "hard_plate.png"
    assert png_path.is_file()
    with Image.open(png_path) as im:
        assert im.size == (64, 64)
        assert im.mode == "RGBA"

    # Expected anchors populated so render_assets.py never raises MissingAnchorError
    for key in ("subject_bounds", "layer_0", "layer_1"):
        assert raw_out["anchors"][key] == {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}

    qa_data = json.loads((out_dir / "hard_plate.qa.json").read_text(encoding="utf-8"))
    assert qa_data["passed"] is False
    assert qa_data["fallback_used"] is True
    assert len(qa_data["attempts"]) == 3


def test_offline_fallbacks_no_api_key_no_genmedia_deterministic_pro_and_missing_bible(
    tmp_path: Path,
) -> None:
    book_dir = tmp_path / "lectures" / "test_book"
    bible = _make_mock_visual_bible(book_dir)

    cases: list[tuple[str, dict[str, Any]]] = [
        (
            "missing_api_key",
            {"visual_bible": bible, "no_genmedia": False, "visual_tier": "editorial_standard"},
        ),
        (
            "flag_no_genmedia",
            {"visual_bible": bible, "no_genmedia": True, "visual_tier": "editorial_standard"},
        ),
        (
            "tier_deterministic_pro",
            {"visual_bible": bible, "no_genmedia": False, "visual_tier": "deterministic_pro"},
        ),
        (
            "missing_bible",
            {"visual_bible": None, "no_genmedia": False, "visual_tier": "editorial_standard"},
        ),
    ]

    for asset_id, extra_kwargs in cases:
        out_dir = tmp_path / asset_id
        raw_out = genmedia_assets.render_genmedia_asset(
            asset_id=asset_id,
            producer="editorial_plate",
            spec={"prompt": "Anything"},
            out_dir=out_dir,
            book_dir=book_dir,
            client=None,
            **extra_kwargs,
        )
        assert raw_out["fallback_used"] is True
        assert raw_out["billing"]["genmedia_images_generated"] == 0
        assert raw_out["billing"]["genmedia_layers_billed"] == 0
        assert raw_out["billing"]["estimated_api_cost_usd"] == 0.0
        assert (out_dir / f"{asset_id}.png").is_file()
        assert (out_dir / f"{asset_id}.qa.json").is_file()


def test_multilayer_under_delivery_retries_and_succeeds(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "test_book"
    out_dir = book_dir / "ch01" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    l0 = _make_chalk_opaque_plate(200, 150)
    l1 = _make_rgba_cutout_plate(200, 150, box=(40, 30, 160, 120))

    client = ScriptedMockClient(
        interaction_results=[
            # Attempt 0: NB3 only returned 1 layer when 2 requested
            _make_interaction_from_images([l0], interaction_id="ix_under"),
            # Attempt 1: NB3 returns both layers cleanly
            _make_interaction_from_images([l0, l1], interaction_id="ix_ok"),
        ],
    )

    raw_out = genmedia_assets.render_genmedia_asset(
        asset_id="prism_split",
        producer="editorial_plate",
        spec={"prompt": "Split warm chalkboard scale", "layers": 2},
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        client=client,
    )

    assert raw_out["fallback_used"] is False
    assert len(client.interaction_calls) == 2
    assert len(raw_out["layers"]) == 2
    # Attempt 0 billed 1 layer + attempt 1 billed 2 layers = 3 layers total
    assert raw_out["billing"]["genmedia_layers_billed"] == 3


def test_safety_filter_rewrite_and_skip_vlm_qa_and_secret_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book_dir = tmp_path / "lectures" / "test_book"
    out_dir = book_dir / "ch01" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    # 1) Safety filter triggers 1 clinical geometric rewrite inside attempt 0 + skip_vlm_qa=True
    plate = _make_chalk_opaque_plate(200, 150)
    client_safety = ScriptedMockClient(
        interaction_results=[
            RuntimeError("Blocked by safety content_filter"),
            _make_interaction_from_images([plate], interaction_id="ix_safe"),
        ],
    )
    raw_ok = genmedia_assets.render_genmedia_asset(
        asset_id="safe_plate",
        producer="editorial_plate",
        spec={"prompt": "Team reviewers debating edge cases"},
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        skip_vlm_qa=True,
        client=client_safety,
        sleep_fn=lambda _: None,
    )
    assert raw_ok["fallback_used"] is False
    assert len(client_safety.interaction_calls) == 2
    assert "strictly abstract minimalist technical geometry" in (
        client_safety.interaction_calls[1]["input"][0]["text"].lower()
    )
    assert raw_ok["billing"]["genmedia_vlm_qa_calls"] == 0

    # 2) Secret redaction: dummy GEMINI_API_KEY echoed in an error never leaks to .qa.json
    dummy_secret = "SUPER_SECRET_UNIT_TEST_KEY_987654"
    monkeypatch.setenv("GEMINI_API_KEY", dummy_secret)

    class _Http400(RuntimeError):
        status_code = 400

    client_err = ScriptedMockClient(
        interaction_results=[_Http400(f"Upstream rejected key={dummy_secret}")],
    )
    out_err = tmp_path / "err_out"
    raw_err = genmedia_assets.render_genmedia_asset(
        asset_id="secret_guard",
        producer="editorial_plate",
        spec={"prompt": "Test"},
        out_dir=out_err,
        visual_bible=bible,
        book_dir=book_dir,
        max_retries=0,
        client=client_err,
        sleep_fn=lambda _: None,
    )
    assert raw_err["fallback_used"] is True
    qa_text = (out_err / "secret_guard.qa.json").read_text(encoding="utf-8")
    assert dummy_secret not in qa_text
    assert dummy_secret not in json.dumps(raw_err)
    assert "[REDACTED]" in qa_text


def test_render_genmedia_asset_custom_1920x1080_and_2k_billing(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "test_book"
    out_dir = book_dir / "ch01" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    plate = _make_chalk_opaque_plate(320, 180)
    client = ScriptedMockClient(
        interaction_results=[_make_interaction_from_images([plate], interaction_id="ix_custom")],
    )

    raw_out = genmedia_assets.render_genmedia_asset(
        asset_id="hero_16x9",
        producer="editorial_plate",
        spec={"prompt": "Widescreen warm chalkboard diorama", "custom_size": "1920x1080"},
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        skip_vlm_qa=True,
        client=client,
    )

    assert raw_out["fallback_used"] is False
    call0 = client.interaction_calls[0]
    assert call0["generation_config"]["image_config"] == {"image_size": "1920x1080"}
    assert "image_size" not in call0["response_format"]
    assert "aspect_ratio" not in call0["response_format"]
    assert call0["response_format"]["background"] == "opaque"
    # 1920x1080 bills at 2K standard tier: $0.0504 + $0.018 medium thinking = $0.0684
    assert raw_out["billing"]["image_size_tier"] == "2K"
    assert raw_out["billing"]["unit_layer_cost_usd"] == pytest.approx(0.0504, abs=1e-6)
    assert raw_out["billing"]["estimated_api_cost_usd"] == pytest.approx(0.0684, abs=1e-6)


def test_transport_retry_429_succeeds_while_400_fails_fast(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "test_book"
    out_dir = book_dir / "ch01" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    class _Http429(RuntimeError):
        status_code = 429

    sleeps: list[float] = []
    plate = _make_chalk_opaque_plate(200, 150)
    client = ScriptedMockClient(
        interaction_results=[
            _Http429("Rate limited"),
            _make_interaction_from_images([plate], interaction_id="ix_retry_ok"),
        ],
    )
    raw_out = genmedia_assets.render_genmedia_asset(
        asset_id="retry_429",
        producer="editorial_plate",
        spec={"prompt": "Chalkboard calibration dial"},
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        skip_vlm_qa=True,
        client=client,
        sleep_fn=sleeps.append,
    )
    assert raw_out["fallback_used"] is False
    assert len(client.interaction_calls) == 2
    assert len(sleeps) == 1


def test_submit_nb3_batch_job_uploads_jsonl_and_cleans_temp_file() -> None:
    uploaded_files: list[str] = []
    batch_calls: list[dict[str, Any]] = []

    def _upload(*, file: str, config: dict[str, Any]) -> Any:
        uploaded_files.append(file)
        assert Path(file).is_file()
        lines = Path(file).read_text(encoding="utf-8").splitlines()
        assert len(lines) == 2
        parsed0 = json.loads(lines[0])
        assert parsed0["key"] == "a1"
        assert "contents" in parsed0["request"]
        assert parsed0["request"]["generationConfig"]["responseModalities"] == ["IMAGE"]
        assert config["mime_type"] == "application/jsonl"
        return SimpleNamespace(name="files/batch_001")

    def _create_batch(**kwargs: Any) -> Any:
        batch_calls.append(kwargs)
        return SimpleNamespace(name="batches/job_001")

    mock_client = SimpleNamespace(
        files=SimpleNamespace(upload=_upload),
        batches=SimpleNamespace(create=_create_batch),
    )
    job = genmedia_assets.submit_nb3_batch_job(
        [
            {
                "key": "a1",
                "request": genmedia_assets.build_nb3_generate_content_request(prompt="p1"),
            },
            {
                "key": "a2",
                "request": genmedia_assets.build_nb3_generate_content_request(prompt="p2"),
            },
        ],
        client=mock_client,
    )
    assert job.name == "batches/job_001"
    assert len(batch_calls) == 1
    assert batch_calls[0]["model"] == "gemini-nano-banana-3"
    assert batch_calls[0]["src"] == "files/batch_001"
    # Temp JSONL cleaned up automatically
    assert not Path(uploaded_files[0]).exists()
