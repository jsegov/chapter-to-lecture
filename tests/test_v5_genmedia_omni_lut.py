"""100%-offline unit & real-FFmpeg tests for Milestone 2C (`genmedia_assets.py` + Gate 1 H6).

Covers Spec 2 §2.1 H6, §5.1–§5.3, and §7.3 under V6 3-Theme contracts:
  1. Zero ``scipy`` imports in ``genmedia_assets.py`` (AST check).
  2. Gate 1 Calibration Fix (H6):
     - ``gemini-decision-2`` ``dsg_subject_matches_prompt >= 0.65`` auto-pass (keeping
       ``bas_*`` / ``gqm_* >= 0.75`` and ``has_visible_text <= 0.20``).
     - ``gemini-helium`` escalation accepts ``cohesion_score >= 3.4`` when all 5 binary checks
       return ``True``, while still failing ``3.3`` or any failed binary flag.
  3. Stateful NB3 edit chains: ``store=True`` + ``previous_interaction_id`` Standard-only guard,
     zero Batch/Flex on chained edits, and ``interaction_id`` persistence in ``.qa.json`` &
     ``AssetAnchorsManifest.gate_b5_metrics``.
  4. ``omni_video`` producer (``render_omni_video_asset``):
     - ``first_last_interp``, ``image_to_video``, ``ambient_loop`` + duration & resolution guards.
     - ``720p`` default vs ``1080p`` full-bleed (``delivery="uri"`` + ``files.download()``).
     - 4:3 -> 16:9 corner-matched warm_chalkboard matte green-slate (#19231F) padding.
     - ``gemini_qa.run_decision_triage()`` 5-check QA (incl. ``theme_palette_cohesion``) +
       ``frame0_mae`` / ``lastframe_mae`` check.
     - Content-addressed SHA-256 disk cache hit (``$0.00``).
     - Deterministic non-sci-fi theme-native fallback MP4s (``chalk_sweep`` / ``ink_wipe`` /
       ``paper_dissolve``) on missing key / ``--no-genmedia`` / QA fail.
     - Native audio stripping (``strip_audio=True``) + opt-in ambient WAV sidecar extraction.
  5. Pure-NumPy ``33x33x33`` Adobe ``.cube`` LUT (``compile_book_unifier_cube``):
     - Valid Adobe header, exact ``35,937`` entries in ``[0.0, 1.0]``, deterministic SHA-256.
     - **Real FFmpeg ``lut3d=file=...:interp=tetrahedral`` test** verifying Omni ``[4, 10, 13]``
       black-floor lift toward ``#19231F`` ``(25, 35, 31)``, R/G/B axis ordering, ``<= 0.90`` peak
       luma (ceil ``(230, 230, 230)``), and warm_chalkboard accent hue pull!
  6. 3D Surface Normals & Matte Studio Relighting:
     - ``decode_normal_map()`` exact ``normalize(1 - 2*R, 2*G - 1, 2*B - 1)``.
     - ``render_normal_relight_frame()`` ambient clamped ``>= 0.84``, ``specular=0.08``, &
       peak luma ``<= 0.90``.
     - ``generate_surface_normals()`` NB3 ``medium`` thinking + SHA-256 cache + ``generate_normals``
       wiring in ``render_genmedia_asset()``.
     - Hard ``ValueError`` guard rejecting ``abs(depth_parallax_px) > 6`` everywhere.
"""

from __future__ import annotations

import ast
import base64
import io
import json
import shutil
import subprocess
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
GENMEDIA_PY = SCRIPTS_DIR / "genmedia_assets.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import genmedia_assets
import schemas


@pytest.fixture(autouse=True)
def _isolate_no_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee zero ambient GEMINI_API_KEY leakage in all offline tests."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


def _encode_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_chalk_plate(
    width: int = 200,
    height: int = 150,
    *,
    accent_rgb: tuple[int, int, int] = (147, 210, 236),
) -> Image.Image:
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    arr[..., :3] = (25, 35, 31)
    arr[..., 3] = 255
    arr[height // 4 : 3 * height // 4, width // 4 : 3 * width // 4, :3] = (37, 52, 46)
    arr[height // 3 : height // 2, width // 3 : 2 * width // 3, :3] = accent_rgb
    return Image.fromarray(arr, mode="RGBA")


def _make_mock_visual_bible(book_dir: Path) -> schemas.BookVisualBible:
    vb_dir = book_dir / "visual_bible"
    vb_dir.mkdir(parents=True, exist_ok=True)
    records: dict[schemas.VisualBiblePlateId, schemas.ReferencePlateRecord] = {}
    for pid, is_rgba in [
        ("ref_world_campus", False),
        ("ref_metaphor_object", True),
        ("ref_human_cast", True),
        ("ref_backdrop_texture", False),
    ]:
        im = _make_chalk_plate(128, 72)
        if is_rgba:
            arr = np.asarray(im).copy()
            arr[:10, :, 3] = 0
            im = Image.fromarray(arr, mode="RGBA")
        p = vb_dir / f"{pid}.png"
        im.save(p, format="PNG")
        records[pid] = schemas.ReferencePlateRecord(  # type: ignore[index]
            plate_id=pid,  # type: ignore[arg-type]
            path=f"visual_bible/{pid}.png",
            sha256=schemas.file_sha256(p),
            role=f"Role {pid}",
            transparent_rgba=is_rgba,
            width_px=im.width,
            height_px=im.height,
        )
    sheet_path = vb_dir / "style_contact_sheet.png"
    _make_chalk_plate(192, 108).save(sheet_path, format="PNG")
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
        book_id="test_book_2c",
        aesthetic_preset="warm_chalkboard",
        palette_hex=palette,
        style_lock=style_lock,
        reference_plates=records,
        style_contact_sheet_path="visual_bible/style_contact_sheet.png",
        approved=True,
        created_at=datetime.now(UTC),
        visual_bible_sha256=bible_sha,
    )


def _passing_gate_b5_decisions(
    *,
    overrides: dict[str, tuple[float, float]] | None = None,
    score_probs: dict[str, float] | None = None,
) -> dict[str, Any]:
    ov = overrides or {}
    ans: dict[str, Any] = {
        "has_visible_text": SimpleNamespace(type="noul", noul=0.02, confidence=0.98),
    }
    for flag in genmedia_assets._COHESION_BINARY_FLAGS:
        noul_v, conf_v = ov.get(flag, (0.90, 0.90))
        ans[flag] = SimpleNamespace(type="noul", noul=noul_v, confidence=conf_v)
    probs = score_probs or {"0": 0.0, "1": 0.0, "2": 0.0, "3": 0.5, "4": 0.5}
    raw_score = sum(int(k) * v for k, v in probs.items())
    ans["cohesion_score"] = SimpleNamespace(
        type="score",
        score=raw_score,
        confidence=0.88,
        probabilities=probs,
        legend={"0": "1", "1": "2", "2": "3", "3": "4", "4": "5"},
    )
    return ans


def _passing_omni_decisions(
    overrides: dict[str, tuple[float, float]] | None = None,
) -> dict[str, Any]:
    ov = overrides or {}
    return {
        k: SimpleNamespace(
            type="noul",
            noul=ov.get(k, (0.92, 0.92))[0],
            confidence=ov.get(k, (0.92, 0.92))[1],
        )
        for k in genmedia_assets.OMNI_DECISION_CHECKS
    }


def _make_image_interaction(img: Image.Image, *, interaction_id: str = "ix_img") -> Any:
    b64 = base64.b64encode(_encode_png(img)).decode("ascii")
    return SimpleNamespace(
        id=interaction_id,
        steps=[
            SimpleNamespace(
                content=[SimpleNamespace(type="image", mime_type="image/png", data=b64)]
            )
        ],
    )


def _make_video_interaction(
    mp4_bytes: bytes | None = None,
    *,
    uri: str | None = None,
    interaction_id: str = "ix_omni",
) -> Any:
    if uri is not None:
        item = SimpleNamespace(type="video", mime_type="video/mp4", uri=uri)
    else:
        assert mp4_bytes is not None
        item = SimpleNamespace(
            type="video",
            mime_type="video/mp4",
            data=base64.b64encode(mp4_bytes).decode("ascii"),
        )
    return SimpleNamespace(
        id=interaction_id,
        steps=[SimpleNamespace(content=[item])],
    )


class Mock2CClient:
    """Offline mock client covering `.interactions`, `.decisions`, `.models`, and `.files`."""

    def __init__(
        self,
        *,
        interaction_results: list[Any] | None = None,
        decision_results: list[Any] | None = None,
        helium_results: list[Any] | None = None,
        uri_blobs: dict[str, bytes] | None = None,
    ) -> None:
        self._ix = list(interaction_results or [])
        self._dec = list(decision_results or [])
        self._hel = list(helium_results or [])
        self._uris = dict(uri_blobs or {})
        self.interaction_calls: list[dict[str, Any]] = []
        self.decision_calls: list[dict[str, Any]] = []
        self.helium_calls: list[dict[str, Any]] = []
        self.downloaded_uris: list[str] = []

        self.interactions = SimpleNamespace(create=self._create_ix)
        self.decisions = SimpleNamespace(create=self._create_dec)
        self.models = SimpleNamespace(generate_content=self._gen_content)
        self.files = SimpleNamespace(download=self._download)

    def _create_ix(self, **kwargs: Any) -> Any:
        self.interaction_calls.append(kwargs)
        idx = min(len(self.interaction_calls) - 1, len(self._ix) - 1)
        res = self._ix[idx]
        if isinstance(res, BaseException):
            raise res
        return res

    def _create_dec(self, **kwargs: Any) -> Any:
        self.decision_calls.append(kwargs)
        idx = min(len(self.decision_calls) - 1, len(self._dec) - 1)
        res = self._dec[idx]
        if isinstance(res, BaseException):
            raise res
        return res

    def _gen_content(self, **kwargs: Any) -> Any:
        self.helium_calls.append(kwargs)
        idx = min(len(self.helium_calls) - 1, len(self._hel) - 1)
        res = self._hel[idx]
        if isinstance(res, BaseException):
            raise res
        return res

    def _download(self, *, file: str) -> bytes:
        self.downloaded_uris.append(file)
        return self._uris[file]


def _make_test_mp4_bytes(
    tmp_path: Path,
    first_img: Image.Image,
    last_img: Image.Image | None = None,
    *,
    name: str = "mock.mp4",
    resolution: str = "720p",
    duration_s: float = 0.5,
    with_audio: bool = False,
) -> bytes:
    mp4_path = tmp_path / name
    genmedia_assets._render_omni_fallback_mp4(
        mp4_path,
        first_img=first_img,
        last_img=last_img,
        mode="first_last_interp" if last_img is not None else "image_to_video",
        duration_s=duration_s,
        resolution=resolution,
        fps=10,
    )
    if with_audio:
        ffmpeg_bin = shutil.which("ffmpeg")
        assert ffmpeg_bin
        muxed = tmp_path / f"audio_{name}"
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(mp4_path),
                "-f",
                "lavfi",
                "-t",
                str(duration_s),
                "-i",
                "sine=frequency=220:sample_rate=48000",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-shortest",
                str(muxed),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return muxed.read_bytes()
    return mp4_path.read_bytes()


# ---------------------------------------------------------------------------
# 1. Zero-scipy AST Guard
# ---------------------------------------------------------------------------


def test_genmedia_assets_zero_scipy_imports() -> None:
    tree = ast.parse(GENMEDIA_PY.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("scipy"), f"Forbidden scipy import: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("scipy"), f"Forbidden scipy import: {node.module}"


# ---------------------------------------------------------------------------
# 2. Gate 1 H6 Calibration Fix (`dsg >= 0.65`, Helium `>= 3.4` w/ 5/5 flags)
# ---------------------------------------------------------------------------


def test_gate1_calibration_decision_dsg_065_and_helium_34_5of5() -> None:
    assert genmedia_assets.DECISION_DSG_NOUL_MIN == pytest.approx(0.65)
    assert genmedia_assets.DECISION_BINARY_NOUL_MIN == pytest.approx(0.75)
    assert genmedia_assets.GATE_B5_COHESION_ALL_FLAGS_MIN == pytest.approx(3.4)
    assert genmedia_assets.GATE_B5_COHESION_MIN == pytest.approx(4.0)

    plate = _make_chalk_plate(200, 150)
    baked, tel = genmedia_assets.postprocess_genmedia_plate(plate, transparent_rgba=False)

    # 1) Decision 2 fast-pass when dsg_subject_matches_prompt = 0.657 (matches live Gate 1 H6 probe!)
    client_dsg_pass = Mock2CClient(
        decision_results=[
            SimpleNamespace(
                answers=_passing_gate_b5_decisions(
                    overrides={"dsg_subject_matches_prompt": (0.657, 0.657)}
                ),
                usage=SimpleNamespace(total_input_tokens=3000, total_output_tokens=0),
            )
        ]
    )
    res_fast = genmedia_assets.run_gate_b5_qa(
        baked_img=baked,
        telemetry=tel,
        transparent_rgba=False,
        subject_prompt="Chalkboard compass",
        client=client_dsg_pass,
    )
    assert res_fast.passed is True
    assert res_fast.decision_qa_calls == 1
    assert res_fast.helium_qa_calls == 0

    # 2) bas_theme_palette_match still enforces >= 0.75 (0.70 must escalate to Helium!)
    #    And Helium scoring 3.45 with 5/5 binary flags True MUST PASS (H6 fix)!
    client_hel_pass = Mock2CClient(
        decision_results=[
            SimpleNamespace(
                answers=_passing_gate_b5_decisions(
                    overrides={"bas_theme_palette_match": (0.70, 0.85)}
                ),
                usage=SimpleNamespace(total_input_tokens=3000, total_output_tokens=0),
            )
        ],
        helium_results=[
            SimpleNamespace(
                parsed=genmedia_assets.CohesionAuditResult(
                    cohesion_score=3.45,
                    bas_theme_palette_match=True,
                    bas_accent_restraint=True,
                    bas_no_uncanny_faces=True,
                    dsg_subject_matches_prompt=True,
                    gqm_clean_edges_no_artifacts=True,
                    critique="Strong alignment, zero text or artifacts.",
                )
            )
        ],
    )
    res_hel_pass = genmedia_assets.run_gate_b5_qa(
        baked_img=baked,
        telemetry=tel,
        transparent_rgba=False,
        subject_prompt="Chalkboard compass",
        client=client_hel_pass,
    )
    assert res_hel_pass.passed is True
    assert res_hel_pass.helium_qa_calls == 1
    assert res_hel_pass.cohesion_score == pytest.approx(3.45)

    # 3) Helium scoring 3.35 with 5/5 binary flags True MUST still FAIL (< 3.4)
    client_hel_low = Mock2CClient(
        decision_results=[
            SimpleNamespace(
                answers=_passing_gate_b5_decisions(
                    overrides={"dsg_subject_matches_prompt": (0.60, 0.80)}
                ),
                usage=SimpleNamespace(total_input_tokens=3000, total_output_tokens=0),
            )
        ],
        helium_results=[
            SimpleNamespace(
                parsed=genmedia_assets.CohesionAuditResult(
                    cohesion_score=3.35,
                    critique="Too dim and blurry.",
                )
            )
        ],
    )
    res_hel_low = genmedia_assets.run_gate_b5_qa(
        baked_img=baked,
        telemetry=tel,
        transparent_rgba=False,
        subject_prompt="Chalkboard compass",
        client=client_hel_low,
    )
    assert res_hel_low.passed is False
    assert "cohesion_score_low" in res_hel_low.failed_checks

    # 4) Helium scoring 3.6 with ANY binary flag False MUST still FAIL
    client_hel_flag_fail = Mock2CClient(
        decision_results=[
            SimpleNamespace(
                answers=_passing_gate_b5_decisions(
                    overrides={"bas_theme_palette_match": (0.60, 0.80)}
                ),
                usage=SimpleNamespace(total_input_tokens=3000, total_output_tokens=0),
            )
        ],
        helium_results=[
            SimpleNamespace(
                parsed=genmedia_assets.CohesionAuditResult(
                    cohesion_score=3.6,
                    bas_theme_palette_match=False,
                    critique="Palette drift.",
                )
            )
        ],
    )
    res_flag_fail = genmedia_assets.run_gate_b5_qa(
        baked_img=baked,
        telemetry=tel,
        transparent_rgba=False,
        subject_prompt="Chalkboard compass",
        client=client_hel_flag_fail,
    )
    assert res_flag_fail.passed is False
    assert "bas_theme_palette_match" in res_flag_fail.failed_checks
    assert "cohesion_score_low" in res_flag_fail.failed_checks


# ---------------------------------------------------------------------------
# 3. Stateful NB3 Chains (`store=True`, Standard-Only, Zero Batch/Flex)
# ---------------------------------------------------------------------------


def test_nb3_stateful_chain_store_true_and_zero_batch_or_flex(tmp_path: Path) -> None:
    kw = genmedia_assets.build_nb3_request_kwargs(
        prompt="Evolve duplex to calibrated state",
        previous_interaction_id="ix_state_0",
        batch=True,
    )
    assert kw["store"] is True
    assert kw["previous_interaction_id"] == "ix_state_0"
    assert "service_tier" not in kw

    with pytest.raises(ValueError, match="flex"):
        genmedia_assets.build_nb3_request_kwargs(
            prompt="Forbidden",
            previous_interaction_id="ix_state_0",
            service_tier="flex",
        )

    with pytest.raises(ValueError, match="Batch"):
        genmedia_assets.build_nb3_generate_content_request(
            prompt="Cannot batch stateful chain",
            previous_interaction_id="ix_state_0",
        )

    # render_genmedia_asset persists interaction_id in .qa.json & gate_b5_metrics
    book_dir = tmp_path / "lectures" / "test_book_2c"
    out_dir = book_dir / "ch04" / "assets"
    bible = _make_mock_visual_bible(book_dir)
    plate = _make_chalk_plate(200, 150)

    client = Mock2CClient(
        interaction_results=[_make_image_interaction(plate, interaction_id="ix_chain_step_1")],
        decision_results=[SimpleNamespace(answers=_passing_gate_b5_decisions())],
    )
    raw = genmedia_assets.render_genmedia_asset(
        asset_id="duplex_s1",
        producer="editorial_plate",
        spec={
            "prompt": "Evolve warm chalkboard duplex",
            "previous_interaction_id": "ix_chain_step_0",
        },
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        batch=True,
        client=client,
    )
    assert raw["fallback_used"] is False
    assert raw["interaction_id"] == "ix_chain_step_1"
    assert raw["gate_b5_metrics"]["interaction_id"] == "ix_chain_step_1"
    assert client.interaction_calls[0]["store"] is True
    assert client.interaction_calls[0]["previous_interaction_id"] == "ix_chain_step_0"
    assert (
        raw["billing"]["batch_fallback_reason"]
        == "previous_interaction_id_requires_standard_interactions"
    )
    qa_json = json.loads((out_dir / "duplex_s1.qa.json").read_text(encoding="utf-8"))
    assert qa_json["interaction_id"] == "ix_chain_step_1"


# ---------------------------------------------------------------------------
# 4. `omni_video` Producer (`first_last_interp`, `image_to_video`, `ambient_loop`)
# ---------------------------------------------------------------------------


def test_omni_video_request_validation_padding_and_1080p_uri() -> None:
    # 4:3 plate auto-padded cleanly onto 16:9 corner-matched warm_chalkboard slate without stretching
    plate_4x3 = _make_chalk_plate(400, 300)
    padded = genmedia_assets.pad_frame_to_16x9(plate_4x3, target_size=(1280, 720))
    assert padded.size == (1280, 720)
    assert padded.getpixel((5, 5)) == (25, 35, 31)

    # Transparent RGBA plate with bright RGB in near-zero alpha corners composites onto #19231F
    rgba_arr = np.zeros((300, 300, 4), dtype=np.uint8)
    rgba_arr[..., :3] = (137, 152, 140)
    rgba_arr[..., 3] = 0
    rgba_arr[80:220, 80:220, :3] = (147, 210, 236)
    rgba_arr[80:220, 80:220, 3] = 255
    padded_rgba = genmedia_assets.pad_frame_to_16x9(
        Image.fromarray(rgba_arr, mode="RGBA"), target_size=(1280, 720)
    )
    assert padded_rgba.getpixel((5, 5)) == (25, 35, 31)
    assert padded_rgba.getpixel((640, 10)) == (25, 35, 31)

    img_bytes = _encode_png(padded)

    # 720p default interp request (strict VideoResponseFormatParam compliance: no mime_type, duration="4s")
    kw_720 = genmedia_assets.build_omni_video_request_kwargs(
        prompt="Gentle chalk dust sweep across campus studio",
        mode="first_last_interp",
        first_frame_bytes=img_bytes,
        last_frame_bytes=img_bytes,
        duration_s=4.0,
    )
    assert kw_720["model"] == "gemini-omni-1.2-flash"
    assert kw_720["response_format"]["resolution"] == "720p"
    assert kw_720["response_format"]["duration"] == "4s"
    assert "mime_type" not in kw_720["response_format"]
    assert "duration_seconds" not in kw_720["response_format"]
    assert "delivery" not in kw_720["response_format"]
    assert "single unbroken continuous camera shot" in kw_720["input"][0]["text"].lower()
    assert "#19231f" in kw_720["input"][0]["text"].lower()
    assert sum(1 for p in kw_720["input"] if p["type"] == "image") == 2

    # 1080p sets delivery="uri"
    kw_1080 = genmedia_assets.build_omni_video_request_kwargs(
        prompt="Full-bleed cold open",
        mode="image_to_video",
        first_frame_bytes=img_bytes,
        duration_s=12.0,
        resolution="1080p",
    )
    assert kw_1080["response_format"]["delivery"] == "uri"
    assert kw_1080["response_format"]["duration"] == "12s"
    assert "mime_type" not in kw_1080["response_format"]
    assert sum(1 for p in kw_1080["input"] if p["type"] == "image") == 1

    # ambient_loop attaches same plate twice
    kw_loop = genmedia_assets.build_omni_video_request_kwargs(
        prompt="Gentle natural studio micro-drift",
        mode="ambient_loop",
        first_frame_bytes=img_bytes,
        duration_s=5.0,
    )
    assert kw_loop["response_format"]["duration"] == "5s"
    assert sum(1 for p in kw_loop["input"] if p["type"] == "image") == 2

    # Duration bounds enforced
    with pytest.raises(ValueError, match="duration_s"):
        genmedia_assets.build_omni_video_request_kwargs(
            prompt="Too long",
            mode="first_last_interp",
            first_frame_bytes=img_bytes,
            last_frame_bytes=img_bytes,
            duration_s=12.0,
        )
    with pytest.raises(ValueError, match="duration_s"):
        genmedia_assets.build_omni_video_request_kwargs(
            prompt="Too short",
            mode="image_to_video",
            first_frame_bytes=img_bytes,
            duration_s=1.5,
        )


def test_render_omni_video_interp_qa_mae_cache_uri_and_audio_hygiene(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "test_book_2c"
    ws_dir = book_dir / "ch04"
    out_dir = ws_dir / "04_scenes" / "scene_08_close" / "assets"
    out_dir.mkdir(parents=True, exist_ok=True)
    bible = _make_mock_visual_bible(book_dir)

    p0 = out_dir / "duplex_s1.png"
    p1 = out_dir / "duplex_s3.png"
    im0 = _make_chalk_plate(320, 240, accent_rgb=(250, 169, 155))
    im1 = _make_chalk_plate(320, 240, accent_rgb=(141, 212, 160))
    im0.save(p0, format="PNG")
    im1.save(p1, format="PNG")

    mp4_bytes = _make_test_mp4_bytes(
        tmp_path,
        im0,
        im1,
        name="good_interp.mp4",
        resolution="720p",
        duration_s=0.6,
        with_audio=True,
    )

    client = Mock2CClient(
        interaction_results=[_make_video_interaction(uri="files/omni_001", interaction_id="ix_o1")],
        decision_results=[
            SimpleNamespace(
                answers=_passing_omni_decisions(),
                usage=SimpleNamespace(total_input_tokens=3000, total_output_tokens=0),
            )
        ],
        uri_blobs={"files/omni_001": mp4_bytes},
    )

    # 1) Full mocked first_last_interp with strip_audio=False -> extracts ambient WAV & keeps MP4 silent!
    res = genmedia_assets.render_omni_video_asset(
        asset_id="duplex_morph",
        spec={
            "omni_mode": "first_last_interp",
            "first_frame_path": str(p0),
            "last_frame_path": str(p1),
            "prompt": "Gentle chalk sweep resolves duplex state",
            "duration_s": 3.0,
            "resolution": "720p",
            "strip_audio": False,
        },
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        workspace_dir=ws_dir,
        client=client,
    )
    assert res["fallback_used"] is False
    assert res["cached"] is False
    assert res["frame0_mae"] <= 0.05
    assert res["lastframe_mae"] is not None and res["lastframe_mae"] <= 0.05
    assert client.downloaded_uris == ["files/omni_001"]
    assert len(client.decision_calls) == 1
    assert "theme_palette_cohesion" in client.decision_calls[0]["questions"]
    assert set(client.decision_calls[0]["questions"].keys()) == set(
        genmedia_assets.OMNI_DECISION_CHECKS
    )
    assert (out_dir / "duplex_morph.mp4").is_file()
    assert (out_dir / "duplex_morph_keyframe.png").is_file()
    assert (out_dir / "duplex_morph_ambient.wav").is_file()
    assert res["ambient_wav_path"] is not None
    # Published slot MP4 MUST be silent (`has_audio: false`) for `-c:v copy` concat!
    assert genmedia_assets._probe_mp4_meta(out_dir / "duplex_morph.mp4")["has_audio"] is False

    # 2) Second run hits SHA-256 disk cache (0 API calls, $0.00!)
    client_cached = Mock2CClient()
    res_cached = genmedia_assets.render_omni_video_asset(
        asset_id="duplex_morph",
        spec={
            "omni_mode": "first_last_interp",
            "first_frame_path": str(p0),
            "last_frame_path": str(p1),
            "prompt": "Gentle chalk sweep resolves duplex state",
            "duration_s": 3.0,
            "resolution": "720p",
            "strip_audio": False,
        },
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        workspace_dir=ws_dir,
        client=client_cached,
    )
    assert res_cached["cached"] is True
    assert res_cached["fallback_used"] is False
    assert len(client_cached.interaction_calls) == 0
    assert res_cached["billing"]["estimated_api_cost_usd"] == 0.0


def test_render_omni_video_mae_fail_qa_fail_and_offline_fallbacks(tmp_path: Path) -> None:
    out_dir = tmp_path / "assets"
    out_dir.mkdir(parents=True)
    p0 = out_dir / "f0.png"
    p1 = out_dir / "f1.png"
    im0 = _make_chalk_plate(320, 180, accent_rgb=(147, 210, 236))
    im1 = _make_chalk_plate(320, 180, accent_rgb=(141, 212, 160))
    im0.save(p0, format="PNG")
    im1.save(p1, format="PNG")

    # 1) Offline missing GEMINI_API_KEY / --no-genmedia -> non-sci-fi theme-native fallbacks ($0.00)
    for theme_id, expected_transition in (
        ("warm_chalkboard", "chalk_sweep"),
        ("engineering_vellum", "ink_wipe"),
        ("editorial_broadsheet", "paper_dissolve"),
    ):
        asset_name = f"offline_{expected_transition}"
        res_offline = genmedia_assets.render_omni_video_asset(
            asset_id=asset_name,
            spec={
                "omni_mode": "first_last_interp",
                "first_frame_path": str(p0),
                "last_frame_path": str(p1),
                "duration_s": 3.0,
            },
            out_dir=out_dir,
            theme=theme_id,
            no_genmedia=True,
        )
        assert res_offline["fallback_used"] is True
        assert res_offline["gate_b5_metrics"]["fallback_transition"] == expected_transition
        assert res_offline["billing"]["estimated_api_cost_usd"] == 0.0
        assert (out_dir / f"{asset_name}.mp4").is_file()
        assert res_offline["frame0_mae"] <= 0.05
        assert res_offline["lastframe_mae"] is not None and res_offline["lastframe_mae"] <= 0.05

    # 2) Bad MAE (wrong bright video returned by Omni) short-circuits Decisions QA -> retries -> fallback!
    wrong_white = Image.new("RGB", (320, 180), (245, 245, 245))
    bad_mp4_bytes = _make_test_mp4_bytes(
        tmp_path, wrong_white, wrong_white, name="wrong_white.mp4", duration_s=0.4
    )
    client_bad_mae = Mock2CClient(
        interaction_results=[
            _make_video_interaction(bad_mp4_bytes, interaction_id="ix_bad_0"),
            _make_video_interaction(bad_mp4_bytes, interaction_id="ix_bad_1"),
        ],
    )
    res_mae_fb = genmedia_assets.render_omni_video_asset(
        asset_id="mae_fail_clip",
        spec={
            "omni_mode": "image_to_video",
            "first_frame_path": str(p0),
            "duration_s": 3.0,
        },
        out_dir=out_dir,
        max_retries=1,
        client=client_bad_mae,
    )
    assert res_mae_fb["fallback_used"] is True
    assert len(client_bad_mae.interaction_calls) == 2
    assert len(client_bad_mae.decision_calls) == 0  # MAE short-circuited Decisions QA!
    assert (out_dir / "mae_fail_clip.mp4").is_file()

    # 3) Decisions QA failure (hallucinated text) triggers retry -> deterministic fallback MP4
    good_loop_bytes = _make_test_mp4_bytes(tmp_path, im0, im0, name="loop_src.mp4", duration_s=0.4)
    client_qa_fail = Mock2CClient(
        interaction_results=[
            _make_video_interaction(good_loop_bytes, interaction_id="ix_qa_0"),
            _make_video_interaction(good_loop_bytes, interaction_id="ix_qa_1"),
        ],
        decision_results=[
            SimpleNamespace(
                answers=_passing_omni_decisions({"zero_hallucinated_text": (0.20, 0.90)})
            ),
            SimpleNamespace(
                answers=_passing_omni_decisions({"zero_hallucinated_text": (0.25, 0.90)})
            ),
        ],
    )
    res_qa_fb = genmedia_assets.render_omni_video_asset(
        asset_id="qa_fail_loop",
        spec={
            "omni_mode": "ambient_loop",
            "first_frame_path": str(p0),
            "duration_s": 3.0,
        },
        out_dir=out_dir,
        max_retries=1,
        client=client_qa_fail,
    )
    assert res_qa_fb["fallback_used"] is True
    assert len(client_qa_fail.decision_calls) == 2
    assert (out_dir / "qa_fail_loop.mp4").is_file()


# ---------------------------------------------------------------------------
# 5. Pure-NumPy 33x33x33 `.cube` LUT + Real FFmpeg `lut3d` Verification
# ---------------------------------------------------------------------------


def test_compile_book_unifier_cube_valid_adobe_format_and_real_ffmpeg_lut3d(
    tmp_path: Path,
) -> None:
    cube1 = tmp_path / "book_unifier_1.cube"
    cube2 = tmp_path / "book_unifier_2.cube"

    info1 = genmedia_assets.compile_book_unifier_cube(cube1)
    info2 = genmedia_assets.compile_book_unifier_cube(cube2)

    assert info1["theme_id"] == "warm_chalkboard"
    assert info1["lut_size"] == 33
    assert info1["entry_count"] == 35_937
    assert info1["lut_floor_rgb"] == [25, 35, 31]
    assert info1["lut_ceil_rgb"] == [230, 230, 230]
    assert info1["peak_luma_cap"] == pytest.approx(0.90)
    # Deterministic bytes & SHA-256
    assert info1["sha256"] == info2["sha256"]
    assert cube1.read_bytes() == cube2.read_bytes()

    # Verify light_paper theme LUT compiles distinct velvety ink floor & warm paper ceiling
    cube_vellum = tmp_path / "book_unifier_vellum.cube"
    info_vellum = genmedia_assets.compile_book_unifier_cube(cube_vellum, theme="engineering_vellum")
    assert info_vellum["theme_id"] == "engineering_vellum"
    assert info_vellum["polarity"] == "light_paper"
    assert info_vellum["lut_floor_rgb"] == [26, 34, 45]
    assert info_vellum["lut_ceil_rgb"] == [243, 239, 230]
    assert info_vellum["sha256"] != info1["sha256"]

    lines = [ln.strip() for ln in cube1.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert lines[0].startswith('TITLE "')
    assert lines[1] == "DOMAIN_MIN 0.0 0.0 0.0"
    assert lines[2] == "DOMAIN_MAX 1.0 1.0 1.0"
    assert lines[3] == "LUT_3D_SIZE 33"
    data_lines = lines[4:]
    assert len(data_lines) == 35_937

    triplets = np.loadtxt(io.StringIO("\n".join(data_lines)), dtype=np.float32)
    assert triplets.shape == (35_937, 3)
    assert float(triplets.min()) >= 0.0
    assert float(triplets.max()) <= 1.0

    # Real FFmpeg `lut3d=file=...:interp=tetrahedral` verification!
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin is None:
        pytest.skip("ffmpeg not available")
    flt_out = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-filters"], capture_output=True, text=True, check=False
    ).stdout
    if "lut3d" not in flt_out:
        pytest.skip("ffmpeg built without lut3d filter")

    # Build a synthetic color-patch grid (6 patches x 64x64)
    # 0: Omni dark corner [4, 10, 13]   1: Pure black [0, 0, 0]       2: Elevated slate #25342E [37, 52, 46]
    # 3: Pure white [255, 255, 255]     4: Saturated Red [210, 30, 30] 5: Off-brand magenta [255, 0, 200]
    patches = [
        (4, 10, 13),
        (0, 0, 0),
        (37, 52, 46),
        (255, 255, 255),
        (210, 30, 30),
        (255, 0, 200),
    ]
    grid = np.zeros((64, 64 * len(patches), 3), dtype=np.uint8)
    for i, col in enumerate(patches):
        grid[:, i * 64 : (i + 1) * 64, :] = col

    in_png = tmp_path / "lut_in.png"
    out_png = tmp_path / "lut_out.png"
    Image.fromarray(grid, mode="RGB").save(in_png, format="PNG")

    escaped_cube = str(cube1).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(in_png),
            "-vf",
            f"format=rgb24,lut3d=file='{escaped_cube}':interp=tetrahedral",
            "-frames:v",
            "1",
            str(out_png),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    out_arr = np.asarray(Image.open(out_png).convert("RGB"), dtype=np.uint8)

    def _sample(idx: int) -> tuple[int, int, int]:
        px = out_arr[32, idx * 64 + 32]
        return int(px[0]), int(px[1]), int(px[2])

    # Patch 0: Omni [4, 10, 13] lifted cleanly into warm_chalkboard #19231F (25, 35, 31) range!
    omni_out = _sample(0)
    assert 23 <= omni_out[0] <= 29
    assert 33 <= omni_out[1] <= 39
    assert 29 <= omni_out[2] <= 35

    # Patch 1: Pure black [0, 0, 0] -> #19231F (25, 35, 31) within +-1 LSB
    blk_out = _sample(1)
    assert all(abs(blk_out[c] - (25, 35, 31)[c]) <= 1 for c in range(3))

    # Patch 2: Elevated matte slate #25342E (37, 52, 46) preserved within +-2 LSB
    mid_out = _sample(2)
    assert all(abs(mid_out[c] - (37, 52, 46)[c]) <= 2 for c in range(3))

    # Patch 3: Pure white [255, 255, 255] peak luma strictly <= 0.90!
    w_out = _sample(3)
    w_luma = (0.2126 * w_out[0] + 0.7152 * w_out[1] + 0.0722 * w_out[2]) / 255.0
    assert w_luma <= 0.90 + 1e-4

    # Patch 4: Saturated red stays strongly red-dominant (proves R-fastest / B-slowest order!)
    red_out = _sample(4)
    assert red_out[0] > 160 and red_out[1] < 65 and red_out[2] < 65

    # Patch 5: Off-brand magenta shifts measurably toward warm_chalkboard lavender (265.7 deg)
    mag_in = np.array([[[255.0, 0.0, 200.0]]], dtype=np.float32) / 255.0
    mag_out = np.array([[[float(c) for c in _sample(5)]]], dtype=np.float32) / 255.0
    h_in, _, _ = genmedia_assets._rgb_to_hsv(mag_in)
    h_out, _, _ = genmedia_assets._rgb_to_hsv(mag_out)
    assert abs(float(h_out[0, 0]) - 265.7) < abs(float(h_in[0, 0]) - 265.7) - 4.0


# ---------------------------------------------------------------------------
# 6. 3D Surface Normals, Ambient >= 0.84 Matte Studio Relighting & depth_parallax_px > 6 Guard
# ---------------------------------------------------------------------------


def test_decode_normal_map_and_relight_ambient_floor_and_depth_parallax_guard(
    tmp_path: Path,
) -> None:
    assert genmedia_assets.NORMAL_RELIGHT_MIN_AMBIENT == pytest.approx(0.84)
    assert genmedia_assets.NORMAL_RELIGHT_DEFAULTS["dark_matte"][
        "specular_strength"
    ] == pytest.approx(0.08)

    # 1) Exact normal decoding: N = normalize(1 - 2*R, 2*G - 1, 2*B - 1)
    norm_arr = np.zeros((2, 2, 3), dtype=np.uint8)
    norm_arr[0, 0] = (128, 128, 255)  # camera-facing -> ~(0, 0, +1)
    norm_arr[0, 1] = (255, 128, 128)  # left-facing  -> ~(-1, 0, 0)
    norm_arr[1, 0] = (0, 128, 128)  # right-facing -> ~(+1, 0, 0)
    norm_arr[1, 1] = (128, 255, 128)  # up-facing    -> ~(0, +1, 0)

    decoded = genmedia_assets.decode_normal_map(norm_arr)
    assert decoded.shape == (2, 2, 3)
    np.testing.assert_allclose(np.linalg.norm(decoded, axis=-1), np.ones((2, 2)), atol=1e-5)
    assert decoded[0, 0, 2] > 0.99
    assert decoded[0, 1, 0] < -0.99
    assert decoded[1, 0, 0] > 0.99
    assert decoded[1, 1, 1] > 0.99

    # 2) Relighting clamps ambient >= 0.84 even if caller requests ambient=0.10!
    base = np.full((64, 64, 3), (100, 100, 100), dtype=np.uint8)
    # Left half faces right (+1, 0, 0), right half faces left (-1, 0, 0)
    normals_split = np.zeros((64, 64, 3), dtype=np.uint8)
    normals_split[:, :32] = (0, 128, 128)  # N = (+1, 0, 0)
    normals_split[:, 32:] = (255, 128, 128)  # N = (-1, 0, 0)

    relit = genmedia_assets.render_normal_relight_frame(
        Image.fromarray(base, mode="RGB"),
        Image.fromarray(normals_split, mode="RGB"),
        light_dir=(1.0, 0.0, 0.0),  # Illuminates left half; right half has N·L = 0
        light_color="#F2EDE2",
        ambient=0.10,  # Intentionally below 0.84 -> MUST clamp to 0.84!
        diffuse_strength=0.45,
        specular_strength=0.0,
    )
    out = np.asarray(relit, dtype=np.float32)
    shadow_val = float(out[32, 48].mean())
    lit_val = float(out[32, 16].mean())
    # Shadow side MUST stay >= 0.84 * 100 = 84.0 (never crushes matte green-slate!)
    assert shadow_val >= 83.5
    assert lit_val > shadow_val + 25.0

    # 3) Hard ValueError guard rejecting abs(depth_parallax_px) > 6 everywhere!
    for ok_px in (-6, -3.5, 0, 6):
        assert genmedia_assets.validate_depth_parallax_px(ok_px) == float(ok_px)
        genmedia_assets.render_normal_relight_frame(
            Image.fromarray(base, mode="RGB"),
            Image.fromarray(normals_split, mode="RGB"),
            depth_parallax_px=ok_px,
        )

    for bad_px in (6.1, 7, 24, -7, -24):
        with pytest.raises(ValueError, match="depth_parallax_px"):
            genmedia_assets.validate_depth_parallax_px(bad_px)
        with pytest.raises(ValueError, match="depth_parallax_px"):
            genmedia_assets.render_normal_relight_frame(
                Image.fromarray(base, mode="RGB"),
                Image.fromarray(normals_split, mode="RGB"),
                depth_parallax_px=bad_px,
            )

    # Also rejected in render_genmedia_asset & render_omni_video_asset & generate_surface_normals!
    base_png = tmp_path / "base_plate.png"
    _make_chalk_plate(160, 120).save(base_png, format="PNG")
    with pytest.raises(ValueError, match="depth_parallax_px"):
        genmedia_assets.generate_surface_normals(base_png, tmp_path / "n.png", depth_parallax_px=12)
    with pytest.raises(ValueError, match="depth_parallax_px"):
        genmedia_assets.render_genmedia_asset(
            asset_id="bad_warp",
            producer="editorial_plate",
            spec={"prompt": "Campus building", "depth_parallax_px": 18},
            out_dir=tmp_path / "out",
            visual_bible=None,
        )
    with pytest.raises(ValueError, match="depth_parallax_px"):
        genmedia_assets.render_omni_video_asset(
            asset_id="bad_omni_warp",
            spec={"first_frame_path": str(base_png), "depth_parallax_px": 9},
            out_dir=tmp_path / "out",
        )


def test_generate_surface_normals_caching_and_editorial_plate_integration(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "test_book_2c"
    ws_dir = book_dir / "ch04"
    out_dir = ws_dir / "04_scenes" / "scene_03_relight" / "assets"
    bible = _make_mock_visual_bible(book_dir)

    plate = _make_chalk_plate(200, 150)
    normal_im = Image.new("RGB", (200, 150), (128, 128, 255))

    client = Mock2CClient(
        interaction_results=[
            _make_image_interaction(plate, interaction_id="ix_plate_base"),
            _make_image_interaction(normal_im, interaction_id="ix_plate_norm"),
        ],
        decision_results=[SimpleNamespace(answers=_passing_gate_b5_decisions())],
    )

    raw = genmedia_assets.render_genmedia_asset(
        asset_id="duplex_relight",
        producer="editorial_plate",
        spec={
            "prompt": "Warm chalkboard campus duplex ready for studio relighting",
            "generate_normals": True,
        },
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        workspace_dir=ws_dir,
        client=client,
    )
    assert raw["fallback_used"] is False
    assert "normals" in raw["layers"]
    assert (out_dir / "duplex_relight_normals.png").is_file()
    assert len(client.interaction_calls) == 2
    norm_call = client.interaction_calls[1]
    assert norm_call["generation_config"]["thinking_level"] == "medium"
    assert norm_call["response_format"]["image_size"] == "1K"
    assert "R = (1 - nx) / 2" in norm_call["input"][0]["text"]

    # Calling generate_surface_normals again on same plate hits SHA-256 cache (0 calls, $0.00!)
    cached_client = Mock2CClient()
    res_cached = genmedia_assets.generate_surface_normals(
        out_dir / "duplex_relight.png",
        out_dir / "duplex_relight_normals.png",
        client=cached_client,
    )
    assert res_cached["cached"] is True
    assert res_cached["cost_usd"] == 0.0
    assert len(cached_client.interaction_calls) == 0
