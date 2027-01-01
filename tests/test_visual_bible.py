"""Comprehensive offline unit & CLI tests for skills/chapter-to-lecture/scripts/visual_bible.py."""

from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
VISUAL_BIBLE_PY = SCRIPTS_DIR / "visual_bible.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import schemas
import visual_bible


def _make_png_bytes(
    width: int,
    height: int,
    color: tuple[int, ...],
    *,
    mode: str = "RGBA",
) -> bytes:
    img = Image.new(mode, (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class FakeInteractionsAPI:
    """Mock ``client.interactions`` recording every request & returning deterministic PNGs."""

    def __init__(self, *, seed_offset: int = 0) -> None:
        self.calls: list[dict[str, Any]] = []
        self.seed_offset = seed_offset

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        resp_fmt = kwargs["response_format"]
        ar = resp_fmt["aspect_ratio"]
        bg = resp_fmt["background"]
        idx = len(self.calls) + self.seed_offset

        if ar == "16:9":
            w, h = 320, 180
        elif ar == "1:1":
            w, h = 256, 256
        else:
            w, h = 280, 210

        if bg == "transparent":
            raw = _make_png_bytes(w, h, (243, 239, 230, 0), mode="RGBA")
            img = Image.open(io.BytesIO(raw))
            fg_col = (26 + (idx * 9) % 80, 77, 135, 255)
            for y in range(h // 4, 3 * h // 4):
                for x in range(w // 4, 3 * w // 4):
                    img.putpixel((x, y), fg_col)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            png_bytes = buf.getvalue()
        else:
            # Matte heritage green-slate (#19231F) with a distinct pastel chalk subject per call
            raw = _make_png_bytes(w, h, (25, 35, 31), mode="RGB")
            img = Image.open(io.BytesIO(raw))
            chalk_col = (140 + (idx * 17) % 105, 210, 220)
            for y in range(h // 4, 3 * h // 4):
                for x in range(w // 4, 3 * w // 4):
                    img.putpixel((x, y), chalk_col)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            png_bytes = buf.getvalue()

        b64 = base64.b64encode(png_bytes).decode("ascii")
        return SimpleNamespace(
            steps=[
                SimpleNamespace(
                    content=[SimpleNamespace(type="image", mime_type="image/png", data=b64)]
                )
            ]
        )


class FakeGenMediaClient:
    def __init__(self, *, seed_offset: int = 0) -> None:
        self.interactions = FakeInteractionsAPI(seed_offset=seed_offset)


# ---------------------------------------------------------------------------
# 1. Deterministic Backdrop & Style Contact Sheet Builders ($0 Pure Offline)
# ---------------------------------------------------------------------------


def test_build_deterministic_backdrop_plate_reproducible_all_3_themes(tmp_path: Path) -> None:
    # Default warm_chalkboard: bit-for-bit reproducible matte green-slate (#19231F..#202D28)
    p1 = tmp_path / "chalk_1.png"
    p2 = tmp_path / "chalk_2.png"

    visual_bible.build_deterministic_backdrop_plate(p1)
    visual_bible.build_deterministic_backdrop_plate(p2)

    assert p1.is_file()
    assert p1.read_bytes() == p2.read_bytes()  # Bit-for-bit deterministic

    with Image.open(p1) as im:
        assert im.size == (1920, 1080)
        assert im.mode == "RGB"
        arr = np.asarray(im, dtype=np.float32)

    # Center should be softly lifted slate (#202D28) over outer corners (#121A17)
    center_mean = float(arr[460:520, 920:1000].mean())
    corner_mean = float(arr[0:40, 0:40].mean())
    caption_mean = float(arr[950:1070, 200:1720].mean())
    assert center_mean > corner_mean
    assert center_mean < 45.0
    assert caption_mean < center_mean
    assert caption_mean < 36.0

    # Light-paper themes: engineering_vellum (#F3EFE6) & editorial_broadsheet (#F6F3EC)
    for light_theme, min_mean in (("engineering_vellum", 220.0), ("editorial_broadsheet", 225.0)):
        lp1 = tmp_path / f"{light_theme}_1.png"
        lp2 = tmp_path / f"{light_theme}_2.png"
        visual_bible.build_deterministic_backdrop_plate(lp1, theme=light_theme)
        visual_bible.build_deterministic_backdrop_plate(lp2, theme=light_theme)
        assert lp1.read_bytes() == lp2.read_bytes()
        with Image.open(lp1) as lim:
            assert lim.size == (1920, 1080)
            assert lim.mode == "RGB"
            larr = np.asarray(lim, dtype=np.float32)
        assert float(larr[460:520, 920:1000].mean()) >= min_mean


def test_build_style_contact_sheet_dimensions_and_rgba_handling(tmp_path: Path) -> None:
    plates: dict[str, Path] = {}
    for pid, (w, h, mode, col) in [
        ("ref_world_campus", (320, 180, "RGB", (25, 35, 31))),
        ("ref_metaphor_object", (256, 256, "RGBA", (147, 210, 236, 180))),
        ("ref_human_cast", (280, 210, "RGBA", (141, 212, 160, 180))),
        ("ref_backdrop_texture", (320, 180, "RGB", (25, 35, 31))),
    ]:
        p = tmp_path / f"{pid}.png"
        p.write_bytes(_make_png_bytes(w, h, col, mode=mode))
        plates[pid] = p

    out = tmp_path / "style_contact_sheet.png"
    res = visual_bible.build_style_contact_sheet(
        plates,
        schemas.default_visual_bible_palette("warm_chalkboard"),
        out,
        book_id="evals_for_ai_engineers",
    )
    assert res == out
    with Image.open(out) as im:
        assert im.size == (1920, 1080)
        assert im.mode == "RGB"
        # Top header bar has warm_chalkboard surface fill (#202D28 -> RGB 32, 45, 40)
        assert im.getpixel((10, 10)) == (32, 45, 40)


# ---------------------------------------------------------------------------
# 2. Request Builder & Progressive Reference Chaining Contracts
# ---------------------------------------------------------------------------


def test_build_plate_interaction_kwargs_progressive_chaining_and_banned_params() -> None:
    banned_keys = {"seed", "temperature", "top_p", "top_k"}

    kw1 = visual_bible.build_plate_interaction_kwargs("ref_world_campus")
    assert kw1["model"] == "gemini-nano-banana-3"
    assert isinstance(kw1["input"], str)
    assert kw1["response_format"] == {
        "type": "image",
        "mime_type": "image/png",
        "aspect_ratio": "16:9",
        "image_size": "2K",
        "background": "opaque",
    }
    assert kw1["generation_config"] == {"thinking_level": "medium"}
    assert not (banned_keys & set(kw1))
    assert not (banned_keys & set(kw1["generation_config"]))

    ref1 = _make_png_bytes(16, 16, (25, 35, 31), mode="RGB")
    ref2 = _make_png_bytes(16, 16, (147, 210, 236, 255), mode="RGBA")

    # On warm_chalkboard (chalk_key), NB3 generates opaque matte slate for dry-chalk post-extraction
    kw2 = visual_bible.build_plate_interaction_kwargs(
        "ref_metaphor_object", ref_images_bytes=[ref1]
    )
    assert isinstance(kw2["input"], list)
    assert len(kw2["input"]) == 2
    assert kw2["input"][0]["type"] == "text"
    assert kw2["input"][1]["type"] == "image"
    assert kw2["response_format"]["aspect_ratio"] == "1:1"
    assert kw2["response_format"]["background"] == "opaque"

    kw3 = visual_bible.build_plate_interaction_kwargs(
        "ref_human_cast", ref_images_bytes=[ref1, ref2]
    )
    assert len(kw3["input"]) == 3
    assert kw3["response_format"]["aspect_ratio"] == "4:3"
    assert kw3["response_format"]["background"] == "opaque"

    # On light_paper themes (multiply), isolated metaphor & cast plates request transparent RGBA
    kw2_light = visual_bible.build_plate_interaction_kwargs(
        "ref_metaphor_object", ref_images_bytes=[ref1], theme="engineering_vellum"
    )
    kw3_light = visual_bible.build_plate_interaction_kwargs(
        "ref_human_cast", ref_images_bytes=[ref1, ref2], theme="editorial_broadsheet"
    )
    assert kw2_light["response_format"]["background"] == "transparent"
    assert kw3_light["response_format"]["background"] == "transparent"

    # Deterministic backdrop plate rejects NB3 kwargs builder
    with pytest.raises(ValueError, match="deterministic"):
        visual_bible.build_plate_interaction_kwargs("ref_backdrop_texture")


# ---------------------------------------------------------------------------
# 3. Full Mocked Init -> Cache Hit -> Approve -> Regenerate Lifecycle
# ---------------------------------------------------------------------------


def test_init_approve_regenerate_and_book_memory_linkage(tmp_path: Path) -> None:
    book_dir = tmp_path / "lectures" / "evals_for_ai_engineers"
    chapter_ws = book_dir / "ch04_collaborative_eval"
    chapter_ws.mkdir(parents=True)

    # Seed book_memory.json to verify automatic visual_bible_ref linkage
    bm = schemas.BookMemory(
        book_id="evals_for_ai_engineers",
        book_title="Evals for AI Engineers",
    )
    schemas.save_book_memory(bm, book_dir / "book_memory.json")

    client = FakeGenMediaClient()
    init_res = visual_bible.init_book_visual_bible(book_dir, client=client)

    assert init_res["ok"] is True
    assert init_res["dry_run"] is False
    assert init_res["approved"] is False
    assert init_res["book_memory_linked"] is True
    assert len(client.interactions.calls) == 3  # 3 NB3 calls + 1 deterministic $0 backdrop
    assert set(init_res["generated_plates"]) == set(visual_bible.PLATE_ORDER)

    # Verify progressive conditioning: call 0 has str input, call 1 has 1 ref img, call 2 has 2 ref imgs
    assert isinstance(client.interactions.calls[0]["input"], str)
    assert len(client.interactions.calls[1]["input"]) == 2
    assert len(client.interactions.calls[2]["input"]) == 3

    # Verify visual_bible.json passes strict schema validation & book_memory was linked
    rc, val_report = schemas.validate_artifact("visual_bible", book_dir / "visual_bible.json")
    assert rc == 0, val_report
    assert (book_dir / "visual_bible" / "style_contact_sheet.png").is_file()
    reloaded_bm = schemas.load_book_memory(book_dir / "book_memory.json")
    assert reloaded_bm.visual_bible_ref == "visual_bible.json"

    # Second init without --force must hit 100% cache (0 API calls, $0.00)
    client_cached = FakeGenMediaClient()
    cached_res = visual_bible.init_book_visual_bible(book_dir, client=client_cached)
    assert len(client_cached.interactions.calls) == 0
    assert cached_res["generated_plates"] == []
    assert cached_res["estimated_cost_usd"] == 0.0
    assert cached_res["visual_bible_sha256"] == init_res["visual_bible_sha256"]

    # Workspace discovery resolves cleanly from sibling chapter workspace & direct book_dir
    resolved_bible, resolved_book_dir = visual_bible.resolve_book_visual_bible(chapter_ws)
    assert resolved_bible is not None
    assert resolved_book_dir == book_dir.resolve()
    assert resolved_bible.visual_bible_sha256 == init_res["visual_bible_sha256"]

    # --approve flips approved=True WITHOUT changing visual_bible_sha256!
    approve_res = visual_bible.approve_visual_bible(book_dir)
    assert approve_res["ok"] is True
    assert approve_res["approved"] is True
    assert approve_res["visual_bible_sha256"] == init_res["visual_bible_sha256"]
    approved_bible = schemas.load_visual_bible(book_dir / "visual_bible.json")
    assert approved_bible.approved is True
    assert approved_bible.updated_at is not None

    # --regenerate ONE plate updates only that plate, changes sha256, and resets approved=False
    client_regen = FakeGenMediaClient(seed_offset=10)
    regen_res = visual_bible.regenerate_plate(book_dir, "ref_metaphor_object", client=client_regen)
    assert regen_res["ok"] is True
    assert regen_res["plate_id"] == "ref_metaphor_object"
    assert len(client_regen.interactions.calls) == 1
    assert regen_res["approved"] is False
    assert regen_res["visual_bible_sha256"] != init_res["visual_bible_sha256"]

    # Missing plate on disk causes resolve_book_visual_bible to return (None, None)
    (book_dir / "visual_bible" / "ref_human_cast.png").unlink()
    assert visual_bible.resolve_book_visual_bible(chapter_ws) == (None, None)


# ---------------------------------------------------------------------------
# 4. Transport Retry Logic
# ---------------------------------------------------------------------------


def test_transport_retry_retries_transient_and_fast_fails_400() -> None:
    sleeps: list[float] = []
    attempts = {"n": 0}

    class FakeHttpError(RuntimeError):
        def __init__(self, status_code: int) -> None:
            super().__init__(f"HTTP {status_code}")
            self.status_code = status_code

    def flaky() -> str:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise FakeHttpError(503)
        return "ok"

    assert visual_bible._call_with_transport_retry(flaky, sleep_fn=sleeps.append) == "ok"
    assert attempts["n"] == 3
    assert len(sleeps) == 2

    # HTTP 400 fails immediately without sleeping
    sleeps_400: list[float] = []
    with pytest.raises(FakeHttpError):
        visual_bible._call_with_transport_retry(
            lambda: (_ for _ in ()).throw(FakeHttpError(400)),
            sleep_fn=sleeps_400.append,
        )
    assert sleeps_400 == []


# ---------------------------------------------------------------------------
# 5. Offline `--dry-run` & CLI Subprocess Contracts
# ---------------------------------------------------------------------------


def test_cli_dry_run_offline_zero_api_key_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book_dir = tmp_path / "lectures" / "my_book"
    env = dict(os.environ)
    env.pop("GEMINI_API_KEY", None)

    proc = subprocess.run(
        [
            sys.executable,
            str(VISUAL_BIBLE_PY),
            "--book-dir",
            str(book_dir),
            "--init-book",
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
    assert report["dry_run"] is True
    assert report["book_id"] == "my_book"
    assert report["api_calls_planned"] == 3
    assert 0.15 <= report["estimated_cost_usd"] <= 0.25
    assert len(report["plates"]) == 4
    # Dry-run must NOT create files on disk
    assert not (book_dir / "visual_bible.json").exists()

    # Without --dry-run and without GEMINI_API_KEY -> clean exit 2, never leaks env
    proc_no_key = subprocess.run(
        [
            sys.executable,
            str(VISUAL_BIBLE_PY),
            "--book-dir",
            str(book_dir),
            "--init-book",
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc_no_key.returncode == 2
    err_report = json.loads(proc_no_key.stdout)
    assert err_report["ok"] is False
    assert "GEMINI_API_KEY" in err_report["error"]

    # Mutually exclusive flags -> exit 2
    proc_conflict = subprocess.run(
        [
            sys.executable,
            str(VISUAL_BIBLE_PY),
            "--book-dir",
            str(book_dir),
            "--init-book",
            "--approve",
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc_conflict.returncode == 2
