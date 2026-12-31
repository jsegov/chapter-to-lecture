"""Stage 0 deterministic textbook photo & PDF normalization (`prep_photos.py`).

Pure Pillow + NumPy + pypdfium2 (zero OpenCV, zero AGPL PyMuPDF, zero external OCR):
  1. Natural numeric filename ordering (`photo-1.jpg .. photo-10.jpg`).
  2. EXIF auto-orientation & PDF-to-PNG rasterization (200 DPI, clamped <= 2400 px).
  3. Spine-valley 2-page spread detection (`ar >= 1.20`) & overlap-protected splitting (`4%`).
  4. Pure-NumPy 4-neighbor Laplacian text-region blur, specular glare, resolution & margin gates.
  5. Writes `inputs/normalized/prep_report.json` (`PrepReport`) + atomic `project.json` update.

CLI usage:
    python prep_photos.py --workspace <chapter_dir> --inputs <dir_or_files...> [--json]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from schemas import (
    PrepPageEntry,
    PrepReport,
    ProjectManifest,
    QualityWarning,
    compute_prep_input_hash,
    file_sha256,
    load_project_manifest,
    save_json_atomic,
    save_project_manifest,
)

RASTER_EXTENSIONS: frozenset[str] = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".heic", ".heif"}
)
HEIF_EXTENSIONS: frozenset[str] = frozenset({".heic", ".heif"})
PDF_EXTENSIONS: frozenset[str] = frozenset({".pdf"})
SUPPORTED_EXTENSIONS: frozenset[str] = RASTER_EXTENSIONS | PDF_EXTENSIONS

_NATURAL_SPLIT_RE = re.compile(r"(\d+)")
_NON_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


class PrepInputError(RuntimeError):
    """Raised on missing, unsupported, or unreadable Stage 0 raw inputs."""


def natural_sort_key(name: str) -> list[tuple[int, int | str]]:
    """Return a natural sort key so ``photo-2.jpg`` precedes ``photo-10.jpg``."""
    parts = _NATURAL_SPLIT_RE.split(name.lower())
    key: list[tuple[int, int | str]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part))
    return key


def _slugify(value: str, fallback: str) -> str:
    cleaned = _NON_SLUG_RE.sub("_", value.strip().lower()).strip("_-")
    if len(cleaned) < 2 or not cleaned[0].isalnum():
        return fallback
    return cleaned[:64]


def discover_input_files(inputs: list[str | Path]) -> list[Path]:
    """Expand files/directories into a naturally sorted list of supported input paths."""
    found: list[Path] = []
    seen: set[Path] = set()

    for raw in inputs:
        path = Path(raw).expanduser()
        if not path.exists():
            raise PrepInputError(f"Input path does not exist: {path}")
        if path.is_dir():
            candidates = [
                child
                for child in path.iterdir()
                if child.is_file()
                and not child.name.startswith(".")
                and child.suffix.lower() in SUPPORTED_EXTENSIONS
            ]
            candidates.sort(key=lambda p: natural_sort_key(p.name))
            for child in candidates:
                resolved = child.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    found.append(child)
        elif path.is_file():
            if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                raise PrepInputError(
                    f"Unsupported input file extension {path.suffix!r} for {path.name}"
                )
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                found.append(path)

    if not found:
        raise PrepInputError(
            "No supported image (.jpg/.png/.webp/.heic) or .pdf files found in --inputs."
        )

    found.sort(key=lambda p: natural_sort_key(p.name))
    return found


def _ensure_heif_support(files: list[Path]) -> None:
    has_heif = any(p.suffix.lower() in HEIF_EXTENSIONS for p in files)
    if not has_heif:
        return
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except ImportError as exc:
        raise PrepInputError(
            "HEIC/HEIF photo detected, but `pillow-heif` is not installed. "
            "Convert photos to JPG/PNG (e.g., macOS `sips -s format jpeg`) or install `pillow-heif`."
        ) from exc


def stage_raw_files(source_files: list[Path], raw_dir: Path) -> list[Path]:
    """Copy source files into ``inputs/raw/`` skipping unchanged files by SHA-256."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    staged: list[Path] = []
    used_names: set[str] = set()

    for idx, src in enumerate(source_files, start=1):
        dst_name = src.name
        if dst_name.lower() in used_names:
            dst_name = f"{src.stem}_{idx:03d}{src.suffix}"
        used_names.add(dst_name.lower())

        dst = raw_dir / dst_name
        if src.resolve() == dst.resolve():
            staged.append(dst)
            continue

        src_sha = file_sha256(src)
        if dst.is_file() and file_sha256(dst) == src_sha:
            staged.append(dst)
            continue

        tmp_dst = dst.with_name(f"{dst.name}.tmp.{os.getpid()}")
        try:
            shutil.copy2(src, tmp_dst)
            os.replace(tmp_dst, dst)
        except BaseException:
            tmp_dst.unlink(missing_ok=True)
            raise
        staged.append(dst)

    staged.sort(key=lambda p: natural_sort_key(p.name))
    return staged


def _rgb_to_luminance(rgb: np.ndarray) -> np.ndarray:
    arr = rgb.astype(np.float32, copy=False)
    return 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]


def _estimate_paper_bounds(y_lum: np.ndarray) -> tuple[int, int, int, int, float]:
    """Estimate paper bounding box ``(x0, y0, x1, y1)`` and 90th-percentile luminance."""
    height, width = y_lum.shape
    p90 = float(np.percentile(y_lum, 90))
    threshold = 0.55 * p90
    if p90 <= 1.0:
        return 0, 0, width - 1, height - 1, p90

    paper_mask = y_lum > threshold
    if not np.any(paper_mask):
        return 0, 0, width - 1, height - 1, p90

    col_frac = paper_mask.mean(axis=0)
    row_frac = paper_mask.mean(axis=1)
    active_cols = np.flatnonzero(col_frac >= 0.10)
    active_rows = np.flatnonzero(row_frac >= 0.10)

    if active_cols.size < 16 or active_rows.size < 16:
        return 0, 0, width - 1, height - 1, p90

    return (
        int(active_cols[0]),
        int(active_rows[0]),
        int(active_cols[-1]),
        int(active_rows[-1]),
        p90,
    )


def find_spine_gutter_x(rgb: np.ndarray) -> int:
    """Locate the book-binding spine valley X coordinate within a 2-page spread.

    Follows ``plan_ingestion_ir.md`` §2.1:
      - Estimate paper bounds ``[x0, x1] x [y0, y1]`` via ``Y > 0.55 * p90(Y)``.
      - Restrict search to vertical core ``[y0 + 0.15*H_p, y1 - 0.15*H_p]`` and
        horizontal gutter band ``[x0 + 0.38*W_p, x0 + 0.62*W_p]``.
      - Smooth column luminance with a 9-px boxcar minus a mild Gaussian center prior.
    """
    y_lum = _rgb_to_luminance(rgb)
    height, width = y_lum.shape
    x0, y0, x1, y1, _ = _estimate_paper_bounds(y_lum)

    paper_w = max(1, x1 - x0 + 1)
    paper_h = max(1, y1 - y0 + 1)

    y_top = max(0, min(height - 2, round(y0 + 0.15 * paper_h)))
    y_bot = max(y_top + 1, min(height, round(y1 - 0.15 * paper_h)))
    gx0 = max(1, min(width - 3, round(x0 + 0.38 * paper_w)))
    gx1 = max(gx0 + 2, min(width - 1, round(x0 + 0.62 * paper_w)))

    col_means = y_lum[y_top:y_bot, gx0:gx1].mean(axis=0)
    if col_means.size == 0:
        return width // 2

    # 9-px boxcar smoothing with edge padding so array length is preserved exactly
    kernel_size = min(9, col_means.size)
    if kernel_size % 2 == 0:
        kernel_size = max(1, kernel_size - 1)
    pad = kernel_size // 2
    if pad > 0:
        padded = np.pad(col_means, (pad, pad), mode="edge")
        kernel = np.full(kernel_size, 1.0 / kernel_size, dtype=np.float32)
        smoothed = np.convolve(padded, kernel, mode="valid")
    else:
        smoothed = col_means

    xs = np.arange(gx0, gx1, dtype=np.float32)
    mid = x0 + 0.5 * paper_w
    sigma = max(1.0, 0.12 * paper_w)
    center_prior = 12.0 * np.exp(-(((xs - mid) / sigma) ** 2))
    score = smoothed - center_prior

    return int(gx0 + int(np.argmin(score)))


def analyze_page_quality(
    rgb: np.ndarray,
    *,
    page_rel_path: str,
    spread_side: Literal["single", "left", "right"],
) -> tuple[float, float, list[QualityWarning]]:
    """Run pure-NumPy 4-neighbor Laplacian text-region blur, glare, resolution & margin checks."""
    height, width = rgb.shape[:2]
    y_lum = _rgb_to_luminance(rgb)
    x0, y0, x1, y1, p90 = _estimate_paper_bounds(y_lum)

    # 3x3 4-neighbor discrete Laplacian (zero OpenCV)
    if height < 3 or width < 3:
        return (
            0.0,
            0.0,
            [
                QualityWarning(
                    page_file=page_rel_path,
                    severity="critical",
                    code="blur_critical",
                    metric_value=0.0,
                    message="Image dimensions too small for Laplacian focus analysis.",
                    retake_recommended=True,
                )
            ],
        )

    laplacian = (
        -4.0 * y_lum[1:-1, 1:-1]
        + y_lum[:-2, 1:-1]
        + y_lum[2:, 1:-1]
        + y_lum[1:-1, :-2]
        + y_lum[1:-1, 2:]
    )

    # Clip paper bounds into Laplacian coordinate frame [0 .. H-3] x [0 .. W-3]
    lx0 = max(0, min(width - 3, x0 - 1))
    ly0 = max(0, min(height - 3, y0 - 1))
    lx1 = max(lx0 + 1, min(width - 2, x1))
    ly1 = max(ly0 + 1, min(height - 2, y1))

    y_edges = np.linspace(ly0, ly1, num=9, dtype=int)
    x_edges = np.linspace(lx0, lx1, num=9, dtype=int)

    active_variances: list[float] = []
    glare_pixels = 0
    active_pixels = 0

    for row_i in range(8):
        r0, r1 = int(y_edges[row_i]), int(y_edges[row_i + 1])
        if r1 <= r0:
            continue
        for col_i in range(8):
            c0, c1 = int(x_edges[col_i]), int(x_edges[col_i + 1])
            if c1 <= c0:
                continue
            y_patch = y_lum[r0 + 1 : r1 + 1, c0 + 1 : c1 + 1]
            if y_patch.size == 0:
                continue
            p95_val, p5_val = np.percentile(y_patch, [95, 5])
            if float(p95_val - p5_val) >= 30.0:
                l_patch = laplacian[r0:r1, c0:c1]
                active_variances.append(float(np.var(l_patch)))
                glare_pixels += int(np.count_nonzero(y_patch >= 250.0))
                active_pixels += int(y_patch.size)

    if active_variances:
        blur_score = float(np.median(active_variances))
        glare_fraction = float(glare_pixels / max(1, active_pixels))
    else:
        paper_lap = laplacian[ly0:ly1, lx0:lx1]
        paper_y = y_lum[ly0 + 1 : ly1 + 1, lx0 + 1 : lx1 + 1]
        blur_score = float(np.var(paper_lap)) if paper_lap.size else 0.0
        glare_fraction = float(np.mean(paper_y >= 250.0)) if paper_y.size else 0.0

    warnings: list[QualityWarning] = []

    if blur_score < 25.0:
        warnings.append(
            QualityWarning(
                page_file=page_rel_path,
                severity="critical",
                code="blur_critical",
                metric_value=round(blur_score, 2),
                message=(
                    f"Severe blur detected (Laplacian median variance={blur_score:.1f} < 25.0); "
                    "retake recommended."
                ),
                retake_recommended=True,
            )
        )
    elif blur_score < 60.0:
        warnings.append(
            QualityWarning(
                page_file=page_rel_path,
                severity="warning",
                code="blur_soft",
                metric_value=round(blur_score, 2),
                message=(
                    f"Soft focus detected (Laplacian median variance={blur_score:.1f} < 60.0); "
                    "verify small subscripts during CP-0."
                ),
                retake_recommended=False,
            )
        )

    if glare_fraction > 0.025:
        warnings.append(
            QualityWarning(
                page_file=page_rel_path,
                severity="warning",
                code="specular_glare",
                metric_value=round(glare_fraction, 4),
                message=(
                    f"Specular glare covers {glare_fraction * 100:.1f}% of text patches "
                    "(> 2.5% threshold)."
                ),
                retake_recommended=False,
            )
        )

    if width < 450 or height < 600:
        warnings.append(
            QualityWarning(
                page_file=page_rel_path,
                severity="warning",
                code="low_resolution",
                metric_value=float(min(width, height)),
                message=(
                    f"Page resolution {width}x{height}px is below recommended floor (450x600px)."
                ),
                retake_recommended=False,
            )
        )

    # Outer-margin obstruction check (e.g., thumb holding page edge)
    if p90 > 40.0 and width >= 32:
        band_w = max(1, round(width * 0.08))
        dark_thresh = 0.40 * p90
        bands: list[np.ndarray] = []
        if spread_side in ("single", "left"):
            bands.append(y_lum[:, :band_w])
        if spread_side in ("single", "right"):
            bands.append(y_lum[:, width - band_w :])
        dark_frac = max(float(np.mean(band < dark_thresh)) for band in bands)
        if dark_frac > 0.05:
            warnings.append(
                QualityWarning(
                    page_file=page_rel_path,
                    severity="info",
                    code="margin_obstruction",
                    metric_value=round(dark_frac, 4),
                    message=(
                        f"Non-paper dark margin region ({dark_frac * 100:.1f}% of outer 8% edge); "
                        "confirm no body text is occluded."
                    ),
                    retake_recommended=False,
                )
            )

    return round(blur_score, 3), round(glare_fraction, 5), warnings


def _render_pdf_pages(pdf_path: Path, pdf_dpi: int) -> Iterator[Image.Image]:
    """Stream-rasterize every page of a PDF to RGB PIL images via ``pypdfium2`` (<= 2400 px)."""
    import pypdfium2 as pdfium

    try:
        doc = pdfium.PdfDocument(str(pdf_path))
    except Exception as exc:
        raise PrepInputError(f"Failed to open PDF {pdf_path.name}: {exc}") from exc

    try:
        for idx in range(len(doc)):
            try:
                page = doc[idx]
                try:
                    page_w_pt, page_h_pt = page.get_size()
                    scale = pdf_dpi / 72.0
                    max_dim_pt = max(float(page_w_pt), float(page_h_pt), 1.0)
                    if max_dim_pt * scale > 2400.0:
                        scale = 2400.0 / max_dim_pt
                    bitmap = page.render(scale=scale)
                    try:
                        img = bitmap.to_pil().convert("RGB")
                    finally:
                        bitmap.close()
                finally:
                    page.close()
            except PrepInputError:
                raise
            except Exception as exc:
                raise PrepInputError(
                    f"Failed to render page {idx + 1} of PDF {pdf_path.name}: {exc}"
                ) from exc
            yield img
    finally:
        doc.close()


def _save_png_atomic(img: Image.Image, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f"{target.name}.tmp.{os.getpid()}")
    try:
        img.save(tmp_path, format="PNG", compress_level=6)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _load_or_init_manifest(
    workspace: Path,
    *,
    book_id: str | None,
    chapter_id: str | None,
    chapter_title: str | None,
) -> ProjectManifest:
    workspace = workspace.resolve()
    project_path = workspace / "project.json"
    if project_path.is_file():
        return load_project_manifest(project_path)

    resolved_chapter_id = _slugify(chapter_id or workspace.name, "ch01_chapter")
    resolved_book_id = _slugify(book_id or workspace.parent.name, "textbook")
    resolved_title = chapter_title or resolved_chapter_id.replace("_", " ").title()
    now = datetime.now(UTC)
    return ProjectManifest(
        book_id=resolved_book_id,
        chapter_id=resolved_chapter_id,
        chapter_title=resolved_title,
        created_at=now,
        updated_at=now,
    )


def prep_photos(
    *,
    workspace: Path,
    inputs: list[str | Path],
    book_id: str | None = None,
    chapter_id: str | None = None,
    chapter_title: str | None = None,
    spread_aspect: float = 1.20,
    overlap_pct: float = 0.04,
    pdf_dpi: int = 200,
    no_split: bool = False,
    force_split: bool = False,
    force: bool = False,
) -> tuple[PrepReport, bool]:
    """Run deterministic Stage 0 normalization and update ``project.json`` atomically.

    Returns:
        ``(prep_report, was_cached)``.
    """
    if no_split and force_split:
        raise PrepInputError("Cannot specify both --no-split and --force-split.")

    workspace = workspace.resolve()
    source_files = discover_input_files(inputs)
    _ensure_heif_support(source_files)

    workspace.mkdir(parents=True, exist_ok=True)
    raw_dir = workspace / "inputs" / "raw"
    norm_dir = workspace / "inputs" / "normalized"
    norm_dir.mkdir(parents=True, exist_ok=True)

    staged_files = stage_raw_files(source_files, raw_dir)

    split_mode: Literal["auto", "no_split", "force_split"] = (
        "no_split" if no_split else ("force_split" if force_split else "auto")
    )
    raw_hashes = [(f"inputs/raw/{p.name}", file_sha256(p)) for p in staged_files]
    prep_input_hash = compute_prep_input_hash(
        raw_hashes,
        spread_ar=spread_aspect,
        overlap_pct=overlap_pct,
        pdf_dpi=pdf_dpi,
        split_mode=split_mode,
    )

    prep_report_path = norm_dir / "prep_report.json"
    project_path = workspace / "project.json"

    # Cache hit check
    if not force and project_path.is_file() and prep_report_path.is_file():
        try:
            existing_manifest = load_project_manifest(project_path)
            if (
                existing_manifest.stages.prep.status == "done"
                and existing_manifest.stages.prep.input_hash == prep_input_hash
            ):
                existing_report = PrepReport.model_validate_json(
                    prep_report_path.read_text(encoding="utf-8")
                )
                if existing_report.input_hash == prep_input_hash and all(
                    (workspace / page.normalized_path).is_file() for page in existing_report.pages
                ):
                    return existing_report, True
        except (OSError, ValueError):
            pass

    page_entries: list[PrepPageEntry] = []
    all_warnings: list[QualityWarning] = []
    spreads_split = 0
    src_seq = 0
    norm_page_index = 0

    # Non-destructive staging: decode & write all pages to a same-filesystem temp dir first;
    # commit replacements and prune stale leftover p*.png ONLY after every input decodes cleanly.
    with tempfile.TemporaryDirectory(prefix=".prep_stage_", dir=norm_dir) as stage_dir_str:
        stage_dir = Path(stage_dir_str)
        staged_outputs: list[tuple[Path, Path]] = []

        for raw_file in staged_files:
            raw_rel = f"inputs/raw/{raw_file.name}"
            is_pdf = raw_file.suffix.lower() in PDF_EXTENSIONS

            images: Iterator[Image.Image]
            if is_pdf:
                images = _render_pdf_pages(raw_file, pdf_dpi=pdf_dpi)
            else:
                try:
                    with Image.open(raw_file) as opened:
                        raster_img = ImageOps.exif_transpose(opened).convert("RGB")
                except (
                    UnidentifiedImageError,
                    Image.DecompressionBombError,
                    OSError,
                    ValueError,
                ) as exc:
                    raise PrepInputError(f"Failed to decode image {raw_file.name}: {exc}") from exc
                images = iter((raster_img,))

            for img in images:
                try:
                    src_seq += 1
                    width, height = img.size
                    orig_ar = round(width / max(1, height), 4)
                    should_split = (
                        orig_ar >= spread_aspect and not is_pdf and not no_split
                    ) or force_split

                    crops: list[tuple[Literal["single", "left", "right"], Image.Image]]
                    if should_split and width >= 64:
                        rgb_full = np.asarray(img)
                        x_split = find_spine_gutter_x(rgb_full)
                        overlap_px = max(16, round(width * overlap_pct))
                        left_end = min(width, x_split + overlap_px)
                        right_start = max(0, x_split - overlap_px)
                        left_img = img.crop((0, 0, left_end, height))
                        right_img = img.crop((right_start, 0, width, height))
                        crops = [("left", left_img), ("right", right_img)]
                        spreads_split += 1
                    else:
                        crops = [("single", img)]

                    for side, crop_img in crops:
                        try:
                            norm_page_index += 1
                            filename = f"p{src_seq:03d}_{side}.png"
                            rel_path = f"inputs/normalized/{filename}"
                            staged_path = stage_dir / filename
                            out_path = norm_dir / filename
                            crop_img.save(staged_path, format="PNG", compress_level=6)
                            staged_outputs.append((staged_path, out_path))

                            rgb_crop = np.asarray(crop_img)
                            blur_score, glare_fraction, page_warnings = analyze_page_quality(
                                rgb_crop,
                                page_rel_path=rel_path,
                                spread_side=side,
                            )
                            all_warnings.extend(page_warnings)

                            crop_w, crop_h = crop_img.size
                            page_entries.append(
                                PrepPageEntry(
                                    page_index=norm_page_index,
                                    normalized_path=rel_path,
                                    source_raw_file=raw_rel,
                                    spread_side=side,
                                    width_px=crop_w,
                                    height_px=crop_h,
                                    original_aspect_ratio=orig_ar,
                                    blur_score=blur_score,
                                    glare_fraction=glare_fraction,
                                    warnings=page_warnings,
                                )
                            )
                        finally:
                            if crop_img is not img:
                                crop_img.close()
                finally:
                    img.close()

        if not page_entries:
            raise PrepInputError("No pages could be decoded from --inputs.")

        written_names: set[str] = set()
        for staged_path, out_path in staged_outputs:
            os.replace(staged_path, out_path)
            written_names.add(out_path.name)

        for stale_png in norm_dir.glob("p*.png"):
            if stale_png.name not in written_names:
                stale_png.unlink(missing_ok=True)

    has_critical = any(w.severity == "critical" for w in all_warnings)
    report = PrepReport(
        input_hash=prep_input_hash,
        raw_file_count=len(staged_files),
        normalized_page_count=len(page_entries),
        spreads_split_count=spreads_split,
        has_critical_warnings=has_critical,
        pages=page_entries,
        warnings=all_warnings,
    )
    save_json_atomic(prep_report_path, report)

    manifest = _load_or_init_manifest(
        workspace,
        book_id=book_id,
        chapter_id=chapter_id,
        chapter_title=chapter_title,
    )
    now = datetime.now(UTC)
    manifest.stages.prep.status = "done"
    manifest.stages.prep.input_hash = prep_input_hash
    manifest.stages.prep.output_hash = file_sha256(prep_report_path)
    manifest.stages.prep.artifact_path = "inputs/normalized/prep_report.json"
    manifest.stages.prep.updated_at = now
    manifest.stages.prep.error_message = None
    manifest.updated_at = now
    save_project_manifest(manifest, project_path)

    return report, False


def _build_summary(report: PrepReport, *, cached: bool) -> dict[str, Any]:
    critical_warnings = [
        w.model_dump(mode="json") for w in report.warnings if w.severity == "critical"
    ]
    non_critical_warnings = [
        w.model_dump(mode="json") for w in report.warnings if w.severity != "critical"
    ]
    return {
        "status": "ok",
        "cached": cached,
        "input_hash": report.input_hash,
        "raw_count": report.raw_file_count,
        "normalized_page_count": report.normalized_page_count,
        "spreads_split": report.spreads_split_count,
        "has_critical_warnings": report.has_critical_warnings,
        "critical_warnings": critical_warnings,
        "warnings": non_critical_warnings,
        "pages": [
            {
                "page_index": p.page_index,
                "normalized_path": p.normalized_path,
                "source_raw_file": p.source_raw_file,
                "spread_side": p.spread_side,
                "width_px": p.width_px,
                "height_px": p.height_px,
                "blur_score": p.blur_score,
                "glare_fraction": p.glare_fraction,
                "warning_codes": [w.code for w in p.warnings],
            }
            for p in report.pages
        ],
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="prep_photos.py",
        description="Stage 0 deterministic textbook photo & PDF normalization.",
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        required=True,
        help="Path to the chapter workspace directory (e.g., ./lectures/<book>/<chapter>).",
    )
    parser.add_argument(
        "--inputs",
        nargs="+",
        required=True,
        help="Input directory and/or explicit image/PDF file paths.",
    )
    parser.add_argument("--book-id", type=str, default=None, help="Book slug for project.json.")
    parser.add_argument(
        "--chapter-id", type=str, default=None, help="Chapter slug for project.json."
    )
    parser.add_argument(
        "--chapter-title", type=str, default=None, help="Chapter title for project.json."
    )
    parser.add_argument(
        "--spread-aspect",
        type=float,
        default=1.20,
        help="Width/height aspect ratio threshold for 2-page spread splitting (default: 1.20).",
    )
    parser.add_argument(
        "--overlap-pct",
        type=float,
        default=0.04,
        help="Gutter overlap fraction added to each split half (default: 0.04).",
    )
    parser.add_argument(
        "--pdf-dpi",
        type=int,
        default=200,
        help="PDF rasterization DPI clamped to max 2400px (default: 200).",
    )
    split_group = parser.add_mutually_exclusive_group()
    split_group.add_argument(
        "--no-split",
        action="store_true",
        help="Disable automatic 2-page spread splitting.",
    )
    split_group.add_argument(
        "--force-split",
        action="store_true",
        help="Force 2-page spread splitting on every input page.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Bypass Stage 0 SHA-256 cache and re-normalize all pages.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit concise JSON summary on stdout.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    try:
        report, cached = prep_photos(
            workspace=args.workspace,
            inputs=args.inputs,
            book_id=args.book_id,
            chapter_id=args.chapter_id,
            chapter_title=args.chapter_title,
            spread_aspect=args.spread_aspect,
            overlap_pct=args.overlap_pct,
            pdf_dpi=args.pdf_dpi,
            no_split=args.no_split,
            force_split=args.force_split,
            force=args.force,
        )
    except PrepInputError as exc:
        if args.as_json:
            print(json.dumps({"status": "error", "message": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    summary = _build_summary(report, cached=cached)
    if args.as_json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        cache_tag = " [cached]" if cached else ""
        print(
            f"Stage 0 prep complete{cache_tag}: {report.raw_file_count} raw input(s) -> "
            f"{report.normalized_page_count} normalized page(s) "
            f"({report.spreads_split_count} spread(s) split, "
            f"{len(summary['critical_warnings'])} critical warning(s), "
            f"{len(summary['warnings'])} warning/info item(s))."
        )
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
