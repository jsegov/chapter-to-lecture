"""Stage 3b: Persistent cached Gemini ``lyria-4`` music stems & act-aligned crossfade bed.

Implements both the legacy v1-v4 mood-stem pipeline and the V5 Milestone 2C
phase-locked vertical ``lyria-4`` stem kit:
  - Strictly ``lyria-4`` only (zero external libraries, zero CC0 sourcing, zero
    third-party copyrighted tracks).
  - Resolves persistent local app-data cache inside Python:
      1. ``$PLUGIN_DATA/music`` (when non-empty)
      2. ``%LOCALAPPDATA%\\chapter-to-lecture\\music`` on Windows
      3. ``${XDG_DATA_HOME:-$HOME/.local/share}/chapter-to-lecture/music`` on Unix
  - ``legacy_crossfade`` mode (default for 100% backward compatibility):
    Generates the 4 harmonic-world mood stems (``curiosity``, ``build``,
    ``derivation``, ``resolution``) once via ``lyria-4`` and stitches act-aligned
    spans via 5.0s equal-power quarter-sine ``acrossfade``.
  - ``vertical_stems`` mode (V5 Milestone 2C):
    Generates 1 master 3-stem arrangement (``full_arrangement.wav``, $0.10) +
    3 strictly 1-stem-per-turn ``previous_interaction_id`` edits ($0.30, $0.40
    total once per book), caches under ``<BOOK_DIR>/music_vertical/`` (or shared
    book cache dir) alongside ``vertical_manifest.json``, verifies and aligns bar
    phase via pure-NumPy FFT onset cross-correlation (ZERO ``scipy``), and renders
    time-aligned 0.5-1.5s equal-power (cos/sin) vertical crossfades driven by
    scene acts and beat events (``pause_and_ponder``, ``act4_formalism_reveal``,
    ``act6_caveats_misconceptions`` / tension), falling back cleanly to 5.0s
    equal-power ``acrossfade`` whenever ``onset_correlation < 0.70``.
  - Output is always exact sample count ``total_frames * 1600`` (48 kHz stereo
    ``pcm_s24le``) into ``03_audio/music_bed_48k.wav``.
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
import re
import subprocess
import sys
import tempfile
import time
import wave
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import ValidationError

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import ctl_tokens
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
LYRIA_INTERACTION_RETENTION_DAYS = 55

MUSIC_MODES: tuple[str, ...] = ("legacy_crossfade", "vertical_stems")
DEFAULT_MUSIC_MODE = "legacy_crossfade"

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

# V6 optional studio acoustic timbre hints for fresh stem generation (opt-in only;
# default prompts and <BOOK_DIR>/music_vertical/ caches stay 100% unchanged for $0 reuse).
THEME_MUSIC_MOOD_NOTES: dict[str, str] = {
    "warm_chalkboard": (
        "Intimate late-evening university seminar room warmth; dry close-mic felt piano "
        "and mellow chamber cello."
    ),
    "engineering_vellum": (
        "Crisp, focused studio workshop clarity; articulate felt piano, clean muted marimba "
        "pulse, and light chamber strings."
    ),
    "editorial_broadsheet": (
        "Refined print-essay chamber acoustics; expressive felt piano and warm resonant cello."
    ),
}


def resolve_theme_music_mood_note(theme_mood_hint: str | None) -> str | None:
    """Resolve an optional V6 theme ID into its opt-in studio acoustic timbre hint."""
    if theme_mood_hint is None or not str(theme_mood_hint).strip():
        return None
    cleaned = str(theme_mood_hint).strip()
    ctl_tokens.check_not_removed_obsidian_theme(cleaned, source="music_bed.theme_mood_hint")
    if cleaned not in THEME_MUSIC_MOOD_NOTES:
        valid = ", ".join(sorted(THEME_MUSIC_MOOD_NOTES))
        raise ValueError(f"Unsupported theme_mood_hint {cleaned!r}; expected one of: {valid}")
    return THEME_MUSIC_MOOD_NOTES[cleaned]


# ---------------------------------------------------------------------------
# V5 Milestone 2C: Phase-Locked Vertical `lyria-4` Stem Kit Constants
# ---------------------------------------------------------------------------

VERTICAL_STEM_KEYS: tuple[str, ...] = (
    "full_arrangement",
    "stem_derivation",
    "stem_pause_bed",
    "stem_tension",
)
VERTICAL_STEM_FILES: tuple[str, ...] = (
    "full_arrangement.wav",
    "stem_derivation.wav",
    "stem_pause_bed.wav",
    "stem_tension.wav",
)
VERTICAL_STEM_FILE_MAP: dict[str, str] = dict(
    zip(VERTICAL_STEM_KEYS, VERTICAL_STEM_FILES, strict=True)
)

ONSET_HOP_MS = 10.0
ONSET_HOP_SAMPLES = int(MUSIC_SAMPLE_RATE * ONSET_HOP_MS / 1000.0)  # 480
ONSET_WIN_SAMPLES = ONSET_HOP_SAMPLES * 2  # 960 (20 ms Hann window, 50% overlap)
ONSET_MAX_LAG_MS = 500.0
ONSET_MAX_LAG_HOPS = int(ONSET_MAX_LAG_MS / ONSET_HOP_MS)  # 50
ONSET_FINE_HOP_SAMPLES = int(MUSIC_SAMPLE_RATE * 0.001)  # 48 (1 ms fine refinement)
ONSET_CORRELATION_THRESHOLD = 0.70

VERTICAL_CROSSFADE_MIN_S = 0.5
VERTICAL_CROSSFADE_MAX_S = 1.5
VERTICAL_CROSSFADE_ACT_S = 1.25
VERTICAL_CROSSFADE_BEAT_S = 0.75
VERTICAL_RENDER_CHUNK_SAMPLES = MUSIC_SAMPLE_RATE * 10  # 10s streaming block

ACT_TO_VERTICAL_STEM: dict[str, str] = {
    "act0_stage_setting": "full_arrangement",
    "act1_hook": "full_arrangement",
    "act2_toy_sandbox": "full_arrangement",
    "act3_visual_discovery": "full_arrangement",
    "act4_formalism_reveal": "stem_derivation",
    "act5_scale_nuance": "stem_derivation",
    "act6_caveats_misconceptions": "stem_tension",
    "act7_synthesis_callback": "full_arrangement",
}

TENSION_INTENT_KEYWORDS: frozenset[str] = frozenset(
    {
        "tension",
        "caveat",
        "caveats",
        "misconception",
        "misconceptions",
        "trap",
        "traps",
        "conflict",
        "paradox",
        "refutation",
        "warning",
        "failure",
        "pitfall",
    }
)

_SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_INTENT_TOKEN_RE = re.compile(r"[a-z]+")


class MusicConfigError(RuntimeError):
    """Raised when GEMINI_API_KEY is missing during uncached stem generation."""


@dataclass(frozen=True)
class MoodSpan:
    mood: str  # "curiosity" | "build" | "derivation" | "resolution" | "none"
    frames: int

    @property
    def duration_s(self) -> float:
        return self.frames / float(FPS)


@dataclass(frozen=True)
class VerticalStemSpec:
    """Declarative specification for one stem in the 4-stem vertical kit."""

    stem_key: str
    filename: str
    parent_stem: str | None
    edit_operation: str  # "master" | "remove" | "add" | "swap"
    instruments: frozenset[str]
    prompt: str


@dataclass(frozen=True)
class VerticalSpan:
    """Beat- or act-aligned span mapped to a vertical stem (or ``"none"``)."""

    stem: str  # "full_arrangement" | "stem_derivation" | "stem_pause_bed" | "stem_tension" | "none"
    frames: int
    trigger: str = "act"  # "act" | "pause_and_ponder" | "tension" | "mood"

    @property
    def duration_s(self) -> float:
        return self.frames / float(FPS)


VERTICAL_STEM_KIT: dict[str, VerticalStemSpec] = {
    "full_arrangement": VerticalStemSpec(
        stem_key="full_arrangement",
        filename="full_arrangement.wav",
        parent_stem=None,
        edit_operation="master",
        instruments=frozenset({"felt_piano", "warm_cello", "marimba_pulse"}),
        prompt=(
            "Create a 4-minute minimalist contemplative 3-stem instrumental arrangement in "
            "D minor at 80 BPM with felt acoustic piano, warm cello, and a subtle marimba pulse. "
            "Strictly instrumental, no vocals, no drums, clear steady 80 BPM pulse, spacious "
            "midrange suitable for underscoring spoken narration."
        ),
    ),
    "stem_derivation": VerticalStemSpec(
        stem_key="stem_derivation",
        filename="stem_derivation.wav",
        parent_stem="full_arrangement",
        edit_operation="remove",
        instruments=frozenset({"felt_piano", "warm_cello"}),
        prompt=(
            "Remove only the marimba pulse; keep felt piano and warm cello identical "
            "in tempo, key, and timing."
        ),
    ),
    "stem_pause_bed": VerticalStemSpec(
        stem_key="stem_pause_bed",
        filename="stem_pause_bed.wav",
        parent_stem="stem_derivation",
        edit_operation="remove",
        instruments=frozenset({"felt_piano"}),
        prompt=(
            "Remove only the warm cello; isolate solo felt piano identical in tempo, "
            "key, and timing."
        ),
    ),
    "stem_tension": VerticalStemSpec(
        stem_key="stem_tension",
        filename="stem_tension.wav",
        parent_stem="full_arrangement",
        edit_operation="swap",
        instruments=frozenset({"felt_piano", "warm_cello", "pizzicato_bass"}),
        prompt=(
            "Swap only the marimba pulse to a subtle low pizzicato bass; keep felt piano "
            "and warm cello identical in tempo, key, and timing."
        ),
    ),
}


def validate_single_stem_turn_edit(
    parent_instruments: frozenset[str] | set[str],
    target_instruments: frozenset[str] | set[str],
    edit_operation: str,
) -> int:
    """Enforce strictly 1 stem modified per ``lyria-4`` vertical edit turn.

    Returns ``1`` on a valid single-stem modification (1 remove, 1 add, or 1 swap);
    raises ``ValueError`` if 0 or >1 stems are changed in a single turn.
    """
    parent_set = frozenset(parent_instruments)
    target_set = frozenset(target_instruments)
    removed = parent_set - target_set
    added = target_set - parent_set

    if edit_operation == "remove":
        if len(removed) != 1 or len(added) != 0:
            raise ValueError(
                "Vertical lyria-4 'remove' turn must modify strictly 1 stem "
                f"(1 removed, 0 added); got removed={sorted(removed)}, added={sorted(added)}."
            )
        return 1
    if edit_operation == "add":
        if len(added) != 1 or len(removed) != 0:
            raise ValueError(
                "Vertical lyria-4 'add' turn must modify strictly 1 stem "
                f"(1 added, 0 removed); got removed={sorted(removed)}, added={sorted(added)}."
            )
        return 1
    if edit_operation == "swap":
        if len(removed) != 1 or len(added) != 1:
            raise ValueError(
                "Vertical lyria-4 'swap' turn must modify strictly 1 stem "
                f"(1 removed, 1 added); got removed={sorted(removed)}, added={sorted(added)}."
            )
        return 1
    raise ValueError(
        f"Invalid vertical stem edit_operation {edit_operation!r}; "
        "expected 'remove', 'add', or 'swap'."
    )


def _validate_vertical_stem_kit(kit: Mapping[str, VerticalStemSpec] = VERTICAL_STEM_KIT) -> None:
    """Verify every derived stem in the vertical kit obeys strictly 1-stem-per-turn."""
    for stem_key in VERTICAL_STEM_KEYS:
        spec = kit[stem_key]
        if spec.edit_operation == "master":
            if spec.parent_stem is not None:
                raise ValueError(f"Master stem {stem_key!r} must not declare a parent_stem.")
            continue
        if spec.parent_stem is None or spec.parent_stem not in kit:
            raise ValueError(
                f"Derived stem {stem_key!r} has missing/unknown parent_stem {spec.parent_stem!r}."
            )
        parent = kit[spec.parent_stem]
        validate_single_stem_turn_edit(parent.instruments, spec.instruments, spec.edit_operation)


_validate_vertical_stem_kit()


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


def _normalize_music_mode(mode: str | None) -> str:
    """Normalize CLI/config music mode aliases to canonical mode strings."""
    if mode is None:
        return DEFAULT_MUSIC_MODE
    cleaned = mode.strip().lower()
    if cleaned in ("legacy", "legacy_crossfade"):
        return "legacy_crossfade"
    if cleaned in ("vertical", "vertical_stems"):
        return "vertical_stems"
    raise ValueError(
        f"Unsupported music_mode {mode!r}; expected 'legacy_crossfade' or 'vertical_stems'."
    )


def _read_project_manifest_metadata(
    workspace: Path,
) -> tuple[str | None, str | None, str | None]:
    """Read ``(book_id, book_memory_path, music_mode)`` safely from ``project.json``."""
    proj_path = workspace / "project.json"
    if not proj_path.is_file():
        return None, None, None

    raw_data: dict[str, Any] | None = None
    try:
        loaded = json.loads(proj_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw_data = loaded
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Ignoring unreadable project.json at %s: %s", proj_path, exc)
        return None, None, None

    try:
        proj = schemas.load_project_manifest(proj_path)
        mode_val = getattr(proj.config, "music_mode", None)
        if mode_val is None and raw_data is not None:
            cfg = raw_data.get("config")
            if isinstance(cfg, dict) and isinstance(cfg.get("music_mode"), str):
                mode_val = cfg["music_mode"]
        return proj.book_id, proj.book_memory_path, mode_val
    except (OSError, ValueError, ValidationError):
        if raw_data is None:
            return None, None, None
        book_id = raw_data.get("book_id") if isinstance(raw_data.get("book_id"), str) else None
        bm_path = (
            raw_data.get("book_memory_path")
            if isinstance(raw_data.get("book_memory_path"), str)
            else None
        )
        cfg = raw_data.get("config")
        mode_val = (
            cfg.get("music_mode")
            if isinstance(cfg, dict) and isinstance(cfg.get("music_mode"), str)
            else None
        )
        return book_id, bm_path, mode_val


def resolve_music_mode(workspace: Path, cli_mode: str | None = None) -> str:
    """Resolve active music pipeline mode (CLI flag overrides ``project.json``)."""
    if cli_mode is not None:
        return _normalize_music_mode(cli_mode)
    _book_id, _bm_path, proj_mode = _read_project_manifest_metadata(workspace)
    if proj_mode is not None:
        return _normalize_music_mode(proj_mode)
    return DEFAULT_MUSIC_MODE


def _sanitize_book_slug(book_id: str | None) -> str:
    raw = (book_id or "").strip()
    cleaned = _SAFE_SLUG_RE.sub("_", raw).strip("_")
    return cleaned or "default_book"


def resolve_vertical_music_cache_dir(
    workspace: Path,
    *,
    book_id: str | None = None,
    book_dir: Path | None = None,
) -> Path:
    """Resolve book-level vertical stem cache directory strictly inside Python.

    Precedence:
      1. Explicit ``book_dir / "music_vertical"`` when ``book_dir`` is provided.
      2. Discovered ``<BOOK_DIR>/music_vertical`` when ``book_memory.json``,
         ``visual_bible.json``, or ``music_vertical/`` exists in the resolved book
         directory (from ``project.json.book_memory_path`` or ``workspace.parent``).
      3. Persistent app-data book cache:
         ``resolve_music_cache_dir() / "vertical" / <book_id>``.
    """
    if book_dir is not None:
        return book_dir.resolve() / "music_vertical"

    ws = workspace.resolve()
    proj_book_id, bm_rel, _proj_mode = _read_project_manifest_metadata(ws)

    candidate_book_dirs: list[Path] = []
    if bm_rel:
        bm_candidate = Path(bm_rel)
        if not bm_candidate.is_absolute():
            bm_candidate = (ws / bm_candidate).resolve()
        candidate_book_dirs.append(bm_candidate.parent)
    if ws.parent not in candidate_book_dirs:
        candidate_book_dirs.append(ws.parent)

    for cand in candidate_book_dirs:
        if (
            (cand / "book_memory.json").is_file()
            or (cand / "visual_bible.json").is_file()
            or (cand / "music_vertical").is_dir()
        ):
            return cand / "music_vertical"

    safe_book_id = _sanitize_book_slug(book_id or proj_book_id)
    return resolve_music_cache_dir() / "vertical" / safe_book_id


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


def _extract_interaction_id(interaction: Any) -> str | None:
    for key in ("id", "interaction_id", "name"):
        val = _extract_attr_or_key(interaction, key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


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
    theme_mood_hint: str | None = None,
) -> dict[str, Any]:
    """Construct verified ``lyria-4`` ``interactions.create`` kwargs (NO system_instruction)."""
    prompt = STEM_PROMPTS[mood]
    mood_note = resolve_theme_music_mood_note(theme_mood_hint)
    if mood_note:
        prompt = f"{prompt} {mood_note}"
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
    theme_mood_hint: str | None = None,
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
            theme_mood_hint=theme_mood_hint,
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
# V5 Milestone 2C: Strictly 1-Stem-Per-Turn Vertical `lyria-4` Stem Kit
# ---------------------------------------------------------------------------


def _is_interaction_id_fresh(
    created_at_iso: str | None,
    *,
    now: datetime | None = None,
) -> bool:
    """Return True when a stored Interactions API ID is within the 55-day Paid TTL."""
    if not created_at_iso:
        return False
    try:
        ts = datetime.fromisoformat(created_at_iso)
    except ValueError:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    ref_now = now or datetime.now(UTC)
    return (ref_now - ts) < timedelta(days=LYRIA_INTERACTION_RETENTION_DAYS)


def build_vertical_lyria_request_kwargs(
    stem_key: str,
    *,
    parent_interaction_id: str | None = None,
    parent_wav_bytes: bytes | None = None,
    stem_spec: VerticalStemSpec | None = None,
    parent_spec: VerticalStemSpec | None = None,
    theme_mood_hint: str | None = None,
) -> dict[str, Any]:
    """Construct verified ``lyria-4`` kwargs for the 1-stem-per-turn vertical kit.

    Enforces:
      - Zero ``system_instruction`` (verified ``lyria-4`` constraint).
      - ``store=True`` so ``interaction.id`` is persisted for ``previous_interaction_id``
        branching within the 55-day retention window.
      - Programmatic 1-stem-per-turn validation on every derived stem edit.
      - Inline audio ``data`` fallback (never 48h Files API URI) if re-branching
        after 55-day expiry without an active ``parent_interaction_id``.
    """
    spec = stem_spec or VERTICAL_STEM_KIT[stem_key]
    if spec.edit_operation == "master":
        if spec.parent_stem is not None or parent_interaction_id is not None:
            raise ValueError(f"Master stem {spec.stem_key!r} must not reference a parent stem.")
        prompt = spec.prompt
        mood_note = resolve_theme_music_mood_note(theme_mood_hint)
        if mood_note:
            prompt = f"{prompt} {mood_note}"
        return {
            "model": LYRIA_MODEL,
            "input": prompt,
            "store": True,
            "response_format": {"type": "audio", "mime_type": "audio/wav"},
        }

    resolved_parent = parent_spec
    if resolved_parent is None:
        if spec.parent_stem is None or spec.parent_stem not in VERTICAL_STEM_KIT:
            raise ValueError(
                f"Derived stem {spec.stem_key!r} has missing/unknown parent_stem "
                f"{spec.parent_stem!r}."
            )
        resolved_parent = VERTICAL_STEM_KIT[spec.parent_stem]

    # Programmatic single-stem-per-turn guard!
    validate_single_stem_turn_edit(
        resolved_parent.instruments,
        spec.instruments,
        spec.edit_operation,
    )

    if parent_interaction_id:
        return {
            "model": LYRIA_MODEL,
            "input": spec.prompt,
            "previous_interaction_id": parent_interaction_id,
            "store": True,
            "response_format": {"type": "audio", "mime_type": "audio/wav"},
        }

    if parent_wav_bytes is not None:
        parent_b64 = base64.b64encode(parent_wav_bytes).decode("ascii")
        return {
            "model": LYRIA_MODEL,
            "input": [
                {"type": "text", "text": spec.prompt},
                {
                    "type": "audio",
                    "data": parent_b64,
                    "mime_type": "audio/wav",
                },
            ],
            "store": True,
            "response_format": {"type": "audio", "mime_type": "audio/wav"},
        }

    raise ValueError(
        f"Derived vertical stem {spec.stem_key!r} requires parent_interaction_id "
        "or inline parent_wav_bytes."
    )


def _load_vertical_manifest_safe(cache_dir: Path) -> dict[str, Any] | None:
    manifest_path = cache_dir / "vertical_manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Ignoring unreadable vertical_manifest.json at %s: %s", manifest_path, exc)
        return None


def ensure_cached_vertical_lyria_stems(
    cache_dir: Path,
    *,
    book_id: str = "default_book",
    force_regenerate: bool = False,
    dry_run: bool = False,
    client: Any | None = None,
    theme_mood_hint: str | None = None,
) -> tuple[dict[str, Path], int, dict[str, dict[str, Any]]]:
    """Ensure all 4 phase-locked vertical ``lyria-4`` stems exist in book cache.

    Generates the 1 master + 3 single-stem-per-turn edits once per book ($0.40)
    and reuses permanently at $0.00 on all subsequent chapters in that book.

    Returns ``(stem_paths, newly_generated_count, interaction_meta)``.
    """
    _validate_vertical_stem_kit()
    cache_dir.mkdir(parents=True, exist_ok=True)
    stem_paths: dict[str, Path] = {
        key: cache_dir / VERTICAL_STEM_FILE_MAP[key] for key in VERTICAL_STEM_KEYS
    }

    existing_manifest = None if force_regenerate else _load_vertical_manifest_safe(cache_dir)
    interaction_meta: dict[str, dict[str, Any]] = {}
    if isinstance(existing_manifest, dict):
        prev_stems = existing_manifest.get("stems")
        if isinstance(prev_stems, dict):
            for key in VERTICAL_STEM_KEYS:
                entry = prev_stems.get(key)
                if isinstance(entry, dict):
                    interaction_meta[key] = {
                        "interaction_id": entry.get("interaction_id"),
                        "interaction_created_at": entry.get("interaction_created_at"),
                    }

    if force_regenerate or not _is_valid_cached_stem(stem_paths["full_arrangement"]):
        # Missing/forced master regenerates the full coherent 4-stem kit in topological order.
        missing = list(VERTICAL_STEM_KEYS)
    else:
        missing = [k for k in VERTICAL_STEM_KEYS if not _is_valid_cached_stem(stem_paths[k])]

    if not missing:
        logger.info(
            "Vertical music cache hit (%s, book=%s): 0 lyria-4 API calls ($0.00).",
            cache_dir,
            book_id,
        )
        return stem_paths, 0, interaction_meta

    if dry_run:
        logger.info(
            "Dry run: would generate %d vertical lyria-4 stem(s): %s",
            len(missing),
            missing,
        )
        return stem_paths, 0, interaction_meta

    api_client = client or make_lyria_client(timeout_ms=LYRIA_TIMEOUT_MS)
    generated_count = 0
    wav_bytes_cache: dict[str, bytes] = {}

    for stem_key in VERTICAL_STEM_KEYS:
        if stem_key not in missing:
            continue
        spec = VERTICAL_STEM_KIT[stem_key]
        parent_id: str | None = None
        parent_bytes: bytes | None = None
        if spec.parent_stem is not None:
            p_meta = interaction_meta.get(spec.parent_stem, {})
            cand_id = p_meta.get("interaction_id")
            cand_ts = p_meta.get("interaction_created_at")
            if isinstance(cand_id, str) and cand_id and _is_interaction_id_fresh(cand_ts):
                parent_id = cand_id
            if parent_id is None:
                if spec.parent_stem in wav_bytes_cache:
                    parent_bytes = wav_bytes_cache[spec.parent_stem]
                elif _is_valid_cached_stem(stem_paths[spec.parent_stem]):
                    parent_bytes = stem_paths[spec.parent_stem].read_bytes()

        logger.info("Generating vertical lyria-4 stem %r -> %s", stem_key, stem_paths[stem_key])
        kwargs = build_vertical_lyria_request_kwargs(
            stem_key,
            parent_interaction_id=parent_id,
            parent_wav_bytes=parent_bytes,
            theme_mood_hint=theme_mood_hint,
        )
        interaction = api_client.interactions.create(**kwargs)
        payload = _extract_audio_payload(interaction)
        raw = base64.b64decode(payload) if isinstance(payload, str) else bytes(payload)
        wav_bytes = _normalize_stem_to_48k_stereo_wav(raw)
        _save_bytes_atomic(stem_paths[stem_key], wav_bytes)
        wav_bytes_cache[stem_key] = wav_bytes
        generated_count += 1
        interaction_meta[stem_key] = {
            "interaction_id": _extract_interaction_id(interaction),
            "interaction_created_at": datetime.now(UTC).isoformat(),
        }

    return stem_paths, generated_count, interaction_meta


# ---------------------------------------------------------------------------
# Pure-NumPy WAV PCM I/O & FFT Onset Alignment (ZERO `scipy`!)
# ---------------------------------------------------------------------------


def _decode_pcm_bytes_float32(raw: bytes, *, channels: int, sampwidth: int) -> np.ndarray:
    """Decode raw little-endian PCM bytes (8/16/24/32-bit) to float32 ``(N, channels)``."""
    if not raw:
        return np.zeros((0, channels), dtype=np.float32)

    if sampwidth == 2:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 3:
        raw_u8 = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        u32 = (
            (raw_u8[:, 0].astype(np.uint32) << 8)
            | (raw_u8[:, 1].astype(np.uint32) << 16)
            | (raw_u8[:, 2].astype(np.uint32) << 24)
        )
        i32 = u32.view(np.int32) >> 8
        arr = i32.astype(np.float32) / 8388608.0
    elif sampwidth == 4:
        arr = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    elif sampwidth == 1:
        arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"Unsupported WAV PCM sample width: {sampwidth} bytes.")

    return arr.reshape(-1, channels)


def _read_wav_pcm_float32(path: Path) -> tuple[np.ndarray, int]:
    """Read a WAV file into 48 kHz stereo float32 ``(N, 2)`` in ``[-1.0, 1.0]``."""
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    if sr == MUSIC_SAMPLE_RATE and ch == MUSIC_CHANNELS and sw in (1, 2, 3, 4):
        return _decode_pcm_bytes_float32(raw, channels=ch, sampwidth=sw), sr

    norm_bytes = _normalize_stem_to_48k_stereo_wav(path.read_bytes())
    with wave.open(io.BytesIO(norm_bytes), "rb") as wf:
        sr_n = wf.getframerate()
        ch_n = wf.getnchannels()
        sw_n = wf.getsampwidth()
        raw_n = wf.readframes(wf.getnframes())
    return _decode_pcm_bytes_float32(raw_n, channels=ch_n, sampwidth=sw_n), sr_n


def _encode_float32_to_pcm24_bytes(stereo_f32: np.ndarray) -> bytes:
    """Encode float32 ``(N, C)`` in ``[-1.0, 1.0]`` to packed 24-bit little-endian PCM."""
    clipped = np.clip(stereo_f32, -1.0, 1.0)
    i32 = np.rint(clipped * 8388607.0).astype("<i4")
    return i32.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()


def _write_wav_pcm24(
    path: Path,
    stereo_f32: np.ndarray,
    *,
    sample_rate: int = MUSIC_SAMPLE_RATE,
) -> Path:
    """Atomically write a stereo 24-bit PCM RIFF WAV using stdlib ``wave`` + NumPy."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}.{time.time_ns()}")
    n_samples = int(stereo_f32.shape[0])
    channels = int(stereo_f32.shape[1]) if stereo_f32.ndim == 2 else 1
    try:
        with tmp_path.open("wb") as fh:
            with wave.open(fh, "wb") as wf:
                wf.setnchannels(channels)
                wf.setsampwidth(3)
                wf.setframerate(sample_rate)
                for offset in range(0, n_samples, VERTICAL_RENDER_CHUNK_SAMPLES):
                    chunk = stereo_f32[offset : offset + VERTICAL_RENDER_CHUNK_SAMPLES]
                    wf.writeframes(_encode_float32_to_pcm24_bytes(chunk))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return path


def _compute_onset_envelope(
    mono_f32: np.ndarray,
    *,
    sample_rate: int = MUSIC_SAMPLE_RATE,
    hop_samples: int = ONSET_HOP_SAMPLES,
    win_samples: int = ONSET_WIN_SAMPLES,
) -> np.ndarray:
    """Compute 10 ms hop half-wave rectified spectral-flux + RMS onset envelope.

    Strictly pure NumPy (``np.fft.rfft``); zero ``scipy`` dependency.
    """
    if mono_f32.size < win_samples + hop_samples:
        return np.zeros(0, dtype=np.float32)

    frames = np.lib.stride_tricks.sliding_window_view(mono_f32, win_samples)[::hop_samples]
    if frames.shape[0] < 2:
        return np.zeros(0, dtype=np.float32)

    hann = np.hanning(win_samples).astype(np.float32)
    windowed = frames * hann[None, :]
    mag = np.abs(np.fft.rfft(windowed, axis=1))

    # Band-limit spectral flux to musical core (50 Hz - 4000 Hz) so high-frequency
    # hiss or removed high overtones do not swamp shared piano/cello note attacks.
    freqs = np.fft.rfftfreq(win_samples, d=1.0 / float(sample_rate))
    band_mask = (freqs >= 50.0) & (freqs <= 4000.0)
    band_mag = mag[:, band_mask] if np.any(band_mask) else mag
    log_mag = np.log1p(10.0 * band_mag)
    flux = np.maximum(0.0, np.diff(log_mag, axis=0)).sum(axis=1).astype(np.float32)

    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    rms_onset = np.maximum(0.0, np.diff(rms)).astype(np.float32)

    flux_norm = float(np.linalg.norm(flux))
    rms_norm = float(np.linalg.norm(rms_onset))
    if flux_norm > 1e-9 and rms_norm > 1e-9:
        return (0.5 * (flux / flux_norm) + 0.5 * (rms_onset / rms_norm)).astype(np.float32)
    if flux_norm > 1e-9:
        return (flux / flux_norm).astype(np.float32)
    if rms_norm > 1e-9:
        return (rms_onset / rms_norm).astype(np.float32)
    return np.zeros(flux.shape[0], dtype=np.float32)


def _fft_normalized_xcorr(
    env_master: np.ndarray,
    env_stem: np.ndarray,
    *,
    max_lag_bins: int,
) -> tuple[int, float, np.ndarray, np.ndarray]:
    """Normalized circular cross-correlation over ``[-max_lag_bins, +max_lag_bins]``.

    Strictly uses ``np.fft.rfft`` / ``np.fft.irfft``. Positive lag ``L > 0`` means
    ``env_stem`` is delayed relative to ``env_master`` (``env_stem[k + L] ~= env_master[k]``).
    """
    m = min(int(env_master.size), int(env_stem.size))
    if m < 4 or max_lag_bins < 1:
        empty_lags = np.zeros(1, dtype=np.int64)
        return 0, 0.0, empty_lags, np.zeros(1, dtype=np.float64)

    eff_max_lag = min(max_lag_bins, max(1, m // 3))
    a = env_master[:m].astype(np.float64)
    b = env_stem[:m].astype(np.float64)
    a = a - np.mean(a)
    b = b - np.mean(b)

    denom = math.sqrt(float(np.dot(a, a) * np.dot(b, b)))
    lags = np.arange(-eff_max_lag, eff_max_lag + 1, dtype=np.int64)
    if denom <= 1e-15:
        return 0, 0.0, lags, np.zeros_like(lags, dtype=np.float64)

    n_fft = 1 << (m + 2 * eff_max_lag).bit_length()
    fa = np.fft.rfft(a, n=n_fft)
    fb = np.fft.rfft(b, n=n_fft)
    xcorr_full = np.fft.irfft(np.conj(fa) * fb, n=n_fft)

    neg_part = xcorr_full[n_fft - eff_max_lag : n_fft]
    pos_part = xcorr_full[0 : eff_max_lag + 1]
    corr_window = np.clip(np.concatenate([neg_part, pos_part]) / denom, -1.0, 1.0)

    peak_idx = int(np.argmax(corr_window))
    best_lag = int(lags[peak_idx])
    best_corr = float(corr_window[peak_idx])
    return best_lag, best_corr, lags, corr_window


def _parabolic_peak_offset(y_left: float, y_mid: float, y_right: float) -> float:
    denom = y_left - 2.0 * y_mid + y_right
    if abs(denom) <= 1e-12:
        return 0.0
    delta = 0.5 * (y_left - y_right) / denom
    return max(-0.5, min(0.5, delta))


def _refine_lag_samples_fft(
    mono_master: np.ndarray,
    mono_stem: np.ndarray,
    coarse_lag_samples: int,
    coarse_lags: np.ndarray,
    coarse_corr_curve: np.ndarray,
    *,
    hop_samples: int = ONSET_HOP_SAMPLES,
    fine_hop_samples: int = ONSET_FINE_HOP_SAMPLES,
    max_lag_samples: int = ONSET_MAX_LAG_HOPS * ONSET_HOP_SAMPLES,
) -> int:
    """Refine coarse 10 ms lag to sub-millisecond (< 1 ms) precision via pure-NumPy FFT."""
    max_analysis_samples = MUSIC_SAMPLE_RATE * 30  # cap at 30s for O(N) < 5ms speed
    n = min(int(mono_master.size), int(mono_stem.size), max_analysis_samples)
    fine_win = hop_samples  # 10 ms sliding RMS window stepped at 1 ms fine hop

    if n >= fine_win + 8 * fine_hop_samples:
        m_seg = mono_master[:n].astype(np.float64)
        s_seg = mono_stem[:n].astype(np.float64)

        cs_m = np.concatenate(([0.0], np.cumsum(m_seg * m_seg)))
        cs_s = np.concatenate(([0.0], np.cumsum(s_seg * s_seg)))
        rms_m = np.sqrt(np.maximum((cs_m[fine_win:] - cs_m[:-fine_win]) / float(fine_win), 0.0))[
            ::fine_hop_samples
        ]
        rms_s = np.sqrt(np.maximum((cs_s[fine_win:] - cs_s[:-fine_win]) / float(fine_win), 0.0))[
            ::fine_hop_samples
        ]
        onset_m = np.maximum(0.0, np.diff(rms_m))
        onset_s = np.maximum(0.0, np.diff(rms_s))

        if onset_m.size >= 16 and onset_s.size >= 16:
            fine_center = round(coarse_lag_samples / float(fine_hop_samples))
            fine_radius = max(2, round(hop_samples / float(fine_hop_samples)) + 1)
            needed_max_lag = min(abs(fine_center) + fine_radius, max(1, int(onset_m.size) // 3))
            if needed_max_lag >= 1:
                _lag, _corr, f_lags, f_curve = _fft_normalized_xcorr(
                    onset_m, onset_s, max_lag_bins=needed_max_lag
                )
                lo = fine_center - fine_radius
                hi = fine_center + fine_radius
                mask = (f_lags >= lo) & (f_lags <= hi)
                if np.any(mask):
                    sub_lags = f_lags[mask]
                    sub_curve = f_curve[mask]
                    sub_idx = int(np.argmax(sub_curve))
                    if float(sub_curve[sub_idx]) >= 0.45:
                        delta = 0.0
                        if 0 < sub_idx < sub_curve.size - 1:
                            delta = _parabolic_peak_offset(
                                float(sub_curve[sub_idx - 1]),
                                float(sub_curve[sub_idx]),
                                float(sub_curve[sub_idx + 1]),
                            )
                        refined = round((float(sub_lags[sub_idx]) + delta) * fine_hop_samples)
                        return max(-max_lag_samples, min(max_lag_samples, refined))

    # Fallback: 3-point parabolic refinement on coarse spectral-flux correlation curve
    if coarse_corr_curve.size >= 3:
        peak_idx = int(np.argmax(coarse_corr_curve))
        if 0 < peak_idx < coarse_corr_curve.size - 1:
            delta = _parabolic_peak_offset(
                float(coarse_corr_curve[peak_idx - 1]),
                float(coarse_corr_curve[peak_idx]),
                float(coarse_corr_curve[peak_idx + 1]),
            )
            refined = round((float(coarse_lags[peak_idx]) + delta) * hop_samples)
            return max(-max_lag_samples, min(max_lag_samples, refined))

    return max(-max_lag_samples, min(max_lag_samples, coarse_lag_samples))


def _apply_sample_lag_shift(
    stereo: np.ndarray,
    lag_samples: int,
    target_len: int,
) -> np.ndarray:
    """Trim/pad stereo PCM by exact integer ``lag_samples`` to bar-lock to master.

    Positive ``lag_samples`` means ``stereo`` starts late relative to master, so we
    trim ``lag_samples`` leading samples and zero-pad the tail to ``target_len``.
    Negative ``lag_samples`` means ``stereo`` starts early, so we prepend ``-lag_samples``
    leading zeros and trim/pad the tail to ``target_len``.
    """
    out = np.zeros((target_len, stereo.shape[1]), dtype=np.float32)
    src_len = int(stereo.shape[0])
    if target_len <= 0 or src_len <= 0:
        return out

    if lag_samples >= 0:
        if lag_samples < src_len:
            copy_len = min(target_len, src_len - lag_samples)
            out[:copy_len] = stereo[lag_samples : lag_samples + copy_len]
    else:
        pad = -lag_samples
        if pad < target_len:
            copy_len = min(target_len - pad, src_len)
            out[pad : pad + copy_len] = stereo[:copy_len]
    return out


def verify_and_align_vertical_stems(
    master_path: Path,
    derived_paths: Mapping[str, Path] | Sequence[Path],
    *,
    aligned_dir: Path | None = None,
    correlation_threshold: float = ONSET_CORRELATION_THRESHOLD,
    hop_samples: int = ONSET_HOP_SAMPLES,
    max_lag_hops: int = ONSET_MAX_LAG_HOPS,
) -> dict[str, Any]:
    """Verify bar alignment via pure-NumPy FFT onset cross-correlation & align stems.

    Reads 48 kHz stereo PCM via stdlib ``wave`` + ``np.frombuffer`` (16-bit & 24-bit),
    downmixes to mono float32, computes 10 ms (480-sample) hop half-wave rectified
    spectral-flux / RMS onset envelopes ``E_master`` and ``E_stem``, and evaluates
    normalized circular cross-correlation over ``+/- 500 ms`` (``+/- 50`` hops)
    strictly via ``np.fft.rfft`` / ``np.fft.irfft`` (ZERO ``scipy``!).

    When all stems satisfy ``onset_correlation >= correlation_threshold`` (0.70),
    writes exact integer-sample bar-locked stems under ``aligned_dir`` and sets
    ``phase_locked=True``. Otherwise records diagnostic warnings and signals
    ``render_strategy="acrossfade_fallback"``.
    """
    master_stereo, sr = _read_wav_pcm_float32(master_path)
    master_len = int(master_stereo.shape[0])
    mono_master = master_stereo.mean(axis=1).astype(np.float32)
    env_master = _compute_onset_envelope(
        mono_master,
        sample_rate=sr,
        hop_samples=hop_samples,
        win_samples=hop_samples * 2,
    )

    if isinstance(derived_paths, Mapping):
        derived_items = list(derived_paths.items())
    else:
        derived_items = [(p.stem, p) for p in derived_paths]

    out_aligned_dir = aligned_dir or (master_path.parent / "aligned")
    out_aligned_dir.mkdir(parents=True, exist_ok=True)
    aligned_master_path = out_aligned_dir / master_path.name
    _write_wav_pcm24(aligned_master_path, master_stereo, sample_rate=sr)

    stems_report: dict[str, dict[str, Any]] = {
        "full_arrangement": {
            "file": master_path.name,
            "aligned_file": aligned_master_path.name,
            "onset_lag_samples": 0,
            "onset_lag_ms": 0.0,
            "onset_correlation": 1.0,
            "phase_locked": True,
            "warning": None,
        }
    }
    aligned_paths: dict[str, Path] = {"full_arrangement": aligned_master_path}
    warnings: list[str] = []
    max_lag_samples = max_lag_hops * hop_samples

    for stem_key, stem_path in derived_items:
        if stem_key == "full_arrangement" or stem_path.resolve() == master_path.resolve():
            continue

        stem_stereo, _sr_s = _read_wav_pcm_float32(stem_path)
        mono_stem = stem_stereo.mean(axis=1).astype(np.float32)
        env_stem = _compute_onset_envelope(
            mono_stem,
            sample_rate=sr,
            hop_samples=hop_samples,
            win_samples=hop_samples * 2,
        )

        coarse_lag_hops, coarse_corr, coarse_lags, coarse_curve = _fft_normalized_xcorr(
            env_master,
            env_stem,
            max_lag_bins=max_lag_hops,
        )
        coarse_lag_samples = coarse_lag_hops * hop_samples

        if coarse_corr >= 0.50:
            lag_samples = _refine_lag_samples_fft(
                mono_master,
                mono_stem,
                coarse_lag_samples,
                coarse_lags,
                coarse_curve,
                hop_samples=hop_samples,
                max_lag_samples=max_lag_samples,
            )
        else:
            lag_samples = coarse_lag_samples

        lag_ms = round(lag_samples * 1000.0 / float(sr), 4)
        corr_rounded = round(float(coarse_corr), 6)
        stem_locked = corr_rounded >= correlation_threshold

        if stem_locked:
            aligned_stereo = _apply_sample_lag_shift(stem_stereo, lag_samples, master_len)
            aligned_stem_path = out_aligned_dir / stem_path.name
            _write_wav_pcm24(aligned_stem_path, aligned_stereo, sample_rate=sr)
            aligned_paths[stem_key] = aligned_stem_path
            warn_msg: str | None = None
            aligned_name: str | None = aligned_stem_path.name
        else:
            aligned_paths[stem_key] = stem_path
            aligned_name = None
            warn_msg = (
                f"Vertical stem {stem_key!r} failed phase-lock check: "
                f"onset_correlation={corr_rounded:.4f} < {correlation_threshold:.2f} "
                f"(lag={lag_ms:+.2f} ms / {lag_samples:+d} samples); "
                "falling back to beat-synced 5.0s equal-power acrossfade."
            )
            logger.warning("%s", warn_msg)
            warnings.append(warn_msg)

        stems_report[stem_key] = {
            "file": stem_path.name,
            "aligned_file": aligned_name,
            "onset_lag_samples": int(lag_samples),
            "onset_lag_ms": lag_ms,
            "onset_correlation": corr_rounded,
            "phase_locked": stem_locked,
            "warning": warn_msg,
        }

    all_phase_locked = all(entry["phase_locked"] for entry in stems_report.values())
    return {
        "phase_locked": all_phase_locked,
        "fallback_used": not all_phase_locked,
        "render_strategy": "vertical_crossfade" if all_phase_locked else "acrossfade_fallback",
        "correlation_threshold": correlation_threshold,
        "hop_samples": hop_samples,
        "hop_ms": round(hop_samples * 1000.0 / float(sr), 4),
        "max_lag_hops": max_lag_hops,
        "max_lag_ms": round(max_lag_hops * hop_samples * 1000.0 / float(sr), 4),
        "stems": stems_report,
        "aligned_paths": aligned_paths,
        "aligned_dir": out_aligned_dir,
        "warnings": warnings,
    }


def _write_vertical_manifest(
    cache_dir: Path,
    stem_paths: Mapping[str, Path],
    alignment: Mapping[str, Any],
    *,
    book_id: str = "default_book",
    interaction_meta: Mapping[str, Mapping[str, Any]] | None = None,
) -> Path:
    """Persist ``vertical_manifest.json`` with stem hashes, interaction IDs & FFT sync stats."""
    stems_meta: dict[str, Any] = {}
    align_stems = alignment.get("stems") or {}
    meta_map = interaction_meta or {}

    for stem_key in VERTICAL_STEM_KEYS:
        p = stem_paths[stem_key]
        spec = VERTICAL_STEM_KIT[stem_key]
        a_info = align_stems.get(stem_key, {})
        i_info = meta_map.get(stem_key, {})
        entry: dict[str, Any] = {
            "file": p.name,
            "aligned_file": a_info.get("aligned_file"),
            "instruments": sorted(spec.instruments),
            "parent_stem": spec.parent_stem,
            "edit_operation": spec.edit_operation,
            "stems_modified_count": 0 if spec.edit_operation == "master" else 1,
            "interaction_id": i_info.get("interaction_id"),
            "interaction_created_at": i_info.get("interaction_created_at"),
            "onset_lag_samples": a_info.get("onset_lag_samples", 0),
            "onset_lag_ms": a_info.get("onset_lag_ms", 0.0),
            "onset_correlation": a_info.get("onset_correlation", 0.0),
            "phase_locked": bool(a_info.get("phase_locked", False)),
            "warning": a_info.get("warning"),
        }
        if p.is_file():
            try:
                sr, ch, dur = _probe_wav_info(p)
                entry.update(
                    {
                        "sha256": schemas.file_sha256(p),
                        "duration_s": round(dur, 6),
                        "sample_rate": sr,
                        "channels": ch,
                    }
                )
            except (OSError, wave.Error, EOFError, ValueError) as exc:
                logger.warning("Skipping corrupt/unreadable vertical stem %s: %s", p, exc)
        stems_meta[stem_key] = entry

    master_id = stems_meta.get("full_arrangement", {}).get("interaction_id")
    manifest = {
        "schema_version": "1.0",
        "music_mode": "vertical_stems",
        "model": LYRIA_MODEL,
        "book_id": book_id,
        "sample_rate": MUSIC_SAMPLE_RATE,
        "channels": MUSIC_CHANNELS,
        "bpm": 80,
        "key": "D minor",
        "master_interaction_id": master_id,
        "correlation_threshold": alignment.get(
            "correlation_threshold", ONSET_CORRELATION_THRESHOLD
        ),
        "hop_samples": alignment.get("hop_samples", ONSET_HOP_SAMPLES),
        "hop_ms": alignment.get("hop_ms", ONSET_HOP_MS),
        "max_lag_hops": alignment.get("max_lag_hops", ONSET_MAX_LAG_HOPS),
        "max_lag_ms": alignment.get("max_lag_ms", ONSET_MAX_LAG_MS),
        "phase_locked": bool(alignment.get("phase_locked", False)),
        "fallback_used": bool(alignment.get("fallback_used", True)),
        "render_strategy": alignment.get("render_strategy", "acrossfade_fallback"),
        "estimated_kit_cost_usd": round(len(VERTICAL_STEM_KEYS) * LYRIA_COST_PER_TRACK_USD, 2),
        "synthid_c2pa": True,
        "warnings": list(alignment.get("warnings") or []),
        "stems": stems_meta,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    return schemas.save_json_atomic(cache_dir / "vertical_manifest.json", manifest)


# ---------------------------------------------------------------------------
# Beat- & Act-Driven Vertical Span Planning & Equal-Power Vertical Renderer
# ---------------------------------------------------------------------------


def _intent_has_tension(pedagogical_intent: str) -> bool:
    tokens = set(_INTENT_TOKEN_RE.findall(pedagogical_intent.lower()))
    return bool(tokens & TENSION_INTENT_KEYWORDS)


def _scene_base_vertical_stem(scene: schemas.StoryboardScene) -> str:
    if scene.music_mood == "none":
        return "none"
    if scene.act == "act6_caveats_misconceptions":
        return "stem_tension"
    if scene.act in ("act4_formalism_reveal", "act5_scale_nuance") or (
        scene.music_mood == "derivation"
    ):
        return "stem_derivation"
    return ACT_TO_VERTICAL_STEM.get(scene.act, "full_arrangement")


def _partition_frames_by_edges(end_times_s: list[float], total_frames: int) -> list[int]:
    """Partition ``total_frames`` across beat end times with exact telescoping sum."""
    if not end_times_s:
        return [total_frames]
    edges: list[int] = [0]
    for end_s in end_times_s[:-1]:
        edge = max(edges[-1], min(total_frames, round(end_s * FPS)))
        edges.append(edge)
    edges.append(total_frames)
    return [edges[i + 1] - edges[i] for i in range(len(end_times_s))]


def _resolve_scene_beat_events(
    workspace: Path,
    scene: schemas.StoryboardScene,
    scene_frames: int,
) -> list[tuple[int, bool, str]]:
    """Return ``[(beat_frames, pause_and_ponder, pedagogical_intent), ...]`` summing to ``scene_frames``."""
    sid = scene.scene_id
    sb_beats_by_id = {b.beat_id: b for b in scene.beats}

    # Load optional audio manifest for pause_and_ponder / beat timing reconciliation
    audio_manifest: schemas.SceneAudioManifest | None = None
    manifest_path = workspace / "03_audio" / f"{sid}_audio_manifest.json"
    if manifest_path.is_file():
        try:
            audio_manifest = schemas.SceneAudioManifest.model_validate_json(
                manifest_path.read_text(encoding="utf-8")
            )
        except (OSError, ValueError, ValidationError) as exc:
            logger.debug("Ignoring unreadable %s_audio_manifest.json for beat cues: %s", sid, exc)
    audio_beats_by_id = {b.beat_id: b for b in audio_manifest.beats} if audio_manifest else {}

    # Priority 1: actual_beat_offsets.json
    offsets_path = workspace / "04_scenes" / sid / "actual_beat_offsets.json"
    if offsets_path.is_file():
        try:
            offs = schemas.ActualBeatOffsets.model_validate_json(
                offsets_path.read_text(encoding="utf-8")
            )
            if offs.beats:
                scale = (
                    (scene_frames / float(FPS)) / offs.actual_total_s
                    if offs.actual_total_s > 0.0
                    else 1.0
                )
                end_times = [b.actual_end_s * scale for b in offs.beats]
                frame_counts = _partition_frames_by_edges(end_times, scene_frames)
                rows: list[tuple[int, bool, str]] = []
                for entry, b_frames in zip(offs.beats, frame_counts, strict=True):
                    if b_frames <= 0:
                        continue
                    sb_b = sb_beats_by_id.get(entry.beat_id)
                    au_b = audio_beats_by_id.get(entry.beat_id)
                    is_ponder = bool(
                        (sb_b and sb_b.audio_track.pause_and_ponder)
                        or (au_b and au_b.pause_and_ponder)
                    )
                    intent = sb_b.pedagogical_intent if sb_b else ""
                    rows.append((b_frames, is_ponder, intent))
                if rows:
                    return rows
        except (OSError, ValueError, ValidationError) as exc:
            logger.debug("Ignoring unreadable actual_beat_offsets.json for %s: %s", sid, exc)

    # Priority 2: <scene_id>_audio_manifest.json
    if audio_manifest is not None and audio_manifest.beats:
        denom_s = audio_manifest.total_scene_duration_s or (
            audio_manifest.total_frames / float(FPS)
        )
        scale = (scene_frames / float(FPS)) / denom_s if denom_s > 0.0 else 1.0
        end_times = [b.timeline_end_s * scale for b in audio_manifest.beats]
        frame_counts = _partition_frames_by_edges(end_times, scene_frames)
        rows = []
        for au_b, b_frames in zip(audio_manifest.beats, frame_counts, strict=True):
            if b_frames <= 0:
                continue
            sb_b = sb_beats_by_id.get(au_b.beat_id)
            is_ponder = bool(au_b.pause_and_ponder or (sb_b and sb_b.audio_track.pause_and_ponder))
            intent = sb_b.pedagogical_intent if sb_b else ""
            rows.append((b_frames, is_ponder, intent))
        if rows:
            return rows

    # Priority 3: storyboard beat durations normalized to scene_frames
    weights = [
        max(0.05, b.audio_track.estimated_speech_sec + b.audio_track.visual_hold_s)
        for b in scene.beats
    ]
    total_w = sum(weights)
    scene_dur_s = scene_frames / float(FPS)
    cum = 0.0
    end_times = []
    for w in weights:
        cum += w
        end_times.append((cum / total_w) * scene_dur_s)
    frame_counts = _partition_frames_by_edges(end_times, scene_frames)
    rows = []
    for sb_b, b_frames in zip(scene.beats, frame_counts, strict=True):
        if b_frames <= 0:
            continue
        rows.append((b_frames, bool(sb_b.audio_track.pause_and_ponder), sb_b.pedagogical_intent))
    return rows or [(scene_frames, False, "")]


def resolve_vertical_spans(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
) -> list[VerticalSpan]:
    """Resolve beat- & act-aligned vertical stem spans summing to exact total frames."""
    scene_rows = resolve_scene_frames_and_moods(workspace, storyboard)
    raw_spans: list[VerticalSpan] = []

    for scene, (_sid, scene_frames, _legacy_mood) in zip(
        storyboard.scenes, scene_rows, strict=True
    ):
        base_stem = _scene_base_vertical_stem(scene)
        if base_stem == "none":
            raw_spans.append(VerticalSpan(stem="none", frames=scene_frames, trigger="mood"))
            continue

        beat_events = _resolve_scene_beat_events(workspace, scene, scene_frames)
        for b_frames, is_ponder, intent in beat_events:
            if is_ponder:
                raw_spans.append(
                    VerticalSpan(stem="stem_pause_bed", frames=b_frames, trigger="pause_and_ponder")
                )
            elif base_stem != "stem_tension" and _intent_has_tension(intent):
                raw_spans.append(
                    VerticalSpan(stem="stem_tension", frames=b_frames, trigger="tension")
                )
            else:
                raw_spans.append(VerticalSpan(stem=base_stem, frames=b_frames, trigger="act"))

    merged: list[VerticalSpan] = []
    for span in raw_spans:
        if merged and merged[-1].stem == span.stem:
            prev = merged[-1]
            keep_trigger = prev.trigger if prev.trigger != "act" else span.trigger
            merged[-1] = VerticalSpan(
                stem=span.stem,
                frames=prev.frames + span.frames,
                trigger=keep_trigger,
            )
        else:
            merged.append(span)
    return merged


def _sample_synced_loop_chunk(
    arr: np.ndarray,
    start_idx: int,
    length: int,
    base_len: int,
    loop_fade: int,
) -> np.ndarray:
    """Read ``[start_idx, start_idx + length)`` from a phase-locked looped stem.

    All 4 vertical stems share identical ``base_len`` and ``loop_fade`` so loop
    crossfades occur on the exact same sample indices across every stem.
    """
    if length <= 0:
        return np.zeros((0, arr.shape[1]), dtype=np.float32)

    end_idx = start_idx + length
    if end_idx <= base_len:
        return arr[start_idx:end_idx].copy()

    out = np.zeros((length, arr.shape[1]), dtype=np.float32)
    step = base_len - loop_fade
    if step <= 0:
        idx = np.arange(start_idx, end_idx, dtype=np.int64) % base_len
        return arr[idx]

    k_start = max(0, (start_idx - base_len) // step)
    k_end = (end_idx - 1) // step

    for k in range(k_start, k_end + 1):
        copy_start = k * step
        copy_end = copy_start + base_len
        ov_start = max(start_idx, copy_start)
        ov_end = min(end_idx, copy_end)
        if ov_start >= ov_end:
            continue

        loc_start = ov_start - copy_start
        loc_end = ov_end - copy_start
        seg = arr[loc_start:loc_end].copy()

        if loop_fade > 0:
            # Equal-power sin fade-in on leading overlap for copies k > 0
            if k > 0 and loc_start < loop_fade:
                fi_end = min(loc_end, loop_fade)
                u = np.arange(loc_start, fi_end, dtype=np.float32) / float(loop_fade)
                seg[: fi_end - loc_start] *= np.sin(0.5 * np.pi * u)[:, None]

            # Equal-power cos fade-out on trailing overlap [step, base_len)
            if loc_end > step:
                fo_start = max(loc_start, step)
                u = (np.arange(fo_start, loc_end, dtype=np.float32) - float(step)) / float(
                    loop_fade
                )
                seg[fo_start - loc_start :] *= np.cos(0.5 * np.pi * u)[:, None]

        out[ov_start - start_idx : ov_end - start_idx] += seg

    return out


def render_vertical_music_bed(
    spans: list[VerticalSpan],
    aligned_stem_paths: Mapping[str, Path],
    output_path: Path,
    *,
    crossfade_s: float | None = None,
) -> tuple[int, list[float]]:
    """Render time-aligned equal-power (cos/sin) vertical stem transitions to 24-bit WAV.

    All 4 stems advance on the exact same master clock, transitioning over
    ``0.5-1.5s`` equal-power ``cos(pi/2 * u)`` / ``sin(pi/2 * u)`` curves into
    exact ``total_frames * 1600`` samples (48 kHz stereo ``pcm_s24le``).
    """
    if not spans:
        raise ValueError("Cannot render vertical music bed from zero spans.")

    total_frames = sum(s.frames for s in spans)
    total_samples = total_frames * SAMPLES_PER_FRAME
    total_duration_s = total_samples / float(MUSIC_SAMPLE_RATE)

    needed_stems = sorted({s.stem for s in spans if s.stem != "none"})
    loaded_stems: dict[str, np.ndarray] = {}
    for key in needed_stems:
        p = aligned_stem_paths.get(key)
        if p is None or not p.is_file():
            raise FileNotFoundError(f"Missing aligned vertical stem for {key!r}: {p}")
        stereo, _sr = _read_wav_pcm_float32(p)
        if stereo.shape[0] <= 0:
            raise ValueError(f"Aligned vertical stem {key!r} has zero samples: {p}")
        loaded_stems[key] = stereo

    base_len = min((arr.shape[0] for arr in loaded_stems.values()), default=total_samples)
    loop_fade = (
        min(round(4.0 * MUSIC_SAMPLE_RATE), base_len // 4)
        if base_len >= int(0.4 * MUSIC_SAMPLE_RATE)
        else 0
    )

    # Compute non-overlapping vertical crossfade durations (0.5-1.5s, clamped on short spans)
    xf_durations_s: list[float] = []
    xf_samples: list[int] = []
    for i in range(len(spans) - 1):
        left = spans[i]
        right = spans[i + 1]
        if crossfade_s is not None:
            target_d = max(VERTICAL_CROSSFADE_MIN_S, min(VERTICAL_CROSSFADE_MAX_S, crossfade_s))
        elif (
            left.stem == "stem_pause_bed"
            or right.stem == "stem_pause_bed"
            or left.trigger in ("pause_and_ponder", "tension")
            or right.trigger in ("pause_and_ponder", "tension")
        ):
            target_d = VERTICAL_CROSSFADE_BEAT_S
        else:
            target_d = VERTICAL_CROSSFADE_ACT_S

        # Clamp strictly <= 45% of shorter adjacent span so crossfades never overlap.
        max_safe_d = min(left.duration_s, right.duration_s) * 0.45
        eff_d = min(target_d, max_safe_d)
        raw_samp = round(eff_d * MUSIC_SAMPLE_RATE)
        even_samp = (raw_samp // 2) * 2
        xf_samples.append(even_samp)
        xf_durations_s.append(round(even_samp / float(MUSIC_SAMPLE_RATE), 4))

    span_starts: list[int] = []
    span_ends: list[int] = []
    cursor = 0
    for s in spans:
        span_starts.append(cursor)
        cursor += s.frames * SAMPLES_PER_FRAME
        span_ends.append(cursor)

    fade_in_samples = round(min(1.5, total_duration_s * 0.2) * MUSIC_SAMPLE_RATE)
    fade_out_samples = round(min(3.0, total_duration_s * 0.3) * MUSIC_SAMPLE_RATE)
    fade_out_start = max(0, total_samples - fade_out_samples)

    def _get_stem_chunk(stem_key: str, s0: int, s1: int) -> np.ndarray:
        if stem_key == "none":
            return np.zeros((s1 - s0, MUSIC_CHANNELS), dtype=np.float32)
        return _sample_synced_loop_chunk(loaded_stems[stem_key], s0, s1 - s0, base_len, loop_fade)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = output_path.with_name(f"{output_path.name}.tmp.{os.getpid()}.{time.time_ns()}.wav")

    try:
        with tmp_out.open("wb") as fh:
            with wave.open(fh, "wb") as wf:
                wf.setnchannels(MUSIC_CHANNELS)
                wf.setsampwidth(3)
                wf.setframerate(MUSIC_SAMPLE_RATE)

                for c0 in range(0, total_samples, VERTICAL_RENDER_CHUNK_SAMPLES):
                    c1 = min(total_samples, c0 + VERTICAL_RENDER_CHUNK_SAMPLES)
                    chunk = np.zeros((c1 - c0, MUSIC_CHANNELS), dtype=np.float32)

                    # 1. Steady-state interior of each span
                    for idx, span in enumerate(spans):
                        left_half = xf_samples[idx - 1] // 2 if idx > 0 else 0
                        right_half = xf_samples[idx] // 2 if idx < len(spans) - 1 else 0
                        st_start = span_starts[idx] + left_half
                        st_end = span_ends[idx] - right_half
                        ov0 = max(c0, st_start)
                        ov1 = min(c1, st_end)
                        if ov0 < ov1:
                            chunk[ov0 - c0 : ov1 - c0] = _get_stem_chunk(span.stem, ov0, ov1)

                    # 2. Equal-power (cos/sin) vertical crossfade windows centered on boundaries
                    for idx, xf_len in enumerate(xf_samples):
                        if xf_len <= 0:
                            continue
                        half = xf_len // 2
                        boundary = span_ends[idx]
                        xf_start = boundary - half
                        xf_end = boundary + half
                        ov0 = max(c0, xf_start)
                        ov1 = min(c1, xf_end)
                        if ov0 >= ov1:
                            continue

                        u = (np.arange(ov0, ov1, dtype=np.float32) - float(xf_start)) / float(
                            xf_len
                        )
                        w_left = np.cos(0.5 * np.pi * u)[:, None]
                        w_right = np.sin(0.5 * np.pi * u)[:, None]
                        left_sig = _get_stem_chunk(spans[idx].stem, ov0, ov1)
                        right_sig = _get_stem_chunk(spans[idx + 1].stem, ov0, ov1)
                        chunk[ov0 - c0 : ov1 - c0] = w_left * left_sig + w_right * right_sig

                    # 3. Global equal-power fade-in and fade-out
                    if fade_in_samples > 0 and c0 < fade_in_samples:
                        fi1 = min(c1, fade_in_samples)
                        u = np.arange(c0, fi1, dtype=np.float32) / float(fade_in_samples)
                        chunk[: fi1 - c0] *= np.sin(0.5 * np.pi * u)[:, None]

                    if fade_out_samples > 0 and c1 > fade_out_start:
                        fo0 = max(c0, fade_out_start)
                        u = (np.arange(fo0, c1, dtype=np.float32) - float(fade_out_start)) / float(
                            fade_out_samples
                        )
                        chunk[fo0 - c0 :] *= np.cos(0.5 * np.pi * u)[:, None]

                    wf.writeframes(_encode_float32_to_pcm24_bytes(chunk))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_out, output_path)
    except BaseException:
        tmp_out.unlink(missing_ok=True)
        raise

    return total_samples, xf_durations_s


# ---------------------------------------------------------------------------
# Project Manifest Telemetry Update
# ---------------------------------------------------------------------------


def _update_project_music_state(
    workspace: Path,
    *,
    music_enabled: bool,
    newly_generated_tracks: int,
    music_mode: str | None = None,
) -> None:
    proj_path = workspace / "project.json"
    if not proj_path.is_file():
        return
    try:
        proj = schemas.load_project_manifest(proj_path)
    except (OSError, ValueError, ValidationError) as exc:
        # Forward-compat: if project.json carries config.music_mode before schemas.py adds it
        try:
            raw = json.loads(proj_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("Skipping project.json update: %s", exc)
            return
        if not isinstance(raw, dict) or not isinstance(raw.get("config"), dict):
            logger.warning("Skipping project.json update: %s", exc)
            return
        raw["config"]["music_enabled"] = music_enabled
        if music_mode is not None:
            raw["config"]["music_mode"] = music_mode
        if newly_generated_tracks > 0:
            telem = raw.setdefault("telemetry", {})
            telem["music_tracks_generated"] = (
                int(telem.get("music_tracks_generated", 0)) + newly_generated_tracks
            )
            telem["estimated_api_cost_usd"] = round(
                float(telem.get("estimated_api_cost_usd", 0.0))
                + newly_generated_tracks * LYRIA_COST_PER_TRACK_USD,
                6,
            )
        raw["updated_at"] = datetime.now(UTC).isoformat()
        schemas.save_json_atomic(proj_path, raw)
        return

    proj.config.music_enabled = music_enabled
    if music_mode is not None and hasattr(proj.config, "music_mode"):
        proj.config.music_mode = music_mode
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
            "Stage 3b: Generate-once cached Gemini lyria-4 mood stems or phase-locked "
            "vertical stems & equal-power music bed stitching."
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
        "--music-mode",
        "--mode",
        dest="music_mode",
        choices=("legacy_crossfade", "vertical_stems", "legacy", "vertical"),
        default=None,
        help=(
            "Music pipeline mode: 'legacy_crossfade' (default, 4 mood stems + 5s acrossfade) "
            "or 'vertical_stems' (phase-locked 1-stem-per-turn vertical stem kit + FFT sync)."
        ),
    )
    parser.add_argument(
        "--book-dir",
        type=Path,
        default=None,
        help="Optional book root directory for <BOOK_DIR>/music_vertical/ vertical stem caching.",
    )
    parser.add_argument(
        "--vertical-cache-dir",
        type=Path,
        default=None,
        help="Optional explicit cache directory for vertical stems & vertical_manifest.json.",
    )
    parser.add_argument(
        "--no-music",
        action="store_true",
        help="Disable background music cleanly (skip lyria-4 and omit music_bed_48k.wav).",
    )
    parser.add_argument(
        "--force-regenerate",
        action="store_true",
        help="Regenerate all 4 cached lyria-4 stems.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect cache and plan spans without API calls or audio writes.",
    )
    parser.add_argument(
        "--theme-mood-hint",
        choices=schemas.VALID_THEME_IDS,
        default=None,
        help=(
            "Optional V6 theme timbre cue appended only during fresh stem creation "
            "(omitted by default so existing D-minor stems reuse at $0.00 across all 3 themes)."
        ),
    )
    return parser


def _can_reuse_vertical_alignment(
    cache_dir: Path,
    stem_paths: Mapping[str, Path],
    manifest: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Return reconstructed alignment dict when existing manifest matches all current stems."""
    if not isinstance(manifest, dict):
        return None
    stems_meta = manifest.get("stems")
    if not isinstance(stems_meta, dict):
        return None

    aligned_dir = cache_dir / "aligned"
    aligned_paths: dict[str, Path] = {}
    stems_report: dict[str, dict[str, Any]] = {}
    for key in VERTICAL_STEM_KEYS:
        entry = stems_meta.get(key)
        p = stem_paths[key]
        if not isinstance(entry, dict) or not p.is_file():
            return None
        if entry.get("sha256") != schemas.file_sha256(p):
            return None
        if "onset_correlation" not in entry or "onset_lag_samples" not in entry:
            return None
        if bool(entry.get("phase_locked")):
            aligned_name = entry.get("aligned_file")
            if not isinstance(aligned_name, str) or not (aligned_dir / aligned_name).is_file():
                return None
            aligned_paths[key] = aligned_dir / aligned_name
        else:
            aligned_paths[key] = p
        stems_report[key] = {
            "file": p.name,
            "aligned_file": entry.get("aligned_file"),
            "onset_lag_samples": int(entry["onset_lag_samples"]),
            "onset_lag_ms": float(entry.get("onset_lag_ms", 0.0)),
            "onset_correlation": float(entry["onset_correlation"]),
            "phase_locked": bool(entry.get("phase_locked", False)),
            "warning": entry.get("warning"),
        }

    phase_locked = bool(manifest.get("phase_locked", False))
    return {
        "phase_locked": phase_locked,
        "fallback_used": not phase_locked,
        "render_strategy": "vertical_crossfade" if phase_locked else "acrossfade_fallback",
        "correlation_threshold": float(
            manifest.get("correlation_threshold", ONSET_CORRELATION_THRESHOLD)
        ),
        "hop_samples": int(manifest.get("hop_samples", ONSET_HOP_SAMPLES)),
        "hop_ms": float(manifest.get("hop_ms", ONSET_HOP_MS)),
        "max_lag_hops": int(manifest.get("max_lag_hops", ONSET_MAX_LAG_HOPS)),
        "max_lag_ms": float(manifest.get("max_lag_ms", ONSET_MAX_LAG_MS)),
        "stems": stems_report,
        "aligned_paths": aligned_paths,
        "aligned_dir": aligned_dir,
        "warnings": list(manifest.get("warnings") or []),
    }


def _run_vertical_stems_pipeline(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
    out_bed: Path,
    args: argparse.Namespace,
    *,
    client: Any | None = None,
) -> int:
    spans = resolve_vertical_spans(workspace, storyboard)
    needed_stems = {s.stem for s in spans if s.stem != "none"}
    cache_dir = (
        args.vertical_cache_dir.resolve()
        if args.vertical_cache_dir is not None
        else resolve_vertical_music_cache_dir(
            workspace,
            book_id=storyboard.book_id,
            book_dir=args.book_dir,
        )
    )

    stem_paths: dict[str, Path] = {}
    generated_count = 0
    interaction_meta: dict[str, dict[str, Any]] = {}
    if needed_stems or args.force_regenerate:
        stem_paths, generated_count, interaction_meta = ensure_cached_vertical_lyria_stems(
            cache_dir,
            book_id=storyboard.book_id,
            force_regenerate=args.force_regenerate,
            dry_run=args.dry_run,
            client=client,
            theme_mood_hint=getattr(args, "theme_mood_hint", None),
        )

    if args.dry_run:
        print(
            json.dumps(
                {
                    "status": "ok",
                    "dry_run": True,
                    "music_mode": "vertical_stems",
                    "cache_dir": str(cache_dir),
                    "spans": [
                        {"stem": s.stem, "frames": s.frames, "trigger": s.trigger} for s in spans
                    ],
                },
                indent=2,
            )
        )
        return EXIT_OK

    manifest_path: Path | None = None
    phase_locked = True
    fallback_used = False
    render_strategy = "vertical_crossfade"
    warnings: list[str] = []

    if not needed_stems:
        total_samples, crossfades = render_vertical_music_bed(spans, {}, out_bed)
    else:
        existing_manifest = (
            None
            if (args.force_regenerate or generated_count > 0)
            else _load_vertical_manifest_safe(cache_dir)
        )
        alignment = _can_reuse_vertical_alignment(cache_dir, stem_paths, existing_manifest)
        if alignment is None:
            derived = {k: stem_paths[k] for k in VERTICAL_STEM_KEYS if k != "full_arrangement"}
            alignment = verify_and_align_vertical_stems(
                stem_paths["full_arrangement"],
                derived,
                aligned_dir=cache_dir / "aligned",
            )
            manifest_path = _write_vertical_manifest(
                cache_dir,
                stem_paths,
                alignment,
                book_id=storyboard.book_id,
                interaction_meta=interaction_meta,
            )
        else:
            manifest_path = cache_dir / "vertical_manifest.json"

        phase_locked = bool(alignment["phase_locked"])
        fallback_used = bool(alignment["fallback_used"])
        render_strategy = str(alignment["render_strategy"])
        warnings = list(alignment["warnings"])

        if phase_locked:
            total_samples, crossfades = render_vertical_music_bed(
                spans,
                alignment["aligned_paths"],
                out_bed,
            )
        else:
            fallback_spans = [MoodSpan(mood=s.stem, frames=s.frames) for s in spans]
            total_samples, crossfades = build_music_bed_filter_and_stitch(
                fallback_spans,
                stem_paths,
                out_bed,
            )

    _update_project_music_state(
        workspace,
        music_enabled=True,
        newly_generated_tracks=generated_count,
        music_mode="vertical_stems",
    )
    print(
        json.dumps(
            {
                "status": "ok",
                "music_enabled": True,
                "music_mode": "vertical_stems",
                "cache_dir": str(cache_dir),
                "vertical_manifest": str(manifest_path) if manifest_path is not None else None,
                "phase_locked": phase_locked,
                "fallback_used": fallback_used,
                "render_strategy": render_strategy,
                "warnings": warnings,
                "output": str(out_bed),
                "total_samples": total_samples,
                "total_duration_s": round(total_samples / float(MUSIC_SAMPLE_RATE), 6),
                "crossfades_s": crossfades,
                "lyria_tracks_generated": generated_count,
                "estimated_cost_usd": round(generated_count * LYRIA_COST_PER_TRACK_USD, 6),
            },
            indent=2,
        )
    )
    return EXIT_OK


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
        music_mode = resolve_music_mode(workspace, args.music_mode)
        if music_mode == "vertical_stems":
            return _run_vertical_stems_pipeline(
                workspace,
                storyboard,
                out_bed,
                args,
                client=client,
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
                theme_mood_hint=getattr(args, "theme_mood_hint", None),
            )

        if args.dry_run:
            print(
                json.dumps(
                    {
                        "status": "ok",
                        "dry_run": True,
                        "music_mode": "legacy_crossfade",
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
            music_mode="legacy_crossfade",
        )
        print(
            json.dumps(
                {
                    "status": "ok",
                    "music_enabled": True,
                    "music_mode": "legacy_crossfade",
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
