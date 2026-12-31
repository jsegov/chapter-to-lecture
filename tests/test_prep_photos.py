"""Tests for Stage 0 textbook photo & PDF normalization (`scripts/prep_photos.py`)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
PREP_PY = SCRIPTS_DIR / "prep_photos.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import prep_photos
import schemas


def _draw_crisp_text_page(width: int = 768, height: int = 1024) -> Image.Image:
    """Synthesize a crisp white book page with high-contrast synthetic text lines."""
    img = Image.new("RGB", (width, height), (242, 242, 240))
    draw = ImageDraw.Draw(img)
    for row in range(60, height - 60, 28):
        for col in range(70, width - 90, 22):
            # Draw sharp crisp strokes mimicking printed glyphs
            draw.rectangle([col, row, col + 12, row + 10], outline=(20, 20, 20), width=2)
            draw.line([(col + 2, row + 5), (col + 10, row + 5)], fill=(15, 15, 15), width=2)
    return img


def _draw_two_page_spread(
    width: int = 1200,
    height: int = 900,
    gutter_x: int = 610,
) -> Image.Image:
    """Synthesize a landscape 2-page spread with crisp text columns and a dark center spine."""
    img = Image.new("RGB", (width, height), (240, 240, 238))
    draw = ImageDraw.Draw(img)

    # Dark spine valley centered at gutter_x
    for dx in range(-28, 29):
        x = gutter_x + dx
        if 0 <= x < width:
            val = int(95 + 145 * (abs(dx) / 28.0) ** 1.4)
            draw.line([(x, 0), (x, height)], fill=(val, val, val))

    # Crisp synthetic glyphs on left and right pages
    for row in range(70, height - 70, 26):
        for col in range(60, gutter_x - 70, 22):
            draw.rectangle([col, row, col + 11, row + 9], outline=(20, 20, 20), width=2)
        for col in range(gutter_x + 60, width - 70, 22):
            draw.rectangle([col, row, col + 11, row + 9], outline=(20, 20, 20), width=2)

    return img


def _write_minimal_two_page_pdf(pdf_path: Path) -> None:
    """Write a minimal valid 2-page PDF file using pure Python bytes (zero external PDF libs)."""
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 5 0 R /Resources << /Font << /F1 7 0 R >> >> >>\nendobj\n"
        ),
        (
            b"4 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 6 0 R /Resources << /Font << /F1 7 0 R >> >> >>\nendobj\n"
        ),
        (
            b"5 0 obj\n<< /Length 73 >>\nstream\n"
            b"BT /F1 24 Tf 72 700 Td (Page 1: Chance-Corrected Agreement) Tj ET\n"
            b"endstream\nendobj\n"
        ),
        (
            b"6 0 obj\n<< /Length 70 >>\nstream\n"
            b"BT /F1 24 Tf 72 700 Td (Page 2: Synthetic OER Equation) Tj ET\n"
            b"endstream\nendobj\n"
        ),
        (b"7 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"),
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode())
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode())

    buf.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
        ).encode()
    )
    pdf_path.write_bytes(bytes(buf))


def test_natural_sort_orders_photo_1_through_10(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw_photos"
    raw_dir.mkdir()
    page = _draw_crisp_text_page(600, 800)
    for i in range(1, 11):
        page.save(raw_dir / f"photo-{i}.jpg", format="JPEG", quality=92)

    ws = tmp_path / "lectures" / "open_stats" / "ch01_order"
    report, cached = prep_photos.prep_photos(workspace=ws, inputs=[raw_dir])
    assert cached is False
    assert report.raw_file_count == 10
    assert report.normalized_page_count == 10
    assert [Path(p.source_raw_file).name for p in report.pages] == [
        f"photo-{i}.jpg" for i in range(1, 11)
    ]


def test_exif_rotated_portrait_auto_orients_and_does_not_split(tmp_path: Path) -> None:
    raw_dir = tmp_path / "exif_inputs"
    raw_dir.mkdir()
    # Save landscape raw pixel buffer (1024x768) with EXIF Orientation=6 (rotate 90 CW -> 768x1024)
    raw_landscape = _draw_crisp_text_page(1024, 768)
    exif = raw_landscape.getexif()
    exif[274] = 6  # Rotate 90 CW -> portrait after exif_transpose
    jpeg_path = raw_dir / "photo-1.jpg"
    raw_landscape.save(jpeg_path, format="JPEG", quality=95, exif=exif.tobytes())

    ws = tmp_path / "lectures" / "open_stats" / "ch01_exif"
    report, _ = prep_photos.prep_photos(workspace=ws, inputs=[jpeg_path])

    assert report.spreads_split_count == 0
    assert report.normalized_page_count == 1
    p = report.pages[0]
    assert p.spread_side == "single"
    assert p.width_px == 768
    assert p.height_px == 1024
    assert p.original_aspect_ratio < 1.0


def test_two_page_spread_spine_valley_split_with_overlap(tmp_path: Path) -> None:
    spread_path = tmp_path / "spread.jpg"
    spread = _draw_two_page_spread(width=1200, height=900, gutter_x=610)
    spread.save(spread_path, format="JPEG", quality=95)

    ws = tmp_path / "lectures" / "open_stats" / "ch01_spread"
    report, _ = prep_photos.prep_photos(workspace=ws, inputs=[spread_path], overlap_pct=0.04)

    assert report.spreads_split_count == 1
    assert report.normalized_page_count == 2
    assert report.has_critical_warnings is False

    left_p, right_p = report.pages
    assert left_p.spread_side == "left"
    assert right_p.spread_side == "right"
    assert left_p.normalized_path == "inputs/normalized/p001_left.png"
    assert right_p.normalized_path == "inputs/normalized/p001_right.png"

    # Expected overlap_px = round(1200 * 0.04) = 48 -> sum of half widths = 1200 + 2*48 = 1296
    assert left_p.width_px + right_p.width_px == 1200 + 2 * 48
    # Spine x_split should be located right near gutter_x=610 (within +-20px)
    inferred_split = left_p.width_px - 48
    assert abs(inferred_split - 610) <= 20
    assert left_p.blur_score >= 60.0
    assert right_p.blur_score >= 60.0


def test_blur_glare_and_low_res_quality_gates(tmp_path: Path) -> None:
    # 1. Severely blurred page -> blur_critical
    crisp = _draw_crisp_text_page(768, 1024)
    blurred = crisp.filter(ImageFilter.GaussianBlur(radius=9.0))
    blur_path = tmp_path / "blurred.png"
    blurred.save(blur_path)

    ws_blur = tmp_path / "lectures" / "open_stats" / "ch01_blur"
    report_blur, _ = prep_photos.prep_photos(workspace=ws_blur, inputs=[blur_path])
    assert report_blur.has_critical_warnings is True
    assert any(
        w.code == "blur_critical" and w.severity == "critical" and w.retake_recommended
        for w in report_blur.warnings
    )

    # 2. Specular glare + low resolution
    glare_arr = np.asarray(_draw_crisp_text_page(400, 500)).copy()
    glare_arr[120:260, 80:320, :] = 255  # bright glare hotspot over text patches
    glare_path = tmp_path / "glare.png"
    Image.fromarray(glare_arr).save(glare_path)

    ws_glare = tmp_path / "lectures" / "open_stats" / "ch01_glare"
    report_glare, _ = prep_photos.prep_photos(workspace=ws_glare, inputs=[glare_path])
    codes = {w.code for w in report_glare.warnings}
    assert "specular_glare" in codes
    assert "low_resolution" in codes


def test_synthetic_two_page_pdf_via_pypdfium2(tmp_path: Path) -> None:
    pdf_path = tmp_path / "chapter_sample.pdf"
    _write_minimal_two_page_pdf(pdf_path)

    ws = tmp_path / "lectures" / "open_stats" / "ch01_pdf"
    report, _ = prep_photos.prep_photos(workspace=ws, inputs=[pdf_path], pdf_dpi=200)

    assert report.raw_file_count == 1
    assert report.normalized_page_count == 2
    assert report.spreads_split_count == 0
    for page in report.pages:
        assert page.spread_side == "single"
        out_file = ws / page.normalized_path
        assert out_file.is_file()
        assert max(page.width_px, page.height_px) <= 2400


def test_idempotent_cache_hit_and_cli_json_output(tmp_path: Path) -> None:
    src_path = tmp_path / "photo-1.png"
    _draw_crisp_text_page(768, 1024).save(src_path)
    ws = tmp_path / "lectures" / "open_stats" / "ch01_cache"

    proc1 = subprocess.run(
        [
            sys.executable,
            str(PREP_PY),
            "--workspace",
            str(ws),
            "--inputs",
            str(src_path),
            "--book-id",
            "open_stats",
            "--chapter-id",
            "ch01_cache",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc1.returncode == 0, f"stderr={proc1.stderr}"
    summary1 = json.loads(proc1.stdout)
    assert summary1["cached"] is False
    assert summary1["normalized_page_count"] == 1

    # Verify atomic project.json and PrepReport schema validity
    manifest = schemas.load_project_manifest(ws / "project.json")
    assert manifest.stages.prep.status == "done"
    assert manifest.stages.prep.input_hash == summary1["input_hash"]

    norm_png = ws / "inputs" / "normalized" / "p001_single.png"
    mtime_first = norm_png.stat().st_mtime_ns

    # Second identical run hits cache without rewriting normalized PNG
    proc2 = subprocess.run(
        [
            sys.executable,
            str(PREP_PY),
            "--workspace",
            str(ws),
            "--inputs",
            str(src_path),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc2.returncode == 0, f"stderr={proc2.stderr}"
    summary2 = json.loads(proc2.stdout)
    assert summary2["cached"] is True
    assert norm_png.stat().st_mtime_ns == mtime_first


@pytest.mark.skipif(
    not os.environ.get("CTL_CH4_PHOTOS_DIR"),
    reason="Opt-in local test against private Chapter 4 photos (set CTL_CH4_PHOTOS_DIR).",
)
def test_real_chapter4_ten_photos_produce_19_clean_pages(tmp_path: Path) -> None:
    photos_dir = Path(os.environ["CTL_CH4_PHOTOS_DIR"])
    assert photos_dir.is_dir()

    ws = tmp_path / "lectures" / "evals_for_ai_engineers" / "ch04_collaborative_eval"
    report, cached = prep_photos.prep_photos(
        workspace=ws,
        inputs=[photos_dir],
        book_id="evals_for_ai_engineers",
        chapter_id="ch04_collaborative_eval",
        chapter_title="Collaborative Evaluation Practices",
    )

    assert cached is False
    assert report.raw_file_count == 10
    assert report.spreads_split_count == 9
    assert report.normalized_page_count == 19
    assert report.has_critical_warnings is False

    # photo-1.jpg is single portrait first; photo-10.jpg is split last
    assert report.pages[0].source_raw_file == "inputs/raw/photo-1.jpg"
    assert report.pages[0].spread_side == "single"
    assert report.pages[-2].source_raw_file == "inputs/raw/photo-10.jpg"
    assert report.pages[-2].spread_side == "left"
    assert report.pages[-1].source_raw_file == "inputs/raw/photo-10.jpg"
    assert report.pages[-1].spread_side == "right"

    # All 19 PNGs exist and prep_report.json validates cleanly via PrepReport
    for page in report.pages:
        assert (ws / page.normalized_path).is_file()
    reloaded_report = schemas.PrepReport.model_validate_json(
        (ws / "inputs" / "normalized" / "prep_report.json").read_text(encoding="utf-8")
    )
    assert reloaded_report.normalized_page_count == 19


def test_relative_workspace_dot_resolves_real_book_and_chapter_slugs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "stat_thinking" / "ch05_sampling"
    ws.mkdir(parents=True)
    src = tmp_path / "photo-1.png"
    _draw_crisp_text_page(600, 800).save(src)

    monkeypatch.chdir(ws)
    report, cached = prep_photos.prep_photos(workspace=Path("."), inputs=[src])
    assert cached is False
    assert report.normalized_page_count == 1

    manifest = schemas.load_project_manifest(ws / "project.json")
    assert manifest.book_id == "stat_thinking"
    assert manifest.chapter_id == "ch05_sampling"


def test_corrupt_image_and_pdf_preserve_prior_normalized_outputs_and_prune_stale(
    tmp_path: Path,
) -> None:
    p1 = tmp_path / "photo-1.png"
    p2 = tmp_path / "photo-2.png"
    _draw_crisp_text_page(600, 800).save(p1)
    _draw_crisp_text_page(620, 820).save(p2)

    ws = tmp_path / "lectures" / "open_stats" / "ch02_nondestructive"
    report_ok, _ = prep_photos.prep_photos(workspace=ws, inputs=[p1, p2])
    assert report_ok.normalized_page_count == 2

    norm_dir = ws / "inputs" / "normalized"
    orig_p1_bytes = (norm_dir / "p001_single.png").read_bytes()
    orig_p2_bytes = (norm_dir / "p002_single.png").read_bytes()
    orig_report_text = (norm_dir / "prep_report.json").read_text(encoding="utf-8")

    # 1. Corrupt image after a valid image must raise PrepInputError and preserve ALL prior outputs
    corrupt_img = tmp_path / "photo-99-corrupt.jpg"
    corrupt_img.write_bytes(b"not a valid jpeg payload")
    with pytest.raises(prep_photos.PrepInputError, match="Failed to decode image"):
        prep_photos.prep_photos(workspace=ws, inputs=[p1, corrupt_img], force=True)

    assert (norm_dir / "p001_single.png").read_bytes() == orig_p1_bytes
    assert (norm_dir / "p002_single.png").read_bytes() == orig_p2_bytes
    assert (norm_dir / "prep_report.json").read_text(encoding="utf-8") == orig_report_text
    assert not list(norm_dir.glob(".prep_stage_*"))

    # CLI exits cleanly with code 2 (no raw traceback)
    proc_img = subprocess.run(
        [
            sys.executable,
            str(PREP_PY),
            "--workspace",
            str(ws),
            "--inputs",
            str(corrupt_img),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_img.returncode == 2
    assert json.loads(proc_img.stdout)["status"] == "error"

    # 2. Corrupt PDF must raise PrepInputError (CLI exit 2) and preserve ALL prior outputs
    corrupt_pdf = tmp_path / "broken.pdf"
    corrupt_pdf.write_bytes(b"%PDF-1.4\ncorrupt-payload")
    with pytest.raises(prep_photos.PrepInputError, match="Failed to open PDF"):
        prep_photos.prep_photos(workspace=ws, inputs=[corrupt_pdf], force=True)

    assert (norm_dir / "p001_single.png").read_bytes() == orig_p1_bytes
    assert (norm_dir / "p002_single.png").read_bytes() == orig_p2_bytes
    assert (norm_dir / "prep_report.json").read_text(encoding="utf-8") == orig_report_text

    proc_pdf = subprocess.run(
        [
            sys.executable,
            str(PREP_PY),
            "--workspace",
            str(ws),
            "--inputs",
            str(corrupt_pdf),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_pdf.returncode == 2
    assert json.loads(proc_pdf.stdout)["status"] == "error"

    # 3. Clean re-run with fewer inputs (1 page instead of 2) prunes stale p002_single.png
    report_shrink, _ = prep_photos.prep_photos(workspace=ws, inputs=[p1], force=True)
    assert report_shrink.normalized_page_count == 1
    assert (norm_dir / "p001_single.png").is_file()
    assert not (norm_dir / "p002_single.png").exists()


def test_render_pdf_pages_streams_lazily_as_generator(tmp_path: Path) -> None:
    import inspect
    from collections.abc import Iterator

    pdf_path = tmp_path / "stream_sample.pdf"
    _write_minimal_two_page_pdf(pdf_path)

    gen = prep_photos._render_pdf_pages(pdf_path, pdf_dpi=150)
    assert inspect.isgenerator(gen)
    assert isinstance(gen, Iterator)

    page1 = next(gen)
    assert isinstance(page1, Image.Image)
    assert page1.mode == "RGB"
    page1.close()

    page2 = next(gen)
    assert isinstance(page2, Image.Image)
    assert page2.mode == "RGB"
    page2.close()

    with pytest.raises(StopIteration):
        next(gen)
