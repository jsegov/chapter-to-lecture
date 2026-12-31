"""Stage 3b: Persistent cached Gemini ``lyria-4`` music stems & act-aligned crossfade bed.

Implements the locked v1 music pipeline for ``chapter-to-lecture``:
  - Strictly ``lyria-4`` only (zero external libraries, zero CC0 sourcing, zero
    third-party copyrighted tracks).
  - Resolves persistent local app-data cache inside Python:
      1. ``$PLUGIN_DATA/music`` (when non-empty)
      2. ``%LOCALAPPDATA%\\chapter-to-lecture\\music`` on Windows
      3. ``${XDG_DATA_HOME:-$HOME/.local/share}/chapter-to-lecture/music`` on Unix
  - Generates any missing stems among the 4 harmonic-world mood stems
    (``curiosity``, ``build``, ``derivation``, ``resolution``) once via
    ``lyria-4`` (``v1beta``, ``timeout=300_000``, ``response_format=audio/wav``,
    zero ``system_instruction``, stems 2-4 style-conditioned on ``curiosity.wav``),
    caches permanently, and reuses at $0.00 across every subsequent lecture.
  - Stitches act-aligned spans via equal-power quarter-sine ``acrossfade``
    (``d=5.0:c1=qsin:c2=qsin``) to exact sample count ``total_frames * 1600``
    (48 kHz stereo ``pcm_s24le``) into ``03_audio/music_bed_48k.wav``.
  - ``--no-music`` cleanly skips generation & removes any existing chapter music bed.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import logging
import math
import os
import subprocess
import sys
import tempfile
import time
import wave
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import schemas

logger = logging.getLogger("chapter_to_lecture.music_bed")

EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
EXIT_VALIDATION_ERROR = 2

FPS = 30
MUSIC_SAMPLE_RATE = 48_000
MUSIC_CHANNELS = 2
SAMPLES_PER_FRAME = MUSIC_SAMPLE_RATE // FPS  # 1600 exact
MAX_CROSSFADE_LOOP_COPIES = 16
LYRIA_MODEL = "lyria-4"
LYRIA_TIMEOUT_MS = 300_000
LYRIA_COST_PER_TRACK_USD = 0.10

MOOD_STEMS: tuple[str, ...] = ("curiosity", "build", "derivation", "resolution")

ACT_TO_DEFAULT_MOOD: dict[str, str] = {
    "act0_stage_setting": "curiosity",
    "act1_hook": "curiosity",
    "act2_toy_sandbox": "curiosity",
    "act3_visual_discovery": "build",
    "act4_formalism_reveal": "derivation",
    "act5_scale_nuance": "derivation",
    "act6_caveats_misconceptions": "resolution",
    "act7_synthesis_callback": "resolution",
}

STEM_PROMPTS: dict[str, str] = {
    "curiosity": (
        "Create a 4-minute minimalist contemplative instrumental piece in D minor at 80 BPM "
        "with warm felt acoustic piano arpeggios and a very soft low ambient synth pad. "
        "Strictly instrumental, no vocals, no drums, no percussion, spacious midrange with "
        "gentle dynamics suitable as background underscoring under spoken narration."
    ),
    "build": (
        "Using the tempo, D minor harmonic palette, and felt piano timbre of this instrumental "
        "reference, compose a new 4-minute exploratory piece adding subtle pizzicato strings "
        "and very soft warm marimba pulse. Strictly instrumental, no vocals, no drums."
    ),
    "derivation": (
        "Using the harmonic world of this reference, compose a 4-minute ultra-sparse meditative "
        "solo felt piano and distant warm cello drone leaving abundant quiet space for technical "
        "math explanation. Strictly instrumental, no vocals, no percussion."
    ),
    "resolution": (
        "Using the felt piano timbre of this reference, compose a 4-minute warm, expansive "
        "instrumental resolution moving gently from D minor into F major with soft sustained "
        "chamber strings and a clean natural fade-out. Strictly instrumental, no vocals, no drums."
    ),
}


class MusicConfigError(RuntimeError):
    """Raised when GEMINI_API_KEY is missing during uncached stem generation."""


@dataclass(frozen=True)
class MoodSpan:
    mood: str  # "curiosity" | "build" | "derivation" | "resolution" | "none"
    frames: int

    @property
    def duration_s(self) -> float:
        return self.frames / float(FPS)


# ---------------------------------------------------------------------------
# Persistent Local App-Data Cache Resolution
# ---------------------------------------------------------------------------


def resolve_music_cache_dir() -> Path:
    """Resolve persistent local app-data cache strictly inside Python.

    Precedence:
      1. ``$PLUGIN_DATA/music`` (only if ``PLUGIN_DATA`` is set and non-empty)
      2. Windows: ``%LOCALAPPDATA%\\chapter-to-lecture\\music``
      3. Linux/macOS: ``${XDG_DATA_HOME:-$HOME/.local/share}/chapter-to-lecture/music``
    """
    plugin_data = os.environ.get("PLUGIN_DATA", "").strip()
    if plugin_data:
        return Path(plugin_data) / "music"

    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
        return base / "chapter-to-lecture" / "music"

    xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg_data) if xdg_data else (Path.home() / ".local" / "share")
    return base / "chapter-to-lecture" / "music"


# ---------------------------------------------------------------------------
# Helpers & Lyria-4 Client
# ---------------------------------------------------------------------------


def _save_bytes_atomic(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}.{time.time_ns()}")
    try:
        with tmp_path.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return path


def _extract_attr_or_key(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _extract_audio_payload(interaction: Any) -> bytes | str:
    output_audio = _extract_attr_or_key(interaction, "output_audio")
    if output_audio is not None:
        data = _extract_attr_or_key(output_audio, "data")
        if data is not None:
            return data

    for step in _extract_attr_or_key(interaction, "steps") or []:
        for item in _extract_attr_or_key(step, "content") or []:
            if _extract_attr_or_key(item, "type") == "audio":
                data = _extract_attr_or_key(item, "data")
                if data is not None:
                    return data

    for item in _extract_attr_or_key(interaction, "outputs") or []:
        if _extract_attr_or_key(item, "type") == "audio":
            data = _extract_attr_or_key(item, "data")
            if data is not None:
                return data

    raise RuntimeError("lyria-4 response contained no audio payload.")


def make_lyria_client(*, timeout_ms: int = LYRIA_TIMEOUT_MS) -> Any:
    """Create a ``google.genai.Client`` pinned to ``v1beta`` with 300s timeout for ``lyria-4``."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise MusicConfigError(
            "GEMINI_API_KEY is unset. Export a Paid-tier Gemini API key to generate "
            "lyria-4 music stems once (or pass --no-music)."
        )
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(api_version="v1beta", timeout=timeout_ms),
    )


def _probe_wav_info(path: Path) -> tuple[int, int, float]:
    """Return ``(sample_rate, channels, duration_s)`` for a WAV file."""
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        nframes = wf.getnframes()
        return sr, ch, nframes / float(sr) if sr > 0 else 0.0


def _is_valid_cached_stem(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 44:
        return False
    try:
        with path.open("rb") as fh:
            header = fh.read(12)
        if header[:4] != b"RIFF" or header[8:12] != b"WAVE":
            return False
        sr, ch, dur = _probe_wav_info(path)
        return sr == MUSIC_SAMPLE_RATE and ch == MUSIC_CHANNELS and dur > 0.5
    except (OSError, wave.Error, EOFError, ValueError):
        return False


def _normalize_stem_to_48k_stereo_wav(raw_bytes: bytes) -> bytes:
    """Verify 48 kHz stereo RIFF WAV directly, or transcode via FFmpeg if needed."""
    if len(raw_bytes) >= 44 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
                if (
                    wf.getframerate() == MUSIC_SAMPLE_RATE
                    and wf.getnchannels() == MUSIC_CHANNELS
                    and wf.getnframes() > 0
                ):
                    return raw_bytes
        except wave.Error:
            pass

    with tempfile.TemporaryDirectory(prefix="ctl_lyria_norm_") as tmpdir:
        in_path = Path(tmpdir) / "in_audio"
        out_path = Path(tmpdir) / "out_48k.wav"
        in_path.write_bytes(raw_bytes)
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(in_path),
            "-ar",
            str(MUSIC_SAMPLE_RATE),
            "-ac",
            str(MUSIC_CHANNELS),
            "-c:a",
            "pcm_s16le",
            str(out_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        return out_path.read_bytes()


def build_lyria_request_kwargs(
    mood: str,
    *,
    curiosity_ref_wav_bytes: bytes | None = None,
) -> dict[str, Any]:
    """Construct verified ``lyria-4`` ``interactions.create`` kwargs (NO system_instruction)."""
    prompt = STEM_PROMPTS[mood]
    if mood == "curiosity" or curiosity_ref_wav_bytes is None:
        req_input: Any = prompt
    else:
        curiosity_b64 = base64.b64encode(curiosity_ref_wav_bytes).decode("ascii")
        req_input = [
            {"type": "text", "text": prompt},
            {
                "type": "audio",
                "data": curiosity_b64,
                "mime_type": "audio/wav",
            },
        ]

    return {
        "model": LYRIA_MODEL,
        "input": req_input,
        "response_format": {"type": "audio", "mime_type": "audio/wav"},
    }


def ensure_cached_lyria_stems(
    cache_dir: Path,
    *,
    required_moods: set[str] | None = None,
    force_regenerate: bool = False,
    dry_run: bool = False,
    client: Any | None = None,
) -> tuple[dict[str, Path], int]:
    """Ensure all 4 ``lyria-4`` stems exist in persistent local app-data cache.

    Generates only missing stems (or all 4 when ``force_regenerate=True``) so
    subsequent lectures reuse cached stems at $0.00 with zero API calls.

    Returns ``(stem_paths, newly_generated_count)``.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    stem_paths: dict[str, Path] = {mood: cache_dir / f"{mood}.wav" for mood in MOOD_STEMS}

    if force_regenerate:
        missing = list(MOOD_STEMS)
    else:
        missing = [m for m in MOOD_STEMS if not _is_valid_cached_stem(stem_paths[m])]

    # If all required stems are already cached (or all 4 stems cached), 0 API calls!
    if required_moods is not None and not force_regenerate:
        effective_missing = [
            m
            for m in missing
            if m in required_moods
            or (m == "curiosity" and any(x in missing for x in required_moods))
        ]
    else:
        effective_missing = missing

    if not effective_missing:
        logger.info("Music cache hit (%s): 0 lyria-4 API calls ($0.00).", cache_dir)
        _write_music_manifest(cache_dir, stem_paths)
        return stem_paths, 0

    if dry_run:
        logger.info(
            "Dry run: would generate %d lyria-4 stem(s): %s",
            len(effective_missing),
            effective_missing,
        )
        return stem_paths, 0

    api_client = client or make_lyria_client(timeout_ms=LYRIA_TIMEOUT_MS)
    generated_count = 0

    # Always generate curiosity first if missing so stems 2-4 can style-condition on it
    ordered_missing = [m for m in MOOD_STEMS if m in effective_missing]
    curiosity_bytes: bytes | None = None
    if "curiosity" not in ordered_missing and _is_valid_cached_stem(stem_paths["curiosity"]):
        curiosity_bytes = stem_paths["curiosity"].read_bytes()

    for mood in ordered_missing:
        logger.info("Generating lyria-4 stem %r -> %s", mood, stem_paths[mood])
        kwargs = build_lyria_request_kwargs(
            mood,
            curiosity_ref_wav_bytes=None if mood == "curiosity" else curiosity_bytes,
        )
        interaction = api_client.interactions.create(**kwargs)
        payload = _extract_audio_payload(interaction)
        raw = base64.b64decode(payload) if isinstance(payload, str) else bytes(payload)
        wav_bytes = _normalize_stem_to_48k_stereo_wav(raw)
        _save_bytes_atomic(stem_paths[mood], wav_bytes)
        generated_count += 1
        if mood == "curiosity":
            curiosity_bytes = wav_bytes

    _write_music_manifest(cache_dir, stem_paths)
    return stem_paths, generated_count


def _write_music_manifest(cache_dir: Path, stem_paths: dict[str, Path]) -> Path:
    stems_meta: dict[str, Any] = {}
    for mood in MOOD_STEMS:
        p = stem_paths[mood]
        if p.is_file():
            try:
                sr, ch, dur = _probe_wav_info(p)
                stems_meta[mood] = {
                    "file": p.name,
                    "sha256": schemas.file_sha256(p),
                    "duration_s": round(dur, 6),
                    "sample_rate": sr,
                    "channels": ch,
                }
            except (OSError, wave.Error, EOFError, ValueError) as exc:
                logger.warning("Skipping corrupt/unreadable cached stem %s: %s", p, exc)
    manifest = {
        "schema_version": "1.0",
        "model": LYRIA_MODEL,
        "sample_rate": MUSIC_SAMPLE_RATE,
        "channels": MUSIC_CHANNELS,
        "stems": stems_meta,
        "synthid_c2pa": True,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    return schemas.save_json_atomic(cache_dir / "music_manifest.json", manifest)


# ---------------------------------------------------------------------------
# Reconciled Scene Duration & Mood Span Planning
# ---------------------------------------------------------------------------


def resolve_scene_frames_and_moods(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
) -> list[tuple[str, int, str]]:
    """Return ``[(scene_id, frames_at_30fps, mood), ...]`` using reconciled durations."""
    rows: list[tuple[str, int, str]] = []
    for scene in storyboard.scenes:
        sid = scene.scene_id
        frames: int | None = None

        # Priority 1: actual_beat_offsets.json (post-overrun reconciled duration)
        offsets_path = workspace / "04_scenes" / sid / "actual_beat_offsets.json"
        if offsets_path.is_file():
            try:
                offs = schemas.ActualBeatOffsets.model_validate_json(
                    offsets_path.read_text(encoding="utf-8")
                )
                frames = max(1, round(offs.actual_total_s * FPS))
            except (OSError, ValueError, ValidationError) as exc:
                logger.warning("Ignoring unreadable actual_beat_offsets.json for %s: %s", sid, exc)

        # Priority 2: render_meta.json (final 30fps stream_spec.frame_count)
        if frames is None:
            meta_path = workspace / "04_scenes" / sid / "render_meta.json"
            if meta_path.is_file():
                try:
                    meta = schemas.RenderMeta.model_validate_json(
                        meta_path.read_text(encoding="utf-8")
                    )
                    if abs(meta.stream_spec.fps - FPS) < 0.01 and meta.stream_spec.frame_count > 0:
                        frames = meta.stream_spec.frame_count
                except (OSError, ValueError, ValidationError) as exc:
                    logger.debug("Ignoring unreadable render_meta.json for %s: %s", sid, exc)

        # Priority 3: 03_audio/<scene_id>_audio_manifest.json
        if frames is None:
            manifest_path = workspace / "03_audio" / f"{sid}_audio_manifest.json"
            if manifest_path.is_file():
                try:
                    manifest = schemas.SceneAudioManifest.model_validate_json(
                        manifest_path.read_text(encoding="utf-8")
                    )
                    frames = manifest.total_frames
                except (OSError, ValueError, ValidationError) as exc:
                    logger.warning(
                        "Ignoring unreadable %s_audio_manifest.json: %s",
                        sid,
                        exc,
                    )

        # Priority 4: storyboard estimated_duration_sec
        if frames is None:
            frames = max(1, round(scene.estimated_duration_sec * FPS))

        mood = scene.music_mood or ACT_TO_DEFAULT_MOOD.get(scene.act, "curiosity")
        rows.append((sid, frames, mood))
    return rows


def group_mood_spans(scene_rows: list[tuple[str, int, str]]) -> list[MoodSpan]:
    """Merge contiguous scenes sharing the same mood into unified spans."""
    spans: list[MoodSpan] = []
    for _sid, frames, mood in scene_rows:
        if spans and spans[-1].mood == mood:
            spans[-1] = MoodSpan(mood=mood, frames=spans[-1].frames + frames)
        else:
            spans.append(MoodSpan(mood=mood, frames=frames))
    return spans


# ---------------------------------------------------------------------------
# Equal-Power `acrossfade` Stitching (`03_audio/music_bed_48k.wav`)
# ---------------------------------------------------------------------------


def _render_looped_stem_segment(
    stem_path: Path,
    target_duration_s: float,
    out_path: Path,
) -> None:
    """Prepare a single mood span of length ``target_duration_s`` (seamless qsin loop if needed)."""
    _sr, _ch, stem_dur = _probe_wav_info(stem_path)
    target_samples = max(1, round(target_duration_s * MUSIC_SAMPLE_RATE))

    if target_duration_s <= stem_dur:
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(stem_path),
            "-af",
            (
                f"aresample={MUSIC_SAMPLE_RATE},"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"apad,atrim=end_sample={target_samples}"
            ),
            "-c:a",
            "pcm_s24le",
            "-ar",
            str(MUSIC_SAMPLE_RATE),
            "-ac",
            str(MUSIC_CHANNELS),
            str(out_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        return

    if stem_dur <= 0.0:
        raise ValueError(f"Music stem has non-positive duration ({stem_dur}s): {stem_path}")

    # Loop stem onto itself via equal-power qsin acrossfade (4.0s default, clamped for short stems)
    loop_fade = 4.0 if stem_dur >= 8.5 else min(4.0, stem_dur * 0.25)
    effective_step = max(0.05, stem_dur - loop_fade)
    copies = 1
    covered = stem_dur
    while covered < target_duration_s + 0.5:
        copies += 1
        covered += effective_step
        if copies > MAX_CROSSFADE_LOOP_COPIES:
            break

    # Prevent EMFILE (FD exhaustion) when looping a short stem across a long span:
    # use a single FFmpeg input with -stream_loop instead of opening hundreds of -i FDs.
    if copies > MAX_CROSSFADE_LOOP_COPIES or loop_fade < 0.01:
        extra_loops = max(1, math.ceil((target_duration_s + 0.5) / stem_dur))
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-stream_loop",
            str(extra_loops),
            "-i",
            str(stem_path),
            "-af",
            (
                f"aresample={MUSIC_SAMPLE_RATE},"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"apad,atrim=end_sample={target_samples}"
            ),
            "-c:a",
            "pcm_s24le",
            "-ar",
            str(MUSIC_SAMPLE_RATE),
            "-ac",
            str(MUSIC_CHANNELS),
            str(out_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        return

    inputs: list[str] = []
    for _ in range(copies):
        inputs.extend(["-i", str(stem_path)])

    filter_parts: list[str] = []
    for idx in range(copies):
        filter_parts.append(
            f"[{idx}:a]aresample={MUSIC_SAMPLE_RATE},"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo[s{idx}]"
        )

    prev_label = "s0"
    for idx in range(1, copies):
        nxt_label = f"m{idx}"
        filter_parts.append(
            f"[{prev_label}][s{idx}]acrossfade=d={loop_fade:.4f}:c1=qsin:c2=qsin[{nxt_label}]"
        )
        prev_label = nxt_label

    filter_parts.append(f"[{prev_label}]apad,atrim=end_sample={target_samples}[out]")

    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        *inputs,
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        "[out]",
        "-c:a",
        "pcm_s24le",
        "-ar",
        str(MUSIC_SAMPLE_RATE),
        "-ac",
        str(MUSIC_CHANNELS),
        str(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def _render_silence_segment(target_duration_s: float, out_path: Path) -> None:
    target_samples = max(1, round(target_duration_s * MUSIC_SAMPLE_RATE))
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"anullsrc=r={MUSIC_SAMPLE_RATE}:cl=stereo",
        "-af",
        f"atrim=end_sample={target_samples}",
        "-c:a",
        "pcm_s24le",
        "-ar",
        str(MUSIC_SAMPLE_RATE),
        "-ac",
        str(MUSIC_CHANNELS),
        str(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def build_music_bed_filter_and_stitch(
    spans: list[MoodSpan],
    stem_paths: dict[str, Path],
    output_path: Path,
) -> tuple[int, list[float]]:
    """Stitch act-aligned mood spans with equal-power ``acrossfade`` to exact sample length.

    Returns ``(exact_total_samples, crossfade_durations_used)``.
    """
    if not spans:
        raise ValueError("Cannot stitch music bed from zero mood spans.")

    total_frames = sum(s.frames for s in spans)
    total_samples = total_frames * SAMPLES_PER_FRAME
    total_duration_s = total_samples / float(MUSIC_SAMPLE_RATE)

    # Determine pairwise crossfade durations: 5.0s between music moods (2.0s into/out of "none"),
    # clamped gracefully for short spans (falling back to concat when d < 0.01s).
    crossfades: list[float] = []
    for i in range(len(spans) - 1):
        left = spans[i]
        right = spans[i + 1]
        base_d = 2.0 if (left.mood == "none" or right.mood == "none") else 5.0
        min_span = min(left.duration_s, right.duration_s)
        if min_span >= base_d + 0.2:
            d = base_d
        else:
            raw_d = round(min(base_d, min_span * 0.40), 4)
            d = 0.0 if raw_d < 0.01 else raw_d
        crossfades.append(d)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = output_path.with_name(f"{output_path.name}.tmp.{os.getpid()}.wav")

    with tempfile.TemporaryDirectory(prefix="ctl_music_bed_") as tmpdir:
        tmp_root = Path(tmpdir)
        seg_paths: list[Path] = []
        for idx, span in enumerate(spans):
            left_pad = crossfades[idx - 1] * 0.5 if idx > 0 else 0.0
            right_pad = crossfades[idx] * 0.5 if idx < len(spans) - 1 else 0.0
            seg_dur = span.duration_s + left_pad + right_pad
            seg_path = tmp_root / f"seg_{idx:02d}_{span.mood}.wav"
            if span.mood == "none":
                _render_silence_segment(seg_dur, seg_path)
            else:
                if span.mood not in stem_paths or not stem_paths[span.mood].is_file():
                    raise FileNotFoundError(f"Missing cached music stem for mood {span.mood!r}")
                _render_looped_stem_segment(stem_paths[span.mood], seg_dur, seg_path)
            seg_paths.append(seg_path)

        inputs: list[str] = []
        for sp in seg_paths:
            inputs.extend(["-i", str(sp)])

        filter_parts: list[str] = []
        for idx in range(len(seg_paths)):
            filter_parts.append(f"[{idx}:a]aformat=sample_fmts=fltp:channel_layouts=stereo[p{idx}]")

        prev_label = "p0"
        for idx in range(1, len(seg_paths)):
            d = crossfades[idx - 1]
            nxt_label = f"xf{idx}"
            if d < 0.01:
                filter_parts.append(f"[{prev_label}][p{idx}]concat=n=2:v=0:a=1[{nxt_label}]")
            else:
                filter_parts.append(
                    f"[{prev_label}][p{idx}]acrossfade=d={d:.4f}:c1=qsin:c2=qsin[{nxt_label}]"
                )
            prev_label = nxt_label

        fade_in_d = min(1.5, total_duration_s * 0.2)
        fade_out_d = min(3.0, total_duration_s * 0.3)
        fade_out_st = max(0.0, total_duration_s - fade_out_d)

        filter_parts.append(
            f"[{prev_label}]"
            f"afade=t=in:st=0:d={fade_in_d:.4f}:curve=qsin,"
            f"afade=t=out:st={fade_out_st:.6f}:d={fade_out_d:.4f}:curve=qsin,"
            f"apad,atrim=end_sample={total_samples}[bed]"
        )

        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            *inputs,
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[bed]",
            "-c:a",
            "pcm_s24le",
            "-ar",
            str(MUSIC_SAMPLE_RATE),
            "-ac",
            str(MUSIC_CHANNELS),
            str(tmp_out),
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True)
            os.replace(tmp_out, output_path)
        except BaseException:
            tmp_out.unlink(missing_ok=True)
            raise

    return total_samples, crossfades


# ---------------------------------------------------------------------------
# Project Manifest Telemetry Update
# ---------------------------------------------------------------------------


def _update_project_music_state(
    workspace: Path,
    *,
    music_enabled: bool,
    newly_generated_tracks: int,
) -> None:
    proj_path = workspace / "project.json"
    if not proj_path.is_file():
        return
    try:
        proj = schemas.load_project_manifest(proj_path)
    except (OSError, ValueError, ValidationError) as exc:
        logger.warning("Skipping project.json update: %s", exc)
        return
    proj.config.music_enabled = music_enabled
    if newly_generated_tracks > 0:
        proj.telemetry.music_tracks_generated += newly_generated_tracks
        proj.telemetry.estimated_api_cost_usd = round(
            proj.telemetry.estimated_api_cost_usd
            + newly_generated_tracks * LYRIA_COST_PER_TRACK_USD,
            6,
        )
    proj.updated_at = datetime.now(UTC)
    schemas.save_project_manifest(proj, proj_path)


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="music_bed.py",
        description=(
            "Stage 3b: Generate-once cached Gemini lyria-4 mood stems & equal-power "
            "act-aligned music bed stitching."
        ),
    )
    parser.add_argument(
        "--workspace", type=Path, required=True, help="Chapter workspace directory."
    )
    parser.add_argument(
        "--storyboard",
        default="02_pedagogy/director_storyboard.json",
        help="Storyboard JSON path (relative to workspace or absolute).",
    )
    parser.add_argument(
        "--no-music",
        action="store_true",
        help="Disable background music cleanly (skip lyria-4 and omit music_bed_48k.wav).",
    )
    parser.add_argument(
        "--force-regenerate",
        action="store_true",
        help="Regenerate all 4 cached lyria-4 stems in persistent local app data.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect cache and plan mood spans without API calls or FFmpeg writes.",
    )
    return parser


def main(argv: list[str] | None = None, *, client: Any | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve()
    out_bed = workspace / "03_audio" / "music_bed_48k.wav"

    try:
        if args.no_music:
            if out_bed.exists():
                out_bed.unlink()
            _update_project_music_state(workspace, music_enabled=False, newly_generated_tracks=0)
            print(
                json.dumps(
                    {
                        "status": "ok",
                        "music_enabled": False,
                        "output": None,
                        "lyria_tracks_generated": 0,
                    },
                    indent=2,
                )
            )
            return EXIT_OK

        sb_path = Path(args.storyboard)
        if not sb_path.is_absolute():
            sb_path = workspace / sb_path
        if not sb_path.is_file():
            raise FileNotFoundError(f"Storyboard not found: {sb_path}")

        storyboard = schemas.DirectorStoryboard.model_validate_json(
            sb_path.read_text(encoding="utf-8")
        )
        scene_rows = resolve_scene_frames_and_moods(workspace, storyboard)
        spans = group_mood_spans(scene_rows)
        needed_moods = {s.mood for s in spans if s.mood != "none"}

        cache_dir = resolve_music_cache_dir()
        stem_paths: dict[str, Path] = {}
        generated_count = 0
        if needed_moods or args.force_regenerate:
            stem_paths, generated_count = ensure_cached_lyria_stems(
                cache_dir,
                required_moods=None,
                force_regenerate=args.force_regenerate,
                dry_run=args.dry_run,
                client=client,
            )

        if args.dry_run:
            print(
                json.dumps(
                    {
                        "status": "ok",
                        "dry_run": True,
                        "cache_dir": str(cache_dir),
                        "spans": [{"mood": s.mood, "frames": s.frames} for s in spans],
                    },
                    indent=2,
                )
            )
            return EXIT_OK

        total_samples, crossfades = build_music_bed_filter_and_stitch(
            spans,
            stem_paths,
            out_bed,
        )
        _update_project_music_state(
            workspace,
            music_enabled=True,
            newly_generated_tracks=generated_count,
        )
        print(
            json.dumps(
                {
                    "status": "ok",
                    "music_enabled": True,
                    "cache_dir": str(cache_dir),
                    "output": str(out_bed),
                    "total_samples": total_samples,
                    "total_duration_s": round(total_samples / float(MUSIC_SAMPLE_RATE), 6),
                    "crossfades_s": crossfades,
                    "lyria_tracks_generated": generated_count,
                },
                indent=2,
            )
        )
        return EXIT_OK
    except (MusicConfigError, FileNotFoundError, ValueError, ValidationError) as exc:
        print(f"VALIDATION/CONFIG ERROR: {exc}", file=sys.stderr)
        return EXIT_VALIDATION_ERROR
    except (RuntimeError, OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"RUNTIME ERROR: {exc}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR
    except Exception as exc:
        if _is_gemini_api_error(exc):
            print(f"GEMINI API ERROR: {exc}", file=sys.stderr)
            return EXIT_RUNTIME_ERROR
        raise


def _is_gemini_api_error(exc: BaseException) -> bool:
    """Return True for google-genai Interactions or core APIError hierarchies."""
    for mod_path, cls_names in (
        ("google.genai._interactions_errors", ("GeminiNextGenAPIClientError", "APIError")),
        ("google.genai.errors", ("APIError",)),
    ):
        try:
            mod = __import__(mod_path, fromlist=list(cls_names))
            for name in cls_names:
                cls = getattr(mod, name, None)
                if isinstance(cls, type) and isinstance(exc, cls):
                    return True
        except ImportError:
            pass
    return False


if __name__ == "__main__":
    raise SystemExit(main())
