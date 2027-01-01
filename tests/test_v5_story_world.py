"""100%-offline unit & CLI tests for Milestone 2B Story World Kit (`visual_bible.py` + prop evolution).

Covers Spec 2 §4.1–§4.3 and §7.3:
  1. Zero ``scipy`` imports in ``visual_bible.py`` (AST check).
  2. ``BookVisualBible.world_kit`` & ``BookMemory.world_bible`` backward compatibility +
     strict zero-chapter label validator (rejecting ``"Chapter N"`` / ``"Ch. N"``).
  3. ``visual_bible.py --init-world --dry-run`` CLI offline (``$0.00``, zero API key, zero disk writes).
  4. Mocked ``init_world_kit()`` generating 4K World Map (``5440x3060``), lean unmuscled 6-pose
     RGBA silhouette sheet + tight-alpha-bbox 768x768 slicer, and ``33x33x33`` ``book_unifier.cube``
     WITHOUT altering the 4-plate ``BookVisualBible.visual_bible_sha256``, while syncing
     ``BookMemory.world_bible`` and supporting cache hits, ``--approve``, and ``--regenerate-world``.
  5. Tight-alpha-bbox cell slicer edge cases: aligned bottom baselines (``y_bottom ≈ 0.90``),
     ``min_alpha == 0``, zero border clipping even on near-clipped cells, plus empty/fused rejection.
  6. Optional ``--auto-locate-districts`` via ``gemini_qa.run_helium_structured_audit()``.
  7. Stateful ``world_prop_id`` prop evolution (``reference_lock``, ``hard_mask``, ``stateful_chain``
     + 55-day retention expiry fallback) via ``genmedia_assets.py``.
"""

from __future__ import annotations

import ast
import base64
import io
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
VISUAL_BIBLE_PY = SCRIPTS_DIR / "visual_bible.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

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


def _make_obsidian_plate(
    width: int, height: int, *, accent: tuple[int, int, int] = (88, 196, 221)
) -> Image.Image:
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    arr[..., :3] = (6, 9, 15)
    arr[..., 3] = 255
    arr[height // 4 : 3 * height // 4, width // 4 : 3 * width // 4, :3] = (22, 27, 34)
    arr[height // 3 : height // 2, width // 3 : width // 2, :3] = accent
    return Image.fromarray(arr, mode="RGBA")


def _make_synthetic_3x2_silhouette_sheet(
    width: int = 1800,
    height: int = 1200,
    *,
    empty_cell: int | None = None,
    solid_opaque_cell: int | None = None,
) -> Image.Image:
    """Build a realistic 3x2 RGBA silhouette sheet with deliberate per-cell vertical offsets.

    Cell 0 sits high in its cell, Cell 5 sits nearly clipped at the bottom edge (mimicking
    prototype ``pose_6_aligned`` y=829/832 near-clip), and faint alpha<8 noise + border divider
    pixels are injected to test Stage 1 fringe cleanup & inner border shaving.
    """
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    cell_w = width // 3
    cell_h = height // 2

    # Residual 2px alignment grid border inside cell edges (should be shaved by 8px guard)
    arr[:, cell_w - 1 : cell_w + 1, :] = (22, 27, 34, 255)
    arr[:, 2 * cell_w - 1 : 2 * cell_w + 1, :] = (22, 27, 34, 255)
    arr[cell_h - 1 : cell_h + 1, :, :] = (22, 27, 34, 255)

    rim_colors = [
        (88, 196, 221),  # curious cyan
        (255, 255, 0),  # skeptical amber
        (252, 98, 85),  # conflicted coral
        (92, 208, 179),  # focused teal
        (88, 196, 221),  # eureka cyan
        (131, 193, 103),  # aligned emerald
    ]
    # Deliberately staggered vertical placements inside each cell
    y_spans = [
        (0.08, 0.62),  # high
        (0.18, 0.78),  # centered
        (0.24, 0.86),  # low
        (0.15, 0.80),  # mid
        (0.10, 0.75),  # tall dynamic
        (0.32, 0.985),  # near-bottom clip!
    ]

    for idx in range(6):
        row = idx // 3
        col = idx % 3
        x0 = col * cell_w
        y0 = row * cell_h

        if solid_opaque_cell == idx:
            arr[y0 : y0 + cell_h, x0 : x0 + cell_w, :3] = (22, 27, 34)
            arr[y0 : y0 + cell_h, x0 : x0 + cell_w, 3] = 255
            continue
        if empty_cell == idx:
            # Only sub-threshold micro-alpha dust (< 8)
            arr[y0 + 50 : y0 + 80, x0 + 50 : x0 + 80, :] = (255, 255, 255, 5)
            continue

        # Inject faint alpha=4 dust that Stage 1 must zero out
        arr[y0 + 18 : y0 + 28, x0 + 18 : x0 + 28, :] = (240, 240, 240, 4)

        yf0, yf1 = y_spans[idx]
        fy0 = y0 + int(cell_h * yf0)
        fy1 = y0 + int(cell_h * yf1)
        fig_h = max(40, fy1 - fy0)
        cx = x0 + cell_w // 2
        torso_half_w = max(24, fig_h // 5)

        # Head + lean torso mannequin silhouette (obsidian #161B22 with thin rim accent)
        head_r = max(14, fig_h // 9)
        head_cy = fy0 + head_r
        yy, xx = np.ogrid[y0 : y0 + cell_h, x0 : x0 + cell_w]
        head_mask = (xx - cx) ** 2 + (yy - head_cy) ** 2 <= head_r**2
        sub = arr[y0 : y0 + cell_h, x0 : x0 + cell_w]
        sub[head_mask, :3] = (22, 27, 34)
        sub[head_mask, 3] = 255

        # Torso + legs block
        ty0 = fy0 + 2 * head_r
        tx0 = cx - torso_half_w
        tx1 = cx + torso_half_w
        arr[ty0:fy1, tx0:tx1, :3] = (22, 27, 34)
        arr[ty0:fy1, tx0:tx1, 3] = 255

        # Thin luminous rim edge
        arr[ty0:fy1, tx0 : tx0 + 5, :3] = rim_colors[idx]
        arr[ty0:fy1, tx1 - 5 : tx1, :3] = rim_colors[idx]

        # Distinct gesture arm for eureka vs aligned
        if idx == 4:
            # Raised index gesture + floating cyan spark
            arr[fy0 : fy0 + fig_h // 2, tx1 : tx1 + 22, :3] = rim_colors[idx]
            arr[fy0 : fy0 + fig_h // 2, tx1 : tx1 + 22, 3] = 255

    return Image.fromarray(arr, mode="RGBA")


def _make_interaction(
    img: Image.Image, *, interaction_id: str = "ix_world", usage: Any = None
) -> Any:
    b64 = base64.b64encode(_encode_png(img)).decode("ascii")
    return SimpleNamespace(
        id=interaction_id,
        steps=[
            SimpleNamespace(
                content=[SimpleNamespace(type="image", mime_type="image/png", data=b64)]
            )
        ],
        usage=usage,
    )


class MockWorldClient:
    """Offline mock client supporting NB3 `.interactions.create` & Helium `.models.generate_content`."""

    def __init__(
        self,
        *,
        interaction_results: list[Any],
        helium_results: list[Any] | None = None,
    ) -> None:
        self._ix = list(interaction_results)
        self._hel = list(helium_results or [])
        self.interaction_calls: list[dict[str, Any]] = []
        self.helium_calls: list[dict[str, Any]] = []
        self.interactions = SimpleNamespace(create=self._create_ix)
        self.models = SimpleNamespace(generate_content=self._gen_content)

    def _create_ix(self, **kwargs: Any) -> Any:
        self.interaction_calls.append(kwargs)
        idx = min(len(self.interaction_calls) - 1, len(self._ix) - 1)
        res = self._ix[idx]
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


def _seed_initialized_book(book_dir: Path) -> dict[str, Any]:
    """Bootstrap a valid 4-plate BookVisualBible offline using a tiny mocked NB3 client."""
    plates = [
        _make_obsidian_plate(320, 180),
        _make_obsidian_plate(256, 256),
        _make_obsidian_plate(280, 210),
    ]
    # Make plates 2 & 3 RGBA with transparent corners
    for i in (1, 2):
        arr = np.asarray(plates[i].convert("RGBA")).copy()
        arr[:20, :, 3] = 0
        arr[-20:, :, 3] = 0
        arr[:, :20, 3] = 0
        arr[:, -20:, 3] = 0
        plates[i] = Image.fromarray(arr, mode="RGBA")

    client = MockWorldClient(
        interaction_results=[
            _make_interaction(im, interaction_id=f"ix_p{i}") for i, im in enumerate(plates)
        ]
    )
    bm = schemas.BookMemory(
        book_id=book_dir.name,
        book_title="Evals for AI Engineers",
    )
    schemas.save_book_memory(bm, book_dir / "book_memory.json")
    return visual_bible.init_book_visual_bible(book_dir, client=client)


# ---------------------------------------------------------------------------
# 1. Zero-scipy AST Guard & Zero-Chapter Label Schema Purity
# ---------------------------------------------------------------------------


def test_visual_bible_zero_scipy_imports() -> None:
    tree = ast.parse(VISUAL_BIBLE_PY.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("scipy"), f"Forbidden scipy import: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("scipy"), f"Forbidden scipy import: {node.module}"


def test_world_district_rejects_chapter_number_leaks_and_allows_domain_names() -> None:
    # Domain-named district with internal chapter_id passes cleanly
    valid = schemas.WorldDistrictRecord(
        district_id="alignment_plaza",
        label="Alignment Plaza",
        stage_tag="STAGE 2B · ALIGNMENT PLAZA",
        center_norm=(0.48, 0.44),
        zoom_scale=2.42,
        chapter_id="ch04_collaborative_eval",
    )
    assert valid.label == "Alignment Plaza"

    # Leaking "Chapter 4" or "Ch. 5" in label or stage_tag must fail validation
    for bad_label in ("Chapter 4: Alignment", "Ch. 5 Judges", "CHAPTER 12"):
        with pytest.raises(ValidationError, match="chapter"):
            schemas.WorldDistrictRecord(
                district_id="bad_dist",
                label=bad_label,
                stage_tag="STAGE 2 · ALIGNMENT",
                center_norm=(0.5, 0.5),
            )
    with pytest.raises(ValidationError, match="chapter"):
        schemas.WorldDistrictRecord(
            district_id="bad_tag",
            label="Alignment Plaza",
            stage_tag="Chapter 4 · Alignment",
            center_norm=(0.5, 0.5),
        )


# ---------------------------------------------------------------------------
# 2. Tight-Alpha-BBox 6-Pose Silhouette Cell Slicer (Pure NumPy + Pillow)
# ---------------------------------------------------------------------------


def test_slice_silhouette_pose_sheet_uniform_768_aligned_baselines_zero_clip(
    tmp_path: Path,
) -> None:
    sheet = _make_synthetic_3x2_silhouette_sheet(1800, 1200)
    sheet_path = tmp_path / "visual_bible" / "silhouette_poses_rgba.png"
    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(sheet_path, format="PNG")

    poses_dir = tmp_path / "visual_bible" / "poses"
    records = visual_bible.slice_silhouette_pose_sheet(
        sheet_path,
        poses_dir,
        book_dir=tmp_path,
    )

    assert set(records.keys()) == set(visual_bible.SILHOUETTE_POSE_ORDER)

    baselines: list[float] = []
    for idx, pose_name in enumerate(visual_bible.SILHOUETTE_POSE_ORDER, start=1):
        rec = records[pose_name]
        assert rec.pose == pose_name
        assert rec.path == f"visual_bible/poses/pose_{idx}_{pose_name}.png"
        assert rec.width_px == 768
        assert rec.height_px == 768
        assert 0.02 <= rec.opaque_fraction <= 0.70

        pose_file = tmp_path / rec.path
        assert pose_file.is_file()
        with Image.open(pose_file) as im:
            assert im.size == (768, 768)
            assert im.mode == "RGBA"
            arr = np.asarray(im, dtype=np.uint8)

        alpha = arr[..., 3]
        assert int(alpha.min()) == 0
        # Zero edge clipping on all 4 outer 1px borders (fixes prototype y=829/832 clip!)
        assert int(alpha[0, :].max()) == 0
        assert int(alpha[-1, :].max()) == 0
        assert int(alpha[:, 0].max()) == 0
        assert int(alpha[:, -1].max()) == 0

        # Tight bbox aligned to bottom baseline ~0.90 with >= 10% margins
        y_bottom = rec.tight_bbox.y + rec.tight_bbox.h
        assert rec.tight_bbox.x >= 0.095
        assert rec.tight_bbox.y >= 0.095
        assert rec.tight_bbox.x + rec.tight_bbox.w <= 0.905
        assert y_bottom == pytest.approx(0.90, abs=0.005)
        baselines.append(y_bottom)

    # All 6 poses share virtually identical bottom baseline (zero vertical pop on swaps!)
    assert max(baselines) - min(baselines) <= 0.005


def test_slice_silhouette_pose_sheet_rejects_empty_and_solid_opaque_cells(tmp_path: Path) -> None:
    empty_sheet = _make_synthetic_3x2_silhouette_sheet(900, 600, empty_cell=2)
    with pytest.raises(visual_bible.VisualBibleError, match="empty"):
        visual_bible.slice_silhouette_pose_sheet(empty_sheet, tmp_path / "empty_out")

    solid_sheet = _make_synthetic_3x2_silhouette_sheet(900, 600, solid_opaque_cell=4)
    with pytest.raises(visual_bible.VisualBibleError, match="transparent"):
        visual_bible.slice_silhouette_pose_sheet(solid_sheet, tmp_path / "solid_out")


# ---------------------------------------------------------------------------
# 3. Mocked `--init-world` Lifecycle, Cache Isolation, LUT & Auto-Locate Districts
# ---------------------------------------------------------------------------


def test_init_world_kit_preserves_4plate_hash_syncs_book_memory_and_auto_locates(
    tmp_path: Path,
) -> None:
    book_dir = tmp_path / "lectures" / "evals_for_ai_engineers"
    init_book_res = _seed_initialized_book(book_dir)
    orig_4plate_sha = init_book_res["visual_bible_sha256"]

    # Create a canonical running-case prop plate to register inside world_spec
    canonical_prop = book_dir / "visual_bible" / "prop_real_estate_duplex.png"
    _make_obsidian_plate(160, 120).save(canonical_prop, format="PNG")

    world_spec = {
        "world_archetype": "cyclic_lifecycle_campus",
        "scope_mode": "full_book",
        "districts": [
            {
                "district_id": "intake_observatory",
                "label": "Intake Observatory",
                "stage_tag": "STAGE 1 · INTAKE OBSERVATORY",
                "center_norm": (0.20, 0.35),
                "accent_hex": "#58C4DD",
                "status": "completed",
            },
            {
                "district_id": "alignment_plaza",
                "label": "Alignment Plaza",
                "stage_tag": "STAGE 2B · ALIGNMENT PLAZA",
                "center_norm": (0.50, 0.45),
                "accent_hex": "#FFFF00",
                "status": "active",
                "chapter_id": "ch04_collaborative_eval",
            },
            {
                "district_id": "measure_foundry",
                "label": "Measure Foundry",
                "stage_tag": "STAGE 3 · MEASURE FOUNDRY",
                "center_norm": (0.78, 0.40),
                "accent_hex": "#5CD0B3",
                "status": "upcoming",
            },
        ],
        "recurring_case_props": {
            "real_estate_duplex": {
                "prop_id": "real_estate_duplex",
                "domain_role": "Real-estate AI assistant running case",
                "canonical_plate": "visual_bible/prop_real_estate_duplex.png",
                "canonical_sha256": schemas.file_sha256(canonical_prop),
            }
        },
    }

    # Mock 4K world map (scaled down in test for speed, still 16:9) + 3x2 silhouette sheet
    world_map_img = _make_obsidian_plate(1280, 720, accent=(92, 208, 179))
    sil_sheet_img = _make_synthetic_3x2_silhouette_sheet(1200, 800)

    map_usage = SimpleNamespace(
        total_input_tokens=1600,
        total_cached_tokens=0,
        total_output_tokens=3780,
        total_thought_tokens=1800,
        output_tokens_by_modality=[SimpleNamespace(modality="image", tokens=3780)],
    )
    sil_usage = SimpleNamespace(
        total_input_tokens=1400,
        total_cached_tokens=0,
        total_output_tokens=1680,
        total_thought_tokens=1500,
        output_tokens_by_modality=[SimpleNamespace(modality="image", tokens=1680)],
    )
    located_payload = visual_bible.DistrictLocationAuditResult(
        districts=[
            visual_bible.LocatedDistrictPoint(district_id="intake_observatory", u=0.18, v=0.31),
            visual_bible.LocatedDistrictPoint(district_id="alignment_plaza", u=0.52, v=0.47),
            visual_bible.LocatedDistrictPoint(district_id="measure_foundry", u=0.81, v=0.39),
        ]
    )
    helium_resp = SimpleNamespace(
        parsed=located_payload,
        usage_metadata=SimpleNamespace(
            prompt_token_count=2000,
            cached_content_token_count=0,
            candidates_token_count=90,
            thoughts_token_count=120,
        ),
    )

    client = MockWorldClient(
        interaction_results=[
            _make_interaction(world_map_img, interaction_id="ix_map_4k", usage=map_usage),
            _make_interaction(sil_sheet_img, interaction_id="ix_sil_sheet", usage=sil_usage),
        ],
        helium_results=[helium_resp],
    )

    res = visual_bible.init_world_kit(
        book_dir,
        world_spec=world_spec,
        auto_locate_districts_flag=True,
        client=client,
    )

    assert res["ok"] is True
    assert res["dry_run"] is False
    # CRITICAL CACHE-ISOLATION RULE: 4-plate visual_bible_sha256 MUST stay identical!
    assert res["visual_bible_sha256"] == orig_4plate_sha
    assert res["world_kit_sha256"].startswith("sha256:")
    assert set(res["generated_artifacts"]) == {
        "world_map_4k",
        "silhouette_poses_rgba",
        "book_unifier_cube",
    }

    # Verify NB3 request contracts (4K opaque map + 2K 3:2 transparent silhouette sheet + strict prompt lock)
    assert len(client.interaction_calls) == 2
    map_call = client.interaction_calls[0]
    assert map_call["response_format"]["image_size"] == "4K"
    assert map_call["response_format"]["aspect_ratio"] == "16:9"
    assert map_call["response_format"]["background"] == "opaque"
    assert map_call["store"] is True
    assert "chapter" not in map_call["input"][0]["text"].lower()

    sil_call = client.interaction_calls[1]
    assert sil_call["response_format"]["image_size"] == "2K"
    assert sil_call["response_format"]["aspect_ratio"] == "3:2"
    assert sil_call["response_format"]["background"] == "transparent"
    sil_prompt = sil_call["input"][0]["text"]
    assert (
        "lean, minimalist, unmuscled, gender-neutral abstract architectural mannequin" in sil_prompt
    )
    assert "NO sculpted pectorals, heroic anatomy, or armored torso" in sil_prompt
    for pose_name in visual_bible.SILHOUETTE_POSE_ORDER:
        assert pose_name in sil_prompt

    # Verify Helium auto-locate-districts ran once and updated (u, v) coordinates
    assert len(client.helium_calls) == 1
    assert client.helium_calls[0]["model"] == "gemini-helium"

    # Verify all generated files on disk (including .cube LUT & compat map alias & 6 poses)
    assert (book_dir / "visual_bible" / "world_map_4k.png").is_file()
    assert (book_dir / "visual_bible" / "ref_world_map_4k.png").is_file()
    assert (book_dir / "visual_bible" / "world_map_preview_1080p.png").is_file()
    assert (book_dir / "visual_bible" / "silhouette_poses_rgba.png").is_file()
    assert (book_dir / "visual_bible" / "book_unifier.cube").is_file()
    for idx, pose_name in enumerate(visual_bible.SILHOUETTE_POSE_ORDER, start=1):
        assert (book_dir / "visual_bible" / "poses" / f"pose_{idx}_{pose_name}.png").is_file()

    # Verify strict Pydantic schema validation of visual_bible.json AND book_memory.json
    rc_vb, _ = schemas.validate_artifact("visual_bible", book_dir / "visual_bible.json")
    rc_bm, _ = schemas.validate_artifact("book_memory", book_dir / "book_memory.json")
    assert rc_vb == 0
    assert rc_bm == 0

    reloaded_bible = schemas.load_visual_bible(book_dir / "visual_bible.json")
    assert reloaded_bible.visual_bible_sha256 == orig_4plate_sha
    assert reloaded_bible.world_kit is not None
    assert reloaded_bible.world_kit.book_lut_cube_path == "visual_bible/book_unifier.cube"
    assert reloaded_bible.world_kit.book_lut_cube_sha256 == schemas.file_sha256(
        book_dir / "visual_bible" / "book_unifier.cube"
    )
    assert len(reloaded_bible.world_kit.silhouette_poses) == 6

    reloaded_bm = schemas.load_book_memory(book_dir / "book_memory.json")
    assert reloaded_bm.world_bible is not None
    assert reloaded_bm.world_bible.silhouette_pose_dir == "visual_bible/poses"
    assert reloaded_bm.world_bible.districts["alignment_plaza"].center_norm == (0.52, 0.47)
    assert reloaded_bm.world_bible.districts["measure_foundry"].center_norm == (0.81, 0.39)
    assert "real_estate_duplex" in reloaded_bm.world_bible.recurring_case_props
    assert len(reloaded_bm.world_bible.diegetic_motif_grammar) == 6

    # Second call without --force must hit 100% cache (0 API calls, $0.00!)
    cached_client = MockWorldClient(interaction_results=[])
    cached_res = visual_bible.init_world_kit(book_dir, world_spec=world_spec, client=cached_client)
    assert len(cached_client.interaction_calls) == 0
    assert cached_res["generated_artifacts"] == []
    assert cached_res["estimated_cost_usd"] == 0.0
    assert cached_res["visual_bible_sha256"] == orig_4plate_sha

    # --approve marks both bible and world_kit approved without altering either SHA-256
    app_res = visual_bible.approve_visual_bible(book_dir)
    assert app_res["approved"] is True
    assert app_res["visual_bible_sha256"] == orig_4plate_sha
    approved_bible = schemas.load_visual_bible(book_dir / "visual_bible.json")
    assert approved_bible.world_kit is not None
    assert approved_bible.world_kit.approved is True

    # --regenerate-world lut recompiles ONLY the .cube LUT at $0 (0 NB3 calls)
    regen_lut_client = MockWorldClient(interaction_results=[])
    regen_res = visual_bible.init_world_kit(
        book_dir,
        world_spec=world_spec,
        regenerate_target="lut",
        client=regen_lut_client,
    )
    assert len(regen_lut_client.interaction_calls) == 0
    assert regen_res["generated_artifacts"] == ["book_unifier_cube"]
    assert regen_res["visual_bible_sha256"] == orig_4plate_sha


# ---------------------------------------------------------------------------
# 4. Offline `--init-world --dry-run` CLI Subprocess Contract
# ---------------------------------------------------------------------------


def test_cli_init_world_dry_run_offline_and_chapter_leak_rejection(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "systems_book"
    env = dict(os.environ)
    env.pop("GEMINI_API_KEY", None)

    proc = subprocess.run(
        [
            sys.executable,
            str(VISUAL_BIBLE_PY),
            "--book-dir",
            str(book_dir),
            "--init-world",
            "--scope",
            "single_chapter",
            "--archetype",
            "layered_elevation_observatory",
            "--auto-locate-districts",
            "--dry-run",
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}"
    report = json.loads(proc.stdout)
    assert report["ok"] is True
    assert report["action"] == "init_world"
    assert report["dry_run"] is True
    assert report["scope_mode"] == "single_chapter"
    assert report["world_archetype"] == "layered_elevation_observatory"
    assert report["auto_locate_districts"] is True
    assert report["api_calls_planned"] == 3  # 4K map + 6-pose sheet + Helium locator
    assert len(report["districts"]) == 4  # 4-Act single-chapter territories
    assert "NO sculpted pectorals" in report["silhouette_sheet_prompt"]
    assert not (book_dir / "visual_bible.json").exists()
    assert not (book_dir / "visual_bible").exists()

    # World spec containing "Chapter 4" leak must fail cleanly with exit 2
    bad_spec = tmp_path / "bad_world_spec.json"
    bad_spec.write_text(
        json.dumps(
            {
                "districts": [
                    {
                        "district_id": "bad_ch4",
                        "label": "Chapter 4 Plaza",
                        "stage_tag": "STAGE 2",
                        "center_norm": [0.5, 0.5],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    proc_bad = subprocess.run(
        [
            sys.executable,
            str(VISUAL_BIBLE_PY),
            "--book-dir",
            str(book_dir),
            "--init-world",
            "--world-spec",
            str(bad_spec),
            "--dry-run",
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stdout)
    assert err["ok"] is False


# ---------------------------------------------------------------------------
# 5. Stateful Diegetic Prop Evolution (`world_prop_id`, `hard_mask`, 55-day TTL)
# ---------------------------------------------------------------------------


def test_world_prop_id_evolution_reference_lock_hard_mask_and_retention(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "evals_book"
    ws_dir = book_dir / "ch04"
    out_dir = ws_dir / "04_scenes" / "scene_02_duplex" / "assets"
    _seed_initialized_book(book_dir)
    bible = schemas.load_visual_bible(book_dir / "visual_bible.json")

    # Register canonical Duplex prop in BookMemory.world_bible
    canon_plate = book_dir / "visual_bible" / "duplex_canonical.png"
    _make_obsidian_plate(200, 150, accent=(255, 255, 0)).save(canon_plate, format="PNG")
    bm = schemas.load_book_memory(book_dir / "book_memory.json")
    bm.world_bible = schemas.WorldBibleRegistry(
        recurring_case_props={
            "real_estate_duplex": schemas.RecurringPropRecord(
                prop_id="real_estate_duplex",
                domain_role="Real-estate AI assistant running case",
                canonical_plate="visual_bible/duplex_canonical.png",
                canonical_sha256=schemas.file_sha256(canon_plate),
                last_interaction_id="ix_duplex_state0",
                last_interaction_at=datetime.now(UTC) - timedelta(days=5),
            )
        }
    )
    schemas.save_book_memory(bm, book_dir / "book_memory.json")

    evolved_plate = _make_obsidian_plate(200, 150, accent=(88, 196, 221))

    # 1) reference_lock: auto-injects canonical prop plate via extra_reference_paths & updates BookMemory
    client_ref = MockWorldClient(
        interaction_results=[_make_interaction(evolved_plate, interaction_id="ix_duplex_cal")]
    )
    raw_ref = genmedia_assets.render_genmedia_asset(
        asset_id="duplex_calibrated",
        producer="editorial_plate",
        spec={
            "world_prop_id": "real_estate_duplex",
            "evolution_mode": "reference_lock",
            "base_state": "canonical",
            "target_state": "calibrated",
            "prompt": "Keep exact isometric duplex from continuity_ref_1 and add cyan rubric plane.",
        },
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        workspace_dir=ws_dir,
        skip_vlm_qa=True,
        client=client_ref,
    )
    assert raw_ref["fallback_used"] is False
    assert raw_ref["interaction_id"] == "ix_duplex_cal"
    assert raw_ref["gate_b5_metrics"]["interaction_id"] == "ix_duplex_cal"
    # 1 text prompt + 3 Bible refs + 1 auto-injected canonical Duplex prop = 5 input blocks!
    call0 = client_ref.interaction_calls[0]
    assert len(call0["input"]) == 1 + 3 + 1
    assert call0["store"] is True
    assert "continuity_ref_1" in call0["input"][0]["text"]
    assert "real_estate_duplex" in call0["input"][0]["text"]

    # BookMemory updated with new calibrated state & interaction ID
    bm_after = schemas.load_book_memory(book_dir / "book_memory.json")
    assert bm_after.world_bible is not None
    prop_after = bm_after.world_bible.recurring_case_props["real_estate_duplex"]
    assert prop_after.last_interaction_id == "ix_duplex_cal"
    assert "calibrated" in prop_after.state_plates

    # 2) hard_mask mode: passes binary mask + base_image with annotations metadata
    mask_png = ws_dir / "duplex_mask.png"
    mask_arr = np.zeros((150, 200), dtype=np.uint8)
    mask_arr[40:110, 95:105] = 255
    Image.fromarray(mask_arr, mode="L").save(mask_png, format="PNG")

    client_mask = MockWorldClient(
        interaction_results=[_make_interaction(evolved_plate, interaction_id="ix_duplex_mask")]
    )
    raw_mask = genmedia_assets.render_genmedia_asset(
        asset_id="duplex_masked",
        producer="editorial_plate",
        spec={
            "world_prop_id": "real_estate_duplex",
            "evolution_mode": "hard_mask",
            "mask_path": str(mask_png),
            "prompt": "Illuminate only the masked dividing plane in cyan.",
        },
        out_dir=out_dir,
        visual_bible=bible,
        book_dir=book_dir,
        workspace_dir=ws_dir,
        skip_vlm_qa=True,
        client=client_mask,
    )
    assert raw_mask["fallback_used"] is False
    mask_call = client_mask.interaction_calls[0]
    assert mask_call["annotations"] == [
        {"type": "image_metadata", "reference_type": "base_image"},
        {"type": "image_metadata", "reference_type": "mask"},
    ]

    # 3) 55-day Paid retention expiry check: fresh ID chains; >55-day-old ID falls back cleanly
    fresh_info = genmedia_assets.resolve_world_prop_references(
        {"world_prop_id": "real_estate_duplex", "evolution_mode": "stateful_chain"},
        book_dir=book_dir,
    )
    assert fresh_info["previous_interaction_id"] == "ix_duplex_mask"
    assert fresh_info["retention_expired"] is False

    expired_info = genmedia_assets.resolve_world_prop_references(
        {"world_prop_id": "real_estate_duplex", "evolution_mode": "stateful_chain"},
        book_dir=book_dir,
        now=datetime.now(UTC) + timedelta(days=60),
    )
    assert expired_info["previous_interaction_id"] is None
    assert expired_info["retention_expired"] is True
    assert expired_info["prop_plate_path"] == canon_plate


def test_alignment_grid_is_transparent_rgba_and_slicer_keys_opaque_dark_void_sheet(
    tmp_path: Path,
) -> None:
    """Regression test: alignment grid must be RGBA transparent, and opaque dark-void NB3 sheets must slice cleanly."""
    grid_bytes = visual_bible.build_silhouette_alignment_grid(width=600, height=400)
    with Image.open(io.BytesIO(grid_bytes)) as grid_im:
        assert grid_im.mode == "RGBA"
        grid_arr = np.asarray(grid_im, dtype=np.uint8)
        assert int(grid_arr[..., 3].min()) == 0
        # Interior of cell 0 is transparent while divider line at x=200 has translucent alpha
        assert int(grid_arr[50, 50, 3]) == 0
        assert int(grid_arr[50, 200, 3]) > 0

    # Composite a synthetic 3x2 sheet onto opaque dark obsidian void (#0B0E13, alpha=254)
    rgba_sheet = _make_synthetic_3x2_silhouette_sheet(900, 600)
    bg = Image.new("RGBA", rgba_sheet.size, (11, 14, 19, 255))
    opaque_sheet = Image.alpha_composite(bg, rgba_sheet)
    opaque_arr = np.asarray(opaque_sheet, dtype=np.uint8).copy()
    opaque_arr[..., 3] = 254  # mimic NB3 opaque alpha=254 output

    records = visual_bible.slice_silhouette_pose_sheet(
        Image.fromarray(opaque_arr, mode="RGBA"),
        tmp_path / "poses_out",
        book_dir=tmp_path,
    )
    assert set(records.keys()) == set(visual_bible.SILHOUETTE_POSE_ORDER)
    for rec in records.values():
        pose_file = tmp_path / "poses_out" / Path(rec.path).name
        with Image.open(pose_file) as im:
            assert im.size == (768, 768)
            assert im.mode == "RGBA"
            a = np.asarray(im, dtype=np.uint8)[..., 3]
            assert int(a.min()) == 0
            assert int(a[0, :].max()) == 0
            assert int(a[-1, :].max()) == 0
            assert int(a[:, 0].max()) == 0
            assert int(a[:, -1].max()) == 0


def test_init_world_kit_reslices_cached_sheet_at_zero_cost_and_preserves_located_districts(
    tmp_path: Path,
) -> None:
    """Regression test: missing poses/ re-slice cached sheet at $0 and preserve auto-located (u, v)."""
    book_dir = tmp_path / "lectures" / "evals_for_ai_engineers"
    _seed_initialized_book(book_dir)

    map_img = Image.new("RGB", (640, 360), (6, 9, 15))
    sil_img = _make_synthetic_3x2_silhouette_sheet(900, 600)
    located_payload = {
        "districts": [
            {"district_id": "intake_observatory", "u": 0.19, "v": 0.38, "confidence": 0.95},
            {"district_id": "alignment_plaza", "u": 0.51, "v": 0.29, "confidence": 0.97},
        ]
    }
    first_client = MockWorldClient(
        interaction_results=[
            _make_interaction(map_img, interaction_id="ix_map"),
            _make_interaction(sil_img, interaction_id="ix_sil"),
        ],
        helium_results=[
            SimpleNamespace(
                text=json.dumps(located_payload),
                usage_metadata=SimpleNamespace(
                    prompt_token_count=1000,
                    candidates_token_count=100,
                    thoughts_token_count=0,
                    cached_content_token_count=0,
                ),
            )
        ],
    )
    res1 = visual_bible.init_world_kit(
        book_dir,
        auto_locate_districts_flag=True,
        client=first_client,
    )
    assert res1["ok"] is True
    assert len(first_client.interaction_calls) == 2

    # Delete sliced poses/ while keeping cached silhouette_poses_rgba.png; re-run with client=None ($0)
    for pf in (book_dir / "visual_bible" / "poses").glob("*.png"):
        pf.unlink()

    res2 = visual_bible.init_world_kit(book_dir, client=None)
    assert res2["ok"] is True
    assert res2["actual_api_cost_usd"] == 0.0
    assert res2["silhouette_pose_count"] == 6
    by_id = {d["district_id"]: tuple(d["center_norm"]) for d in res2["districts"]}
    assert by_id["intake_observatory"] == (0.19, 0.38)
    assert by_id["alignment_plaza"] == (0.51, 0.29)
