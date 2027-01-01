"""Stage 6: Overrun-reconciled, sample-exact FFmpeg audio mastering & lossless MP4 assembly.

Implements the locked v1 mastering and muxing pipeline for ``chapter-to-lecture``:
  - Stage 0: Reconciles optional ``04_scenes/<scene_id>/actual_beat_offsets.json``
    and anchors global scene offsets strictly in integer frames
    (``48000 / 30 = 1600`` samples/frame in final; ``48000 / 15 = 3200`` in draft).
  - Stage 1: Builds per-scene frame-locked voice stems (clamped ``±4 dB`` RMS
    pre-matching, 15 ms ``qsin`` micro-fades, 48 kHz stereo ``soxr`` upsampling
    with ``swr`` fallback, sample-exact ``adelay=<start_frame*spf>S:all=1``) and
    losslessly concatenates ``03_audio/voice_master_48k.wav``.
  - Stage 2: Applies 80 Hz HPF + light vocal compression, optional music bus
    conditioning (60 Hz HPF, 12 kHz LPF, ``-3 dB`` vocal-pocket EQ @ 2.5 kHz,
    ``-14 dB`` trim, slow-release ``sidechaincompress`` ``attack=150:release=1000``),
    optional deterministic D-minor studio micro-SFX bus (``sfx_events.json``
    NumPy pre-mix -> ``03_audio/sfx_bus_48k.wav``), and upgraded D5+A5 Pause &
    Ponder diegetic chime.
  - Stage 3: Mandatory two-pass linear ``loudnorm``
    (``I=-14:TP=-1.0:LRA=11:linear=true``) into ``03_audio/master_audio.m4a``.
  - Stage 4: Generates clean ``05_output/captions.{srt,vtt}`` strictly from
    ``caption_text`` / ``caption_words[]`` (``<=42`` chars/line, ``<=2`` lines,
    never straddling scene cuts or visual holds) and GOP-aligned
    ``05_output/chapters.ffmetadata``.
  - Stage 5: Runs ``ffprobe`` stream parity check, performs single-command lossless
    ``-c:v copy`` concat & mux (``-c:s mov_text -map_chapters 2 -movflags +faststart``)
    into ``05_output/lecture_final.mp4`` (or ``lecture_draft.mp4``), validates the
    muxed output, writes ``05_output/assembly_report.json``, and atomically updates
    ``project.json``.
"""

from __future__ import annotations

import argparse
import array
import json
import logging
import math
import os
import re
import statistics
import subprocess
import sys
import threading
import time
import unicodedata
import wave
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import ctl_tokens
import schemas

logger = logging.getLogger("chapter_to_lecture.assemble")

EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
EXIT_VALIDATION_ERROR = 2

MASTER_SAMPLE_RATE = 48_000
MASTER_CHANNELS = 2
MINOR_OVERRUN_TOTAL_S = 2.0
MINOR_OVERRUN_BEAT_S = 1.5
CAPTION_MAX_LINE_LEN = 42
CAPTION_CJK_MAX_LINE_LEN = 20
CAPTION_KO_MAX_LINE_LEN = 24
CAPTION_MAX_LINES = 2
CAPTION_GAP_SPLIT_S = 0.70
CAPTION_MAX_DURATION_S = 5.0
CAPTION_MIN_DURATION_S = 0.80
CAPTION_LATIN_CLAUSE_PUNCT = ".?!;:,—"
CAPTION_CJK_CLAUSE_PUNCT = "。？！、；：…—.?!;:,—"
CAPTION_CJK_KINSOKU_LINE_START = "。、？！）」』】・"

# Opt-in --youtube-endscreen coda geometry & stream-parity constants (matches render_scene.QUALITY_PROFILES)
ENDSCREEN_MIN_DURATION_S = 10.0
ENDSCREEN_MAX_DURATION_S = 20.0
ENDSCREEN_DEFAULT_DURATION_S = 15.0
ENDSCREEN_MUSIC_SWELL_DB = 2.0
ENDSCREEN_MUSIC_FADE_OUT_S = 2.5
ENDSCREEN_CROSSFADE_S = 2.5
ENDSCREEN_SAFE_DOCKS_1080P: dict[str, Any] = {
    "header": {"x0": 96, "y0": 96, "x1": 820, "y1": 250},
    "video_card_dock": {"x0": 112, "y0": 390, "x1": 752, "y1": 750, "width": 640, "height": 360},
    "video_card_margin_max": {"width": 862, "height": 485},
    "subscribe_dock": {
        "x0": 1312,
        "y0": 422,
        "x1": 1608,
        "y1": 718,
        "cx": 1460,
        "cy": 570,
        "diameter": 296,
    },
    "bottom_player_bar": {"y0": 940, "y1": 1080},
}
_ENDSCREEN_QUALITY_PROFILES: dict[str, dict[str, Any]] = {
    "draft": {
        "width": 854,
        "height": 480,
        "fps": 15,
        "ffmpeg_crf": 23,
        "ffmpeg_preset": "veryfast",
        "level": "3.1",
        "gop": 30,
        "timescale": 15000,
    },
    "final": {
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "ffmpeg_crf": 18,
        "ffmpeg_preset": "medium",
        "level": "4.1",
        "gop": 60,
        "timescale": 30000,
    },
}

# V4 Tier 1 D-minor micro-SFX bus safety limits & per-cue mix calibration
SFX_REFRACTORY_MS = 450
SFX_REFRACTORY_SAMPLES = round(MASTER_SAMPLE_RATE * SFX_REFRACTORY_MS / 1000.0)  # 21_600
SFX_HIGH_PRIORITY_REPLACE_SAMPLES = round(MASTER_SAMPLE_RATE * 0.100)  # 4_800 (100 ms)
SFX_MAX_EVENTS_PER_MIN = 12
SFX_DENSITY_WINDOW_SAMPLES = 60 * MASTER_SAMPLE_RATE  # 2_880_000 (60 s)
SFX_PONDER_DEDUPE_WINDOW_SAMPLES = MASTER_SAMPLE_RATE  # 48_000 (1.0 s)
SFX_BASE_GAIN_DB = -20.0

SFX_DEFAULT_GAIN_DB: dict[str, float] = {
    "whoosh_in": -22.0,
    "whoosh_out": -23.0,
    "tick_soft": -23.0,
    "pop_reveal": -22.0,
    "bloom_formula": -19.0,
    "chime_ponder": -20.0,
    "thud_alert": -19.0,
    "lock_click": -22.0,
}

SFX_CUE_PRIORITY: dict[str, int] = {
    "bloom_formula": 1,
    "chime_ponder": 1,
    "thud_alert": 1,
    "whoosh_in": 2,
    "whoosh_out": 2,
    "tick_soft": 3,
    "pop_reveal": 3,
    "lock_click": 3,
}


class StrictTimingError(RuntimeError):
    """Raised when ``--strict-timing`` rejects severe overruns or frame mismatches."""


class AssemblyInputError(FileNotFoundError):
    """Raised when required scene clips or audio manifests are missing."""


# ---------------------------------------------------------------------------
# Reconciled Timeline Data Structures
# ---------------------------------------------------------------------------


@dataclass
class VideoStreamProbe:
    path: Path
    codec_name: str
    profile: str
    pix_fmt: str
    width: int
    height: int
    r_frame_rate: str
    fps: float
    time_base: str
    color_primaries: str
    nb_frames: int
    duration_s: float
    has_audio: bool


@dataclass
class ReconciledBeat:
    beat_id: str
    tts_chunk_id: str
    audio_file: str
    style_cue: str
    chunk_audio_start_s: float
    chunk_audio_end_s: float
    chunk_rms_dbfs: float | None
    planned_timeline_start_s: float
    planned_timeline_end_s: float
    effective_timeline_start_s: float
    effective_timeline_end_s: float
    effective_speech_start_s: float
    effective_speech_end_s: float
    visual_hold_s: float
    pause_and_ponder: bool
    overrun_s: float
    delta_s: float
    spoken_text: str
    caption_text: str
    cues: dict[str, float]
    words: list[schemas.WordTiming]
    caption_words: list[schemas.CaptionWordTiming]
    cue_misses: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ReconciledScene:
    scene: schemas.StoryboardScene
    audio_manifest: schemas.SceneAudioManifest
    video_probe: VideoStreamProbe
    render_meta: schemas.RenderMeta | None
    has_overrun: bool
    total_overrun_s: float
    max_overrun_s: float
    scene_frames: int
    global_start_frame: int
    global_end_frame: int
    fps: int
    beats: list[ReconciledBeat]

    @property
    def global_start_s(self) -> float:
        return self.global_start_frame / float(self.fps)

    @property
    def global_end_s(self) -> float:
        return self.global_end_frame / float(self.fps)


@dataclass
class ReconciledTimeline:
    quality: Literal["final", "draft"]
    fps: int
    samples_per_frame: int
    total_frames: int
    scenes: list[ReconciledScene]
    warnings: list[str] = field(default_factory=list)
    overrun_audit: list[dict[str, Any]] = field(default_factory=list)

    @property
    def total_samples(self) -> int:
        return self.total_frames * self.samples_per_frame

    @property
    def total_duration_s(self) -> float:
        return self.total_frames / float(self.fps)


@dataclass(frozen=True)
class VoicePlacement:
    audio_path: Path
    trim_start_s: float
    trim_end_s: float
    gain_db: float
    start_frame: int
    delay_samples: int
    beat_ids: tuple[str, ...]


@dataclass(frozen=True)
class CaptionCue:
    index: int
    start_s: float
    end_s: float
    lines: tuple[str, ...]


@dataclass(frozen=True)
class ChapterMarker:
    title: str
    start_frame: int
    end_frame: int
    start_ms: int
    end_ms: int


# ---------------------------------------------------------------------------
# FFmpeg / FFprobe Utilities
# ---------------------------------------------------------------------------


def _run_cmd(cmd: list[str], *, capture_stderr: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        capture_output=capture_stderr,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        stderr_tail = (proc.stderr or "").strip()[-2000:]
        raise RuntimeError(
            f"Command failed (exit {proc.returncode}): {' '.join(cmd[:8])} ...\n{stderr_tail}"
        )
    return proc


def detect_soxr_support() -> bool:
    """Check whether installed FFmpeg supports ``aresample=resampler=soxr`` at runtime."""
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=24000:cl=mono",
                "-t",
                "0.01",
                "-af",
                "aresample=48000:resampler=soxr",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode == 0
    except OSError:
        return False


def _parse_fraction(frac: str) -> float:
    if "/" in frac:
        num, den = frac.split("/", 1)
        d = float(den)
        return float(num) / d if d != 0 else 0.0
    return float(frac)


def probe_video_clip(path: Path, expected_fps: int) -> VideoStreamProbe:
    """Probe a rendered scene clip via ``ffprobe``."""
    if not path.is_file():
        raise AssemblyInputError(f"Rendered scene video not found: {path}")

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        "-count_packets",
        str(path),
    ]
    proc = _run_cmd(cmd)
    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if v_stream is None:
        raise RuntimeError(f"No video stream found in {path}")
    has_audio = any(s.get("codec_type") == "audio" for s in streams)

    r_fps_str = str(v_stream.get("r_frame_rate") or f"{expected_fps}/1")
    fps_val = _parse_fraction(r_fps_str)
    duration_s = float(
        v_stream.get("duration") or (data.get("format") or {}).get("duration") or 0.0
    )

    nb_frames_raw = v_stream.get("nb_frames")
    if nb_frames_raw and str(nb_frames_raw).isdigit():
        nb_frames = int(nb_frames_raw)
    else:
        nb_pkt = v_stream.get("nb_read_packets")
        if nb_pkt and str(nb_pkt).isdigit():
            nb_frames = int(nb_pkt)
        else:
            nb_frames = max(1, round(duration_s * (fps_val or expected_fps)))

    return VideoStreamProbe(
        path=path,
        codec_name=str(v_stream.get("codec_name") or ""),
        profile=str(v_stream.get("profile") or ""),
        pix_fmt=str(v_stream.get("pix_fmt") or ""),
        width=int(v_stream.get("width") or 0),
        height=int(v_stream.get("height") or 0),
        r_frame_rate=r_fps_str,
        fps=fps_val,
        time_base=str(v_stream.get("time_base") or ""),
        color_primaries=str(v_stream.get("color_primaries") or ""),
        nb_frames=nb_frames,
        duration_s=duration_s,
        has_audio=has_audio,
    )


def _wav_duration_s(wav_path: Path) -> float:
    """Return WAV duration in seconds by reading only the RIFF/WAVE header."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nframes = wf.getnframes()
    return nframes / float(sr) if sr > 0 else 0.0


def _wav_duration_and_rms_dbfs(wav_path: Path) -> tuple[float, float]:
    """Compute WAV duration and active RMS dBFS directly from a PCM WAV file."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nframes = wf.getnframes()
        sw = wf.getsampwidth()
        nch = wf.getnchannels()
        raw = wf.readframes(nframes)
    dur_s = nframes / float(sr) if sr > 0 else 0.0
    if nframes == 0 or sw != 2:
        return dur_s, -20.0
    samples = array.array("h")
    samples.frombytes(raw[: nframes * nch * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    active_thresh = 32768.0 * (10.0 ** (-42.0 / 20.0))
    sq_sum = 0.0
    count = 0
    for s in samples:
        if abs(s) >= active_thresh:
            sq_sum += float(s) * float(s)
            count += 1
    if count == 0:
        sq_sum = sum(float(s) * float(s) for s in samples)
        count = max(1, len(samples))
    rms = math.sqrt(sq_sum / count)
    rms_dbfs = 20.0 * math.log10(rms / 32768.0) if rms > 0 else -120.0
    return dur_s, rms_dbfs


def _resolve_chunk_rms_dbfs(workspace: Path, beat: ReconciledBeat) -> float:
    if beat.chunk_rms_dbfs is not None:
        return beat.chunk_rms_dbfs
    wav_path = workspace / beat.audio_file
    qa_path = wav_path.with_suffix(".qa.json")
    if qa_path.is_file():
        try:
            qa = json.loads(qa_path.read_text(encoding="utf-8"))
            if "rms_dbfs" in qa:
                return float(qa["rms_dbfs"])
            metrics = qa.get("metrics") or {}
            if "rms_dbfs" in metrics:
                return float(metrics["rms_dbfs"])
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            logger.debug("Ignoring unreadable chunk QA sidecar %s: %s", qa_path, exc)
    if wav_path.is_file():
        _dur, rms_dbfs = _wav_duration_and_rms_dbfs(wav_path)
        return rms_dbfs
    return -20.0


# ---------------------------------------------------------------------------
# Stage 0: Overrun Reconciliation & Integer-Frame Global Timeline
# ---------------------------------------------------------------------------


def build_reconciled_timeline(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
    *,
    quality: Literal["final", "draft"] = "final",
    strict_timing: bool = False,
) -> ReconciledTimeline:
    """Build the authoritative integer-frame ``ReconciledTimeline`` across all scenes."""
    fps = 30 if quality == "final" else 15
    samples_per_frame = MASTER_SAMPLE_RATE // fps  # 1600 (30fps) or 3200 (15fps)
    expected_tier = "final_1080p30" if quality == "final" else "draft_480p15"
    clip_name = f"{expected_tier}.mp4"

    scenes_out: list[ReconciledScene] = []
    warnings: list[str] = []
    overrun_audit: list[dict[str, Any]] = []
    cumulative_frames = 0

    for sb_scene in storyboard.scenes:
        sid = sb_scene.scene_id
        manifest_path = workspace / "03_audio" / f"{sid}_audio_manifest.json"
        if not manifest_path.is_file():
            raise AssemblyInputError(f"Scene audio manifest not found: {manifest_path}")
        audio_manifest = schemas.SceneAudioManifest.model_validate_json(
            manifest_path.read_text(encoding="utf-8")
        )

        scene_dir = workspace / "04_scenes" / sid
        clip_path = scene_dir / clip_name
        video_probe = probe_video_clip(clip_path, expected_fps=fps)

        render_meta: schemas.RenderMeta | None = None
        tier_meta_path = scene_dir / f"render_meta_{quality}.json"
        legacy_meta_path = scene_dir / "render_meta.json"
        for candidate_path in (tier_meta_path, legacy_meta_path):
            if not candidate_path.is_file():
                continue
            try:
                candidate_meta = schemas.RenderMeta.model_validate_json(
                    candidate_path.read_text(encoding="utf-8")
                )
            except (OSError, ValueError, ValidationError) as exc:
                msg = f"Ignoring unreadable {candidate_path.name} for {sid}: {exc}"
                logger.warning(msg)
                warnings.append(msg)
                continue
            if candidate_meta.quality == expected_tier:
                render_meta = candidate_meta
                break
            msg = (
                f"Ignoring cross-tier {candidate_path.name} for {sid}: "
                f"quality={candidate_meta.quality!r} != expected {expected_tier!r}"
            )
            logger.warning(msg)
            warnings.append(msg)

        offsets_path = scene_dir / "actual_beat_offsets.json"
        actual_offsets: schemas.ActualBeatOffsets | None = None
        if offsets_path.is_file():
            try:
                candidate_offsets = schemas.ActualBeatOffsets.model_validate_json(
                    offsets_path.read_text(encoding="utf-8")
                )
            except (OSError, ValueError, ValidationError) as exc:
                msg = f"Ignoring unreadable actual_beat_offsets.json for {sid}: {exc}"
                logger.warning(msg)
                warnings.append(msg)
                candidate_offsets = None

            if candidate_offsets is not None:
                expected_offset_frames = round(candidate_offsets.actual_total_s * fps)
                offset_frame_delta = abs(video_probe.nb_frames - expected_offset_frames)
                planned_frames = round(audio_manifest.total_scene_duration_s * fps)
                if candidate_offsets.fps != fps:
                    msg = (
                        f"Ignoring stale cross-tier actual_beat_offsets.json for {sid}: "
                        f"offsets.fps={candidate_offsets.fps} != target fps={fps}"
                    )
                    logger.warning(msg)
                    warnings.append(msg)
                elif (
                    offset_frame_delta > 2
                    and abs(video_probe.nb_frames - planned_frames) < offset_frame_delta
                ):
                    msg = (
                        f"Ignoring stale actual_beat_offsets.json for {sid}: "
                        f"offsets expect {expected_offset_frames} frames "
                        f"({candidate_offsets.actual_total_s:.3f}s) vs video "
                        f"{video_probe.nb_frames} frames (delta={offset_frame_delta})"
                    )
                    logger.warning(msg)
                    warnings.append(msg)
                else:
                    actual_offsets = candidate_offsets

        has_overrun = bool(actual_offsets and actual_offsets.has_overrun)
        total_overrun_s = actual_offsets.total_overrun_s if actual_offsets else 0.0
        max_overrun_s = actual_offsets.max_overrun_s if actual_offsets else 0.0
        offset_by_beat = (
            {entry.beat_id: entry for entry in actual_offsets.beats}
            if actual_offsets is not None
            else {}
        )

        if has_overrun and (
            total_overrun_s > MINOR_OVERRUN_TOTAL_S or max_overrun_s > MINOR_OVERRUN_BEAT_S
        ):
            offending = [
                f"({sid}, {e.beat_id}, overrun={e.overrun_s:.3f}s)"
                for e in (actual_offsets.beats if actual_offsets else [])
                if e.overrun_s > 0.0
            ]
            msg = (
                f"HIGH_OVERRUN in {sid}: total_overrun_s={total_overrun_s:.3f}s, "
                f"max_overrun_s={max_overrun_s:.3f}s; offending beats: {', '.join(offending)}"
            )
            if strict_timing:
                raise StrictTimingError(msg)
            logger.warning(msg)
            warnings.append(msg)

        reconciled_beats: list[ReconciledBeat] = []
        scene_cue_misses: list[dict[str, Any]] = []
        audio_file_cursors: dict[str, float] = {}
        for beat in audio_manifest.beats:
            cursor_s = audio_file_cursors.get(beat.audio_file, 0.0)
            if beat.chunk_audio_start_s is not None and beat.chunk_audio_end_s is not None:
                chunk_start = beat.chunk_audio_start_s
                chunk_end = beat.chunk_audio_end_s
            else:
                wav_path = workspace / beat.audio_file
                speech_dur_s = max(0.05, beat.speech_end_s - beat.speech_start_s)
                wav_dur_s = _wav_duration_s(wav_path) if wav_path.is_file() else speech_dur_s
                chunk_start = (
                    beat.chunk_audio_start_s
                    if beat.chunk_audio_start_s is not None
                    else min(cursor_s, max(0.0, wav_dur_s - 0.02))
                )
                chunk_end = (
                    beat.chunk_audio_end_s
                    if beat.chunk_audio_end_s is not None
                    else min(wav_dur_s, chunk_start + speech_dur_s)
                )
            audio_file_cursors[beat.audio_file] = max(cursor_s, chunk_end)

            off_entry = offset_by_beat.get(beat.beat_id) if has_overrun else None
            if off_entry is not None:
                delta_s = off_entry.actual_start_s - off_entry.planned_start_s
                eff_tl_start = off_entry.actual_start_s
                eff_tl_end = off_entry.actual_end_s
                eff_sp_start = beat.speech_start_s + delta_s
                eff_sp_end = beat.speech_end_s + delta_s
                overrun_s = off_entry.overrun_s
                cue_misses = list(off_entry.cue_misses)
            else:
                delta_s = 0.0
                eff_tl_start = beat.timeline_start_s
                eff_tl_end = beat.timeline_end_s
                eff_sp_start = beat.speech_start_s
                eff_sp_end = beat.speech_end_s
                overrun_s = 0.0
                cue_misses = (
                    list(offset_by_beat[beat.beat_id].cue_misses)
                    if beat.beat_id in offset_by_beat
                    else []
                )

            if cue_misses:
                scene_cue_misses.extend(cue_misses)

            shifted_cues = {k: round(v + delta_s, 6) for k, v in beat.cues.items()}
            shifted_words = [
                schemas.WordTiming(
                    word=w.word,
                    start_s=round(w.start_s + delta_s, 6),
                    end_s=round(w.end_s + delta_s, 6),
                )
                for w in beat.words
            ]
            shifted_cap_words = [
                schemas.CaptionWordTiming(
                    text=cw.text,
                    start_s=round(cw.start_s + delta_s, 6),
                    end_s=round(cw.end_s + delta_s, 6),
                )
                for cw in beat.caption_words
            ]

            reconciled_beats.append(
                ReconciledBeat(
                    beat_id=beat.beat_id,
                    tts_chunk_id=beat.tts_chunk_id,
                    audio_file=beat.audio_file,
                    style_cue=beat.style_cue,
                    chunk_audio_start_s=chunk_start,
                    chunk_audio_end_s=chunk_end,
                    chunk_rms_dbfs=beat.chunk_rms_dbfs,
                    planned_timeline_start_s=beat.timeline_start_s,
                    planned_timeline_end_s=beat.timeline_end_s,
                    effective_timeline_start_s=eff_tl_start,
                    effective_timeline_end_s=eff_tl_end,
                    effective_speech_start_s=eff_sp_start,
                    effective_speech_end_s=eff_sp_end,
                    visual_hold_s=beat.visual_hold_s,
                    pause_and_ponder=beat.pause_and_ponder,
                    overrun_s=overrun_s,
                    delta_s=delta_s,
                    spoken_text=beat.spoken_text,
                    caption_text=beat.caption_text,
                    cues=shifted_cues,
                    words=shifted_words,
                    caption_words=shifted_cap_words,
                    cue_misses=cue_misses,
                )
            )

        reconciled_end_s = (
            actual_offsets.actual_total_s
            if has_overrun and actual_offsets is not None
            else (
                reconciled_beats[-1].effective_timeline_end_s
                if reconciled_beats
                else audio_manifest.total_scene_duration_s
            )
        )
        scene_frames = video_probe.nb_frames
        expected_frames = round(reconciled_end_s * fps)
        frame_delta = abs(scene_frames - expected_frames)
        if frame_delta > 2:
            msg = (
                f"FRAME_MISMATCH in {sid}: video has {scene_frames} frames "
                f"({scene_frames / fps:.3f}s) vs reconciled timeline {expected_frames} frames "
                f"({reconciled_end_s:.3f}s), delta={frame_delta} frames."
            )
            if strict_timing:
                raise StrictTimingError(msg)
            logger.warning(msg)
            warnings.append(msg)

        g_start = cumulative_frames
        cumulative_frames += scene_frames
        g_end = cumulative_frames

        if has_overrun or scene_cue_misses:
            overrun_audit.append(
                {
                    "scene_id": sid,
                    "has_overrun": has_overrun,
                    "total_overrun_s": round(total_overrun_s, 6),
                    "max_overrun_s": round(max_overrun_s, 6),
                    "cue_misses": scene_cue_misses,
                }
            )

        scenes_out.append(
            ReconciledScene(
                scene=sb_scene,
                audio_manifest=audio_manifest,
                video_probe=video_probe,
                render_meta=render_meta,
                has_overrun=has_overrun,
                total_overrun_s=total_overrun_s,
                max_overrun_s=max_overrun_s,
                scene_frames=scene_frames,
                global_start_frame=g_start,
                global_end_frame=g_end,
                fps=fps,
                beats=reconciled_beats,
            )
        )

    return ReconciledTimeline(
        quality=quality,
        fps=fps,
        samples_per_frame=samples_per_frame,
        total_frames=cumulative_frames,
        scenes=scenes_out,
        warnings=warnings,
        overrun_audit=overrun_audit,
    )


# ---------------------------------------------------------------------------
# Stage 1: Per-Scene Frame-Locked Voice Stems & Master Voice Concat
# ---------------------------------------------------------------------------


def compute_lecture_median_rms(
    workspace: Path, timeline: ReconciledTimeline
) -> tuple[float, dict[str, float]]:
    """Compute per-chunk RMS dBFS map and lecture-wide median RMS dBFS."""
    chunk_rms: dict[str, float] = {}
    for rs in timeline.scenes:
        for beat in rs.beats:
            if beat.audio_file not in chunk_rms:
                chunk_rms[beat.audio_file] = _resolve_chunk_rms_dbfs(workspace, beat)
    if not chunk_rms:
        return -20.0, {}
    return float(statistics.median(chunk_rms.values())), chunk_rms


def plan_scene_voice_placements(
    workspace: Path,
    rs: ReconciledScene,
    *,
    median_rms_dbfs: float,
    chunk_rms_map: dict[str, float],
    samples_per_frame: int,
) -> list[VoicePlacement]:
    """Group contiguous zero-hold same-file beats and compute sample-exact ``adelay``."""
    placements: list[VoicePlacement] = []
    beats = rs.beats
    i = 0
    n = len(beats)
    while i < n:
        first = beats[i]
        last = first
        grouped_ids = [first.beat_id]
        j = i + 1
        while j < n:
            nxt = beats[j]
            same_file = nxt.audio_file == last.audio_file
            no_hold_gap = abs(
                last.effective_timeline_end_s - last.effective_speech_end_s
            ) <= 1e-4 and abs(nxt.effective_speech_start_s - last.effective_speech_end_s) <= (
                1.0 / rs.fps + 1e-4
            )
            contiguous_in_wav = abs(nxt.chunk_audio_start_s - last.chunk_audio_end_s) <= 0.05
            if same_file and no_hold_gap and contiguous_in_wav:
                last = nxt
                grouped_ids.append(nxt.beat_id)
                j += 1
            else:
                break

        rms = chunk_rms_map.get(first.audio_file, median_rms_dbfs)
        gain_db = max(-4.0, min(4.0, median_rms_dbfs - rms))
        start_frame = max(0, round(first.effective_speech_start_s * rs.fps))
        delay_samples = start_frame * samples_per_frame

        placements.append(
            VoicePlacement(
                audio_path=workspace / first.audio_file,
                trim_start_s=max(0.0, first.chunk_audio_start_s),
                trim_end_s=max(first.chunk_audio_start_s + 0.02, last.chunk_audio_end_s),
                gain_db=round(gain_db, 3),
                start_frame=start_frame,
                delay_samples=delay_samples,
                beat_ids=tuple(grouped_ids),
            )
        )
        i = j

    return placements


def build_scene_voice_filtergraph(
    placements: list[VoicePlacement],
    *,
    target_samples: int,
    use_soxr: bool,
) -> str:
    """Build exact FFmpeg filtergraph for one scene's frame-locked voice stem."""
    if not placements:
        return (
            f"anullsrc=r={MASTER_SAMPLE_RATE}:cl=stereo,"
            f"atrim=end_sample={target_samples}[scene_voice]"
        )

    resample_expr = (
        f"aresample={MASTER_SAMPLE_RATE}:resampler=soxr"
        if use_soxr
        else f"aresample={MASTER_SAMPLE_RATE}"
    )

    parts: list[str] = []
    for idx, p in enumerate(placements):
        seg_dur = max(0.03, p.trim_end_s - p.trim_start_s)
        fade_d = min(0.015, seg_dur / 3.0)
        fade_out_st = max(0.0, seg_dur - fade_d)
        parts.append(
            f"[{idx}:a]atrim=start={p.trim_start_s:.6f}:end={p.trim_end_s:.6f},"
            f"asetpts=PTS-STARTPTS,"
            f"volume={p.gain_db:+.2f}dB,"
            f"afade=t=in:st=0:d={fade_d:.4f}:curve=qsin,"
            f"afade=t=out:st={fade_out_st:.6f}:d={fade_d:.4f}:curve=qsin,"
            f"{resample_expr},"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"adelay={p.delay_samples}S:all=1[p{idx}]"
        )

    if len(placements) == 1:
        parts.append(f"[p0]apad,atrim=end_sample={target_samples}[scene_voice]")
    else:
        inputs_tag = "".join(f"[p{idx}]" for idx in range(len(placements)))
        parts.append(
            f"{inputs_tag}amix=inputs={len(placements)}:duration=longest:"
            f"dropout_transition=0:normalize=0,"
            f"apad,atrim=end_sample={target_samples}[scene_voice]"
        )

    return ";".join(parts)


def render_scene_voice_stems_and_concat(
    workspace: Path,
    timeline: ReconciledTimeline,
    *,
    use_soxr: bool,
) -> tuple[Path, list[dict[str, Any]]]:
    """Build per-scene ``scene_voice_48k.wav`` stems and concat into ``voice_master_48k.wav``."""
    median_rms, chunk_rms_map = compute_lecture_median_rms(workspace, timeline)
    scene_wav_paths: list[Path] = []
    placement_telemetry: list[dict[str, Any]] = []

    for rs in timeline.scenes:
        sid = rs.scene.scene_id
        out_dir = workspace / "03_audio" / sid
        out_dir.mkdir(parents=True, exist_ok=True)
        out_wav = out_dir / "scene_voice_48k.wav"
        target_samples = rs.scene_frames * timeline.samples_per_frame

        placements = plan_scene_voice_placements(
            workspace,
            rs,
            median_rms_dbfs=median_rms,
            chunk_rms_map=chunk_rms_map,
            samples_per_frame=timeline.samples_per_frame,
        )
        for p in placements:
            if not p.audio_path.is_file():
                raise AssemblyInputError(f"TTS chunk WAV not found: {p.audio_path}")

        fg = build_scene_voice_filtergraph(
            placements,
            target_samples=target_samples,
            use_soxr=use_soxr,
        )
        placement_telemetry.append(
            {
                "scene_id": sid,
                "target_samples": target_samples,
                "placements": [
                    {
                        "beat_ids": list(p.beat_ids),
                        "start_frame": p.start_frame,
                        "delay_samples": p.delay_samples,
                        "adelay_expr": f"{p.delay_samples}S:all=1",
                        "gain_db": p.gain_db,
                    }
                    for p in placements
                ],
            }
        )

        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        if placements:
            for p in placements:
                cmd.extend(["-i", str(p.audio_path)])
        cmd.extend(
            [
                "-filter_complex",
                fg,
                "-map",
                "[scene_voice]",
                "-c:a",
                "pcm_s24le",
                "-ar",
                str(MASTER_SAMPLE_RATE),
                "-ac",
                str(MASTER_CHANNELS),
                str(out_wav),
            ]
        )
        _run_cmd(cmd)
        scene_wav_paths.append(out_wav)

    tmp_dir = workspace / "05_output" / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    voice_concat_list = tmp_dir / "voice_concat_list.txt"
    voice_concat_list.write_text(
        "\n".join(f"file '{_escape_concat_path(p)}'" for p in scene_wav_paths) + "\n",
        encoding="utf-8",
    )

    voice_master = workspace / "03_audio" / "voice_master_48k.wav"
    _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(voice_concat_list),
            "-c:a",
            "copy",
            str(voice_master),
        ]
    )
    return voice_master, placement_telemetry


# ---------------------------------------------------------------------------
# Stage 2: Vocal Conditioning, Sidechain Music Ducking, Micro-SFX Bus & Chime
# ---------------------------------------------------------------------------


AMBIENT_NARRATION_OVERLAP_TOLERANCE_S = 0.05


@dataclass(frozen=True)
class _SfxCandidate:
    sample_idx: int
    cue_name: str
    volume_db: float
    priority: int
    source: Literal["scene_sfx", "ponder_auto"]
    scene_id: str | None = None
    order_idx: int = 0


@dataclass(frozen=True)
class _AmbientClipCandidate:
    sample_start: int
    sample_end: int
    wav_path: Path
    volume_db: float
    asset_id: str
    scene_id: str


def resolve_sfx_dir() -> Path:
    """Locate the bundled D-minor micro-SFX WAV directory (``assets/sfx``)."""
    for env_var in ("CTL_PLUGIN_ROOT", "PLUGIN_ROOT"):
        root = os.environ.get(env_var)
        if root:
            candidate = Path(root) / "assets" / "sfx"
            if candidate.is_dir():
                return candidate
    return Path(__file__).resolve().parents[3] / "assets" / "sfx"


def _resolve_enable_sfx(workspace: Path, *, no_sfx: bool) -> bool:
    """Resolve effective SFX enablement from ``--no-sfx`` CLI flag and ``project.json``."""
    if no_sfx:
        return False
    proj_path = workspace / "project.json"
    if not proj_path.is_file():
        return True
    try:
        proj = schemas.load_project_manifest(proj_path)
    except (OSError, ValueError, ValidationError) as exc:
        logger.warning("Ignoring unreadable project.json while resolving enable_sfx: %s", exc)
        return True
    return bool(proj.config.enable_sfx)


def _collect_ponder_chime_samples(timeline: ReconciledTimeline) -> list[int]:
    """Compute exact 48 kHz sample offsets for Pause & Ponder diegetic chimes."""
    offsets: list[int] = []
    max_sample = max(0, timeline.total_samples - 4_800)
    for rs in timeline.scenes:
        for beat in rs.beats:
            if beat.pause_and_ponder:
                global_speech_end_s = rs.global_start_s + beat.effective_speech_end_s
                sample_pos = round((global_speech_end_s + 0.15) * MASTER_SAMPLE_RATE)
                if 0 <= sample_pos <= max_sample:
                    offsets.append(sample_pos)
    return offsets


def _collect_scene_spoken_intervals(rs: ReconciledScene) -> list[tuple[float, float, str]]:
    """Return scene-local active spoken-narration ``(start_s, end_s, beat_id)`` intervals."""
    intervals: list[tuple[float, float, str]] = []
    if rs.beats:
        for beat in rs.beats:
            word_spans = [
                (float(w.start_s), float(w.end_s))
                for w in beat.words
                if float(w.end_s) > float(w.start_s) and w.word.strip()
            ]
            spoken_clean = schemas.strip_anchor_tags(beat.spoken_text).strip()
            if not spoken_clean and not word_spans:
                continue
            sp_lo: float | None = None
            sp_hi: float | None = None
            if float(beat.effective_speech_end_s) > float(beat.effective_speech_start_s):
                sp_lo = float(beat.effective_speech_start_s)
                sp_hi = float(beat.effective_speech_end_s)
            if word_spans:
                w_lo = min(s for s, _ in word_spans)
                w_hi = max(e for _, e in word_spans)
                sp_lo = w_lo if sp_lo is None else min(sp_lo, w_lo)
                sp_hi = w_hi if sp_hi is None else max(sp_hi, w_hi)
            if sp_lo is not None and sp_hi is not None and sp_hi > sp_lo:
                intervals.append((sp_lo, sp_hi, beat.beat_id))
        return intervals

    for mbeat in rs.audio_manifest.beats:
        word_spans = [
            (float(w.start_s), float(w.end_s))
            for w in mbeat.words
            if float(w.end_s) > float(w.start_s) and w.word.strip()
        ]
        spoken_clean = schemas.strip_anchor_tags(mbeat.spoken_text).strip()
        if not spoken_clean and not word_spans:
            continue
        sp_lo = float(mbeat.speech_start_s) if mbeat.speech_end_s > mbeat.speech_start_s else None
        sp_hi = float(mbeat.speech_end_s) if mbeat.speech_end_s > mbeat.speech_start_s else None
        if word_spans:
            w_lo = min(s for s, _ in word_spans)
            w_hi = max(e for _, e in word_spans)
            sp_lo = w_lo if sp_lo is None else min(sp_lo, w_lo)
            sp_hi = w_hi if sp_hi is None else max(sp_hi, w_hi)
        if sp_lo is not None and sp_hi is not None and sp_hi > sp_lo:
            intervals.append((sp_lo, sp_hi, mbeat.beat_id))
    return intervals


def _resolve_ambient_wav_path(
    raw_wav_path: str,
    *,
    workspace: Path,
    scene_id: str,
) -> Path | None:
    """Resolve an ``AmbientAudioClip.wav_path`` relative to workspace or scene assets dir."""
    cand = Path(raw_wav_path)
    if cand.is_absolute():
        return cand if cand.is_file() else None
    search_order = (
        workspace / cand,
        workspace / "04_scenes" / scene_id / cand,
        workspace / "04_scenes" / scene_id / "assets" / cand.name,
    )
    for p in search_order:
        if p.is_file():
            return p
    return None


def _workspace_has_ambient_clips(workspace: Path, timeline: ReconciledTimeline) -> bool:
    """Return True if any scene's ``sfx_events.json`` declares at least one ``ambient_clips`` item."""
    for rs in timeline.scenes:
        sfx_json = workspace / "04_scenes" / rs.scene.scene_id / "sfx_events.json"
        if not sfx_json.is_file():
            continue
        try:
            manifest = schemas.SfxEventManifest.model_validate_json(
                sfx_json.read_text(encoding="utf-8")
            )
            if manifest.ambient_clips:
                return True
        except (OSError, ValueError, ValidationError):
            continue
    return False


def _load_sfx_wav_float32(wav_path: Path) -> Any:
    """Load a PCM WAV cue (8/16/24/32-bit) as float32 NumPy array (mono or stereo) at 48 kHz."""
    import numpy as np

    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    if nframes == 0:
        return np.zeros(0, dtype=np.float32)

    if sw == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sw == 3:
        raw_u8 = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        vals = (
            raw_u8[:, 0].astype(np.int32)
            | (raw_u8[:, 1].astype(np.int32) << 8)
            | (raw_u8[:, 2].astype(np.int32) << 16)
        )
        vals = np.where(vals >= 0x800000, vals - 0x1000000, vals)
        data = vals.astype(np.float32) / 8388608.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width {sw} bytes in {wav_path}")

    if nch == 1:
        arr = data
    elif nch == 2:
        arr = data.reshape(-1, 2)
    else:
        arr = data.reshape(-1, nch)[:, :2]

    if sr != MASTER_SAMPLE_RATE and sr > 0 and len(arr) > 1:
        new_len = max(1, round(len(arr) * MASTER_SAMPLE_RATE / float(sr)))
        x_old = np.linspace(0.0, 1.0, len(arr), dtype=np.float64)
        x_new = np.linspace(0.0, 1.0, new_len, dtype=np.float64)
        if arr.ndim == 1:
            arr = np.interp(x_new, x_old, arr).astype(np.float32)
        else:
            left = np.interp(x_new, x_old, arr[:, 0]).astype(np.float32)
            right = np.interp(x_new, x_old, arr[:, 1]).astype(np.float32)
            arr = np.stack([left, right], axis=1)

    return arr


def _soft_clip_float32(samples: Any, knee: float = 0.90, ceiling: float = 0.98) -> Any:
    """Keep signals linear below ``knee`` and smoothly soft-clip strictly below ``ceiling``."""
    import numpy as np

    if samples.size == 0:
        return samples
    abs_x = np.abs(samples)
    if float(np.max(abs_x)) <= knee:
        return samples
    headroom = ceiling - knee
    excess = np.maximum(0.0, abs_x - knee)
    shaped = knee + headroom * np.tanh(excess / headroom)
    return np.where(abs_x <= knee, samples, np.sign(samples) * shaped).astype(np.float32)


def _write_sfx_bus_wav(out_path: Path, mix: Any, total_samples: int) -> Path:
    """Atomically write a 48 kHz 16-bit stereo PCM WAV of exact ``total_samples`` length."""
    import numpy as np

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{out_path.stem}.tmp.{os.getpid()}.wav")
    chunk_frames = 1_000_000
    is_mono = mix.ndim == 1
    try:
        with wave.open(str(tmp_path), "wb") as wf:
            wf.setnchannels(MASTER_CHANNELS)
            wf.setsampwidth(2)
            wf.setframerate(MASTER_SAMPLE_RATE)
            for start in range(0, total_samples, chunk_frames):
                end = min(total_samples, start + chunk_frames)
                if is_mono:
                    pcm_mono = np.rint(np.clip(mix[start:end], -0.98, 0.98) * 32767.0).astype("<i2")
                    stereo = np.empty((end - start, 2), dtype="<i2")
                    stereo[:, 0] = pcm_mono
                    stereo[:, 1] = pcm_mono
                    wf.writeframes(stereo.tobytes())
                else:
                    pcm_stereo = np.rint(np.clip(mix[start:end], -0.98, 0.98) * 32767.0).astype(
                        "<i2"
                    )
                    wf.writeframes(pcm_stereo.tobytes())
        os.replace(tmp_path, out_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return out_path


def build_sfx_bus_wav(
    workspace: Path,
    timeline: ReconciledTimeline,
    *,
    enable_sfx: bool,
    enable_ponder_chime: bool,
    sfx_dir: Path | None = None,
    enable_ambient_clips: bool = True,
) -> tuple[Path | None, dict[str, Any]]:
    """Pre-mix scene ``sfx_events.json`` cues, ambient clips & chimes into ``sfx_bus_48k.wav``.

    Enforces deterministic global taste & audio-hygiene guards before pure-NumPy mixing:
      - ``450 ms`` (21,600 samples @ 48 kHz) refractory spacing between consecutive SFX events
        (a higher-priority cue within 100 ms or a ``chime_ponder`` may supersede a lower-priority
        event rather than being dropped).
      - ``<= 12`` events/minute rolling density cap across non-chime SFX cues.
      - ``1.0 s`` deduplication guard so an explicit ``chime_ponder`` in ``sfx_events.json``
        prevents double-chiming on a ``pause_and_ponder`` beat.
      - Runtime ``L16d`` ``strip_audio=False`` zero-narration-overlap guard: any
        ``AmbientAudioClip`` overlapping active spoken narration by ``> 0.05 s`` is forcibly
        dropped/muted with a clear warning.
    """
    out_path = workspace / "03_audio" / "sfx_bus_48k.wav"
    resolved_sfx_dir = sfx_dir if sfx_dir is not None else resolve_sfx_dir()

    candidates: list[_SfxCandidate] = []
    ambient_candidates: list[_AmbientClipCandidate] = []
    ambient_clips_total = 0
    ambient_clips_dropped_overlap = 0
    explicit_chime_samples: list[int] = []
    order_counter = 0

    if enable_sfx or enable_ambient_clips:
        for rs in timeline.scenes:
            sid = rs.scene.scene_id
            sfx_json = workspace / "04_scenes" / sid / "sfx_events.json"
            if not sfx_json.is_file():
                continue
            try:
                manifest = schemas.SfxEventManifest.model_validate_json(
                    sfx_json.read_text(encoding="utf-8")
                )
            except (OSError, ValueError, ValidationError) as exc:
                msg = f"Ignoring unreadable sfx_events.json for {sid}: {exc}"
                logger.warning(msg)
                timeline.warnings.append(msg)
                continue

            ev_fps = manifest.fps
            if enable_sfx:
                for ev in manifest.events:
                    scaled_frame = (
                        ev.frame
                        if ev_fps == timeline.fps
                        else round(ev.frame * timeline.fps / float(ev_fps))
                    )
                    if scaled_frame < 0 or scaled_frame > rs.scene_frames:
                        msg = (
                            f"Skipping out-of-range SFX event {ev.cue_name!r} at frame {ev.frame} "
                            f"(scaled={scaled_frame}, scene_frames={rs.scene_frames}) in {sid}"
                        )
                        logger.warning(msg)
                        timeline.warnings.append(msg)
                        continue
                    global_sample = (
                        rs.global_start_frame + scaled_frame
                    ) * timeline.samples_per_frame
                    if global_sample < 0 or global_sample >= timeline.total_samples:
                        continue
                    cue_wav = resolved_sfx_dir / f"{ev.cue_name}.wav"
                    if not cue_wav.is_file():
                        msg = f"Missing bundled SFX WAV for cue {ev.cue_name!r}: {cue_wav}"
                        logger.warning(msg)
                        timeline.warnings.append(msg)
                        continue
                    candidates.append(
                        _SfxCandidate(
                            sample_idx=global_sample,
                            cue_name=ev.cue_name,
                            volume_db=float(ev.volume_db),
                            priority=SFX_CUE_PRIORITY.get(ev.cue_name, 3),
                            source="scene_sfx",
                            scene_id=sid,
                            order_idx=order_counter,
                        )
                    )
                    order_counter += 1
                    if ev.cue_name == "chime_ponder":
                        explicit_chime_samples.append(global_sample)

            if enable_ambient_clips and manifest.ambient_clips:
                spoken_intervals = _collect_scene_spoken_intervals(rs)
                ev_fps_f = max(1.0, float(ev_fps))
                for clip in manifest.ambient_clips:
                    ambient_clips_total += 1
                    clip_start_s = clip.start_frame / ev_fps_f
                    clip_end_s = clip.end_frame / ev_fps_f

                    # Runtime L16d zero-narration-overlap guard (> 0.05s -> forcibly drop/mute)
                    worst_overlap_s = 0.0
                    worst_beat_id = ""
                    for sp_start, sp_end, bid in spoken_intervals:
                        ov = min(clip_end_s, sp_end) - max(clip_start_s, sp_start)
                        if ov > worst_overlap_s:
                            worst_overlap_s = ov
                            worst_beat_id = bid
                    if worst_overlap_s > AMBIENT_NARRATION_OVERLAP_TOLERANCE_S:
                        ambient_clips_dropped_overlap += 1
                        msg = (
                            f"L16d runtime guard: forcibly muted/dropped ambient_clip "
                            f"{clip.asset_id!r} in {sid} [{clip_start_s:.3f}s, {clip_end_s:.3f}s] "
                            f"overlapping spoken narration in beat {worst_beat_id!r} by "
                            f"{worst_overlap_s:.3f}s (>{AMBIENT_NARRATION_OVERLAP_TOLERANCE_S:.2f}s)."
                        )
                        logger.warning(msg)
                        timeline.warnings.append(msg)
                        continue

                    wav_p = _resolve_ambient_wav_path(
                        clip.wav_path, workspace=workspace, scene_id=sid
                    )
                    if wav_p is None:
                        msg = (
                            f"Missing ambient clip WAV for {clip.asset_id!r} in {sid}: "
                            f"{clip.wav_path!r}"
                        )
                        logger.warning(msg)
                        timeline.warnings.append(msg)
                        continue

                    scaled_start = (
                        clip.start_frame
                        if ev_fps == timeline.fps
                        else round(clip.start_frame * timeline.fps / ev_fps_f)
                    )
                    scaled_end = (
                        clip.end_frame
                        if ev_fps == timeline.fps
                        else round(clip.end_frame * timeline.fps / ev_fps_f)
                    )
                    scaled_start = max(0, min(rs.scene_frames, scaled_start))
                    scaled_end = max(scaled_start, min(rs.scene_frames, scaled_end))
                    g_start = (rs.global_start_frame + scaled_start) * timeline.samples_per_frame
                    g_end = min(
                        timeline.total_samples,
                        (rs.global_start_frame + scaled_end) * timeline.samples_per_frame,
                    )
                    if g_end <= g_start or g_start >= timeline.total_samples:
                        continue
                    ambient_candidates.append(
                        _AmbientClipCandidate(
                            sample_start=g_start,
                            sample_end=g_end,
                            wav_path=wav_p,
                            volume_db=float(clip.volume_db),
                            asset_id=clip.asset_id,
                            scene_id=sid,
                        )
                    )

    ponder_chimes_deduped = 0
    chime_wav = resolved_sfx_dir / "chime_ponder.wav"
    if enable_ponder_chime:
        auto_ponder_samples = _collect_ponder_chime_samples(timeline)
        if auto_ponder_samples and chime_wav.is_file():
            for sample_pos in auto_ponder_samples:
                if any(
                    abs(exp_s - sample_pos) <= SFX_PONDER_DEDUPE_WINDOW_SAMPLES
                    for exp_s in explicit_chime_samples
                ):
                    ponder_chimes_deduped += 1
                    continue
                candidates.append(
                    _SfxCandidate(
                        sample_idx=sample_pos,
                        cue_name="chime_ponder",
                        volume_db=0.0,
                        priority=1,
                        source="ponder_auto",
                        scene_id=None,
                        order_idx=order_counter,
                    )
                )
                order_counter += 1

    if not candidates and not ambient_candidates:
        out_path.unlink(missing_ok=True)
        return None, {
            "events_total": 0,
            "events_mixed": 0,
            "scene_sfx_events_mixed": 0,
            "ponder_chimes_mixed": 0,
            "ponder_chimes_deduped": ponder_chimes_deduped,
            "events_dropped_refractory": 0,
            "events_dropped_density": 0,
            "events_dropped_rate_limit": 0,
            "ambient_clips_total": ambient_clips_total,
            "ambient_clips_mixed": 0,
            "ambient_clips_dropped_narration_overlap": ambient_clips_dropped_overlap,
            "sfx_bus_path": None,
        }

    # Deterministic rate-limiter & taste guard (applies to micro-SFX hits; ambient clips exempt)
    candidates.sort(key=lambda c: (c.sample_idx, c.priority, c.order_idx))
    accepted: list[_SfxCandidate] = []
    density_window: deque[int] = deque()
    events_dropped_refractory = 0
    events_dropped_density = 0

    for cand in candidates:
        while (
            density_window and (cand.sample_idx - density_window[0]) >= SFX_DENSITY_WINDOW_SAMPLES
        ):
            density_window.popleft()

        # 1. 450 ms refractory spacing guard
        if accepted and (cand.sample_idx - accepted[-1].sample_idx) < SFX_REFRACTORY_SAMPLES:
            prev = accepted[-1]
            can_replace = (cand.cue_name == "chime_ponder" and prev.cue_name != "chime_ponder") or (
                cand.priority < prev.priority
                and (cand.sample_idx - prev.sample_idx) <= SFX_HIGH_PRIORITY_REPLACE_SAMPLES
            )
            if can_replace:
                if (
                    prev.cue_name != "chime_ponder"
                    and density_window
                    and density_window[-1] == prev.sample_idx
                ):
                    density_window.pop()
                accepted[-1] = cand
                if cand.cue_name != "chime_ponder":
                    density_window.append(cand.sample_idx)
            events_dropped_refractory += 1
            continue

        # 2. <= 12 events/minute rolling density cap (pedagogical chime_ponder exempt)
        if cand.cue_name != "chime_ponder" and len(density_window) >= SFX_MAX_EVENTS_PER_MIN:
            events_dropped_density += 1
            continue

        accepted.append(cand)
        if cand.cue_name != "chime_ponder":
            density_window.append(cand.sample_idx)

    dropped_rate_limit = events_dropped_refractory + events_dropped_density
    if dropped_rate_limit > 0:
        msg = (
            f"SFX rate limiter dropped {dropped_rate_limit} event(s) "
            f"({events_dropped_refractory} refractory <{SFX_REFRACTORY_MS}ms, "
            f"{events_dropped_density} density >{SFX_MAX_EVENTS_PER_MIN}/min)."
        )
        logger.warning(msg)
        timeline.warnings.append(msg)

    if not accepted and not ambient_candidates:
        out_path.unlink(missing_ok=True)
        return None, {
            "events_total": len(candidates),
            "events_mixed": 0,
            "scene_sfx_events_mixed": 0,
            "ponder_chimes_mixed": 0,
            "ponder_chimes_deduped": ponder_chimes_deduped,
            "events_dropped_refractory": events_dropped_refractory,
            "events_dropped_density": events_dropped_density,
            "events_dropped_rate_limit": dropped_rate_limit,
            "ambient_clips_total": ambient_clips_total,
            "ambient_clips_mixed": 0,
            "ambient_clips_dropped_narration_overlap": ambient_clips_dropped_overlap,
            "sfx_bus_path": None,
        }

    # Pure-NumPy sample-exact pre-mix into exact timeline.total_samples length
    import numpy as np

    total_samples = timeline.total_samples
    cue_clips: dict[str, Any] = {}
    any_stereo = False
    for ev in accepted:
        if ev.cue_name not in cue_clips:
            clip = _load_sfx_wav_float32(resolved_sfx_dir / f"{ev.cue_name}.wav")
            cue_clips[ev.cue_name] = clip
            if clip.ndim == 2:
                any_stereo = True

    loaded_ambient: list[tuple[_AmbientClipCandidate, Any]] = []
    for amb in ambient_candidates:
        try:
            amb_clip = _load_sfx_wav_float32(amb.wav_path)
        except (OSError, ValueError, wave.Error) as exc:
            msg = f"Ignoring unreadable ambient clip WAV {amb.wav_path}: {exc}"
            logger.warning(msg)
            timeline.warnings.append(msg)
            continue
        if len(amb_clip) == 0:
            continue
        if amb_clip.ndim == 2:
            any_stereo = True
        loaded_ambient.append((amb, amb_clip))

    if not accepted and not loaded_ambient:
        out_path.unlink(missing_ok=True)
        return None, {
            "events_total": len(candidates),
            "events_mixed": 0,
            "scene_sfx_events_mixed": 0,
            "ponder_chimes_mixed": 0,
            "ponder_chimes_deduped": ponder_chimes_deduped,
            "events_dropped_refractory": events_dropped_refractory,
            "events_dropped_density": events_dropped_density,
            "events_dropped_rate_limit": dropped_rate_limit,
            "ambient_clips_total": ambient_clips_total,
            "ambient_clips_mixed": 0,
            "ambient_clips_dropped_narration_overlap": ambient_clips_dropped_overlap,
            "sfx_bus_path": None,
        }

    mix = (
        np.zeros((total_samples, 2), dtype=np.float32)
        if any_stereo
        else np.zeros(total_samples, dtype=np.float32)
    )
    for ev in accepted:
        clip = cue_clips[ev.cue_name]
        if len(clip) == 0:
            continue
        base_gain_db = SFX_DEFAULT_GAIN_DB.get(ev.cue_name, SFX_BASE_GAIN_DB)
        gain_linear = float(10.0 ** ((base_gain_db + ev.volume_db) / 20.0))
        s0 = ev.sample_idx
        s1 = min(total_samples, s0 + len(clip))
        if s1 <= s0:
            continue
        seg = clip[: s1 - s0] * gain_linear
        if any_stereo and seg.ndim == 1:
            mix[s0:s1, 0] += seg
            mix[s0:s1, 1] += seg
        else:
            mix[s0:s1] += seg

    ambient_clips_mixed = 0
    for amb, amb_clip in loaded_ambient:
        s0 = amb.sample_start
        max_len = min(len(amb_clip), max(0, amb.sample_end - s0), max(0, total_samples - s0))
        if max_len <= 0:
            continue
        s1 = s0 + max_len
        gain_linear = float(10.0 ** (amb.volume_db / 20.0))
        seg = (amb_clip[:max_len] * gain_linear).copy()
        # Short 15ms cosine fade-in / fade-out at ambient clip boundaries to prevent clicks
        fade_n = min(720, max_len // 4)
        if fade_n > 1:
            ramp_in = (
                0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade_n, dtype=np.float32)))
            ).astype(np.float32)
            ramp_out = ramp_in[::-1]
            if seg.ndim == 2:
                seg[:fade_n] *= ramp_in[:, None]
                seg[-fade_n:] *= ramp_out[:, None]
            else:
                seg[:fade_n] *= ramp_in
                seg[-fade_n:] *= ramp_out
        if any_stereo and seg.ndim == 1:
            mix[s0:s1, 0] += seg
            mix[s0:s1, 1] += seg
        else:
            mix[s0:s1] += seg
        ambient_clips_mixed += 1

    mix = _soft_clip_float32(mix, knee=0.90, ceiling=0.98)
    _write_sfx_bus_wav(out_path, mix, total_samples)

    scene_sfx_mixed = sum(1 for ev in accepted if ev.source == "scene_sfx")
    ponder_mixed = sum(1 for ev in accepted if ev.source == "ponder_auto")
    rel_sfx_bus = out_path.resolve().relative_to(workspace.resolve()).as_posix()
    return out_path, {
        "events_total": len(candidates),
        "events_mixed": len(accepted),
        "scene_sfx_events_mixed": scene_sfx_mixed,
        "ponder_chimes_mixed": ponder_mixed,
        "ponder_chimes_deduped": ponder_chimes_deduped,
        "events_dropped_refractory": events_dropped_refractory,
        "events_dropped_density": events_dropped_density,
        "events_dropped_rate_limit": dropped_rate_limit,
        "ambient_clips_total": ambient_clips_total,
        "ambient_clips_mixed": ambient_clips_mixed,
        "ambient_clips_dropped_narration_overlap": ambient_clips_dropped_overlap,
        "sfx_bus_path": rel_sfx_bus,
    }


def mix_pre_master(
    workspace: Path,
    timeline: ReconciledTimeline,
    voice_master_path: Path,
    *,
    music_bed_path: Path | None,
    enable_ponder_chime: bool,
    sfx_bus_path: Path | None = None,
    output_path: Path | None = None,
    total_samples_override: int | None = None,
) -> Path:
    """Run Stage 2 conditioning, optional music ducking, SFX bus, and optional ponder chime."""
    pre_master_path = output_path or (workspace / "03_audio" / "pre_master_48k.wav")
    pre_master_path.parent.mkdir(parents=True, exist_ok=True)
    total_samples = (
        int(total_samples_override)
        if total_samples_override is not None
        else timeline.total_samples
    )
    has_music = music_bed_path is not None and music_bed_path.is_file()
    has_sfx = sfx_bus_path is not None and sfx_bus_path.is_file()
    # When sfx_bus_path is supplied, Pause & Ponder chimes are already mixed via chime_ponder.wav
    # (and deduplicated against explicit scene chime_ponder cues). Fall back to upgraded D5+A5
    # inline FFmpeg synthesis whenever sfx_bus_path is absent (e.g., --no-sfx or direct calls).
    chime_samples = (
        _collect_ponder_chime_samples(timeline) if (enable_ponder_chime and not has_sfx) else []
    )

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(voice_master_path)]
    next_input_idx = 1
    music_idx: int | None = None
    sfx_idx: int | None = None
    if has_music:
        cmd.extend(["-i", str(music_bed_path)])
        music_idx = next_input_idx
        next_input_idx += 1
    if has_sfx:
        cmd.extend(["-i", str(sfx_bus_path)])
        sfx_idx = next_input_idx
        next_input_idx += 1

    filter_parts: list[str] = []
    voice_pad = (
        f"apad=whole_len={total_samples},atrim=end_sample={total_samples},"
        if total_samples > timeline.total_samples
        else ""
    )
    voice_chain = (
        f"[0:a]{voice_pad}highpass=f=80:poles=2,"
        "acompressor=threshold=-20dB:ratio=2.5:attack=10:release=120:knee=4:makeup=1.5dB"
    )

    mix_inputs: list[str] = []
    if has_music and music_idx is not None:
        filter_parts.append(f"{voice_chain},asplit=2[voice_main][voice_sc]")
        filter_parts.append(
            f"[{music_idx}:a]highpass=f=60,lowpass=f=12000,"
            "equalizer=f=2500:t=q:w=1.2:g=-3,"
            "volume=-14dB[music_pre]"
        )
        filter_parts.append(
            "[music_pre][voice_sc]sidechaincompress="
            "threshold=0.015:ratio=4.5:attack=150:release=1000:knee=6:makeup=1[music_ducked]"
        )
        mix_inputs.extend(["[voice_main]", "[music_ducked]"])
    else:
        filter_parts.append(f"{voice_chain}[voice_main]")
        mix_inputs.append("[voice_main]")

    if has_sfx and sfx_idx is not None:
        filter_parts.append(f"[{sfx_idx}:a]highpass=f=100,equalizer=f=2500:t=q:w=1.2:g=-3[sfx_bus]")
        mix_inputs.append("[sfx_bus]")

    # Optional subtle procedural Pause & Ponder bell chime (D5 587.33 Hz + A5 880.00 Hz, -20 dB)
    for idx, delay_samps in enumerate(chime_samples):
        filter_parts.append(
            f"sine=f=587.33:r={MASTER_SAMPLE_RATE}:d=1.2[cf{idx}];"
            f"sine=f=880.00:r={MASTER_SAMPLE_RATE}:d=0.9,volume=0.42[ch{idx}];"
            f"[cf{idx}][ch{idx}]amix=inputs=2:duration=first:normalize=0,"
            f"afade=t=in:st=0:d=0.012:curve=qsin,"
            f"afade=t=out:st=0.04:d=1.16:curve=exp,"
            f"volume=-20dB,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"adelay={delay_samps}S:all=1[chime{idx}]"
        )
        mix_inputs.append(f"[chime{idx}]")

    if len(mix_inputs) == 1:
        filter_parts.append(f"{mix_inputs[0]}apad,atrim=end_sample={total_samples}[mixed]")
    else:
        weights = " ".join("1" for _ in mix_inputs)
        filter_parts.append(
            f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:"
            f"weights='{weights}':normalize=0,"
            f"apad,atrim=end_sample={total_samples}[mixed]"
        )

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[mixed]",
            "-c:a",
            "pcm_s24le",
            "-ar",
            str(MASTER_SAMPLE_RATE),
            "-ac",
            str(MASTER_CHANNELS),
            str(pre_master_path),
        ]
    )
    _run_cmd(cmd)
    return pre_master_path


# ---------------------------------------------------------------------------
# Stage 3: Two-Pass Linear `loudnorm` -> `03_audio/master_audio.m4a`
# ---------------------------------------------------------------------------


def parse_loudnorm_json(stderr_text: str) -> dict[str, Any]:
    """Extract the trailing JSON block emitted by FFmpeg ``loudnorm=...:print_format=json``."""
    matches = list(re.finditer(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr_text, re.DOTALL))
    if not matches:
        raise ValueError("Could not locate loudnorm JSON block in FFmpeg stderr.")
    return json.loads(matches[-1].group(0))


_LOUDNORM_PASS1_KEYS = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")


def _loudnorm_stats_are_finite(stats: dict[str, Any]) -> bool:
    """Return True iff all 5 Pass-1 loudnorm measurements parse as finite floats."""
    for key in _LOUDNORM_PASS1_KEYS:
        raw = stats.get(key)
        if raw is None:
            return False
        try:
            val = float(str(raw).strip())
        except (ValueError, TypeError):
            return False
        if not math.isfinite(val):
            return False
    return True


def run_two_pass_loudnorm(
    pre_master_path: Path,
    master_audio_path: Path,
    *,
    target_lufs: float = -14.0,
    target_tp: float = -1.0,
    target_lra: float = 11.0,
    fast_draft: bool = False,
) -> dict[str, Any]:
    """Run mandatory two-pass linear ``loudnorm`` into 48 kHz stereo AAC ``.m4a``."""
    if fast_draft:
        _run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(pre_master_path),
                "-ar",
                str(MASTER_SAMPLE_RATE),
                "-ac",
                str(MASTER_CHANNELS),
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                str(master_audio_path),
            ]
        )
        return {"mode": "fast_draft_bypass", "pass1": None, "pass2": None}

    # Pass 1: Measure loudness stats
    p1 = _run_cmd(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(pre_master_path),
            "-af",
            f"loudnorm=I={target_lufs}:TP={target_tp}:LRA={target_lra}:print_format=json",
            "-f",
            "null",
            "-",
        ]
    )
    stats1 = parse_loudnorm_json(p1.stderr)

    # Edge-case guard: silent or ultra-short clips yielding non-finite Pass-1 stats
    if not _loudnorm_stats_are_finite(stats1):
        logger.warning(
            "Pass 1 loudnorm reported non-finite stats (%s); bypassing Pass 2 loudnorm.",
            {k: stats1.get(k) for k in _LOUDNORM_PASS1_KEYS},
        )
        _run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(pre_master_path),
                "-ar",
                str(MASTER_SAMPLE_RATE),
                "-ac",
                str(MASTER_CHANNELS),
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                str(master_audio_path),
            ]
        )
        return {"mode": "silent_bypass", "pass1": stats1, "pass2": None}

    # Pass 2: Apply exact linear gain + true-peak limit
    pass2_filter = (
        f"loudnorm=I={target_lufs}:TP={target_tp}:LRA={target_lra}:"
        f"measured_I={stats1['input_i']}:"
        f"measured_TP={stats1['input_tp']}:"
        f"measured_LRA={stats1['input_lra']}:"
        f"measured_thresh={stats1['input_thresh']}:"
        f"offset={stats1['target_offset']}:"
        f"linear=true:print_format=json"
    )
    p2 = _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-i",
            str(pre_master_path),
            "-af",
            pass2_filter,
            "-ar",
            str(MASTER_SAMPLE_RATE),
            "-ac",
            str(MASTER_CHANNELS),
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(master_audio_path),
        ]
    )
    try:
        stats2 = parse_loudnorm_json(p2.stderr)
    except ValueError:
        stats2 = None

    return {
        "mode": "two_pass_linear",
        "target_lufs": target_lufs,
        "target_tp": target_tp,
        "target_lra": target_lra,
        "pass1": stats1,
        "pass2": stats2,
    }


# ---------------------------------------------------------------------------
# Stage 4: Clean Captions (`.srt` & `.vtt`) & `FFMETADATA1` Chapters
# ---------------------------------------------------------------------------

_CJK_NOSPACE_LANGS: frozenset[str] = frozenset({"ja", "zh", "yue"})
_CJK_CAPTION_TOKEN_RE = re.compile(r"[A-Za-z0-9_α-ωΑ-Ω][A-Za-z0-9_'’._%+\-α-ωΑ-Ω]*|[^\s]")


@dataclass(frozen=True)
class CaptionLocaleProfile:
    """Locale-specific caption joining, line-length, punctuation & kinsoku wrapping profile."""

    locale: str
    join_mode: Literal["space", "cjk_smart"]
    max_line_len: int
    max_lines: int = CAPTION_MAX_LINES
    clause_punct: str = CAPTION_LATIN_CLAUSE_PUNCT
    kinsoku_line_start: str = ""
    display_width_mode: Literal["chars", "cjk_units"] = "chars"


def _is_cjk_nospace_char(ch: str) -> bool:
    cp = ord(ch)
    return (0x3040 <= cp <= 0x30FF) or (0x4E00 <= cp <= 0x9FFF) or (0x3400 <= cp <= 0x4DBF)


def _is_fullwidth_display_char(ch: str) -> bool:
    cp = ord(ch)
    if (
        0x3000 <= cp <= 0x30FF
        or 0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0xAC00 <= cp <= 0xD7AF
        or 0xF900 <= cp <= 0xFAFF
        or 0xFF01 <= cp <= 0xFF60
        or 0xFFE0 <= cp <= 0xFFE6
    ):
        return True
    return unicodedata.east_asian_width(ch) in ("W", "F")


def _is_latin_or_math_word_char(ch: str) -> bool:
    return ch.isalnum() and not _is_fullwidth_display_char(ch)


def _needs_cjk_smart_space(prev_tok: str, curr_tok: str) -> bool:
    """Insert a single ASCII space ONLY between adjacent Latin/ASCII/math word tokens."""
    if not prev_tok or not curr_tok:
        return False
    prev_ch = prev_tok[-1]
    curr_ch = curr_tok[0]
    if _is_latin_or_math_word_char(prev_ch) and _is_latin_or_math_word_char(curr_ch):
        return True
    return bool(
        prev_ch in "%,;:?!"
        and prev_tok[0].isascii()
        and curr_ch.isalpha()
        and _is_latin_or_math_word_char(curr_ch)
    )


def resolve_caption_locale_profile(
    locale: str | None,
    sample_tokens: Sequence[str] = (),
) -> CaptionLocaleProfile:
    """Resolve deterministic caption wrapping profile for Latin/English, CJK, or Korean."""
    if locale and locale.strip():
        clean_loc = locale.strip()
        primary = clean_loc.replace("_", "-").split("-", 1)[0].lower()
        if primary in _CJK_NOSPACE_LANGS:
            return CaptionLocaleProfile(
                locale=clean_loc,
                join_mode="cjk_smart",
                max_line_len=CAPTION_CJK_MAX_LINE_LEN,
                max_lines=CAPTION_MAX_LINES,
                clause_punct=CAPTION_CJK_CLAUSE_PUNCT,
                kinsoku_line_start=CAPTION_CJK_KINSOKU_LINE_START,
                display_width_mode="cjk_units",
            )
        if primary == "ko":
            return CaptionLocaleProfile(
                locale=clean_loc,
                join_mode="space",
                max_line_len=CAPTION_KO_MAX_LINE_LEN,
                max_lines=CAPTION_MAX_LINES,
                clause_punct=CAPTION_CJK_CLAUSE_PUNCT,
                kinsoku_line_start="",
                display_width_mode="cjk_units",
            )
        return CaptionLocaleProfile(
            locale=clean_loc,
            join_mode="space",
            max_line_len=CAPTION_MAX_LINE_LEN,
            max_lines=CAPTION_MAX_LINES,
            clause_punct=CAPTION_LATIN_CLAUSE_PUNCT,
            kinsoku_line_start="",
            display_width_mode="chars",
        )

    # Auto-detect no-space CJK when locale is None and >=35% of non-ws chars are in CJK ranges
    if sample_tokens:
        non_ws = [ch for tok in sample_tokens for ch in tok if not ch.isspace()]
        if non_ws:
            cjk_count = sum(1 for ch in non_ws if _is_cjk_nospace_char(ch))
            if (cjk_count / float(len(non_ws))) >= 0.35:
                return CaptionLocaleProfile(
                    locale="ja-JP",
                    join_mode="cjk_smart",
                    max_line_len=CAPTION_CJK_MAX_LINE_LEN,
                    max_lines=CAPTION_MAX_LINES,
                    clause_punct=CAPTION_CJK_CLAUSE_PUNCT,
                    kinsoku_line_start=CAPTION_CJK_KINSOKU_LINE_START,
                    display_width_mode="cjk_units",
                )

    return CaptionLocaleProfile(
        locale="en-US",
        join_mode="space",
        max_line_len=CAPTION_MAX_LINE_LEN,
        max_lines=CAPTION_MAX_LINES,
        clause_punct=CAPTION_LATIN_CLAUSE_PUNCT,
        kinsoku_line_start="",
        display_width_mode="chars",
    )


def caption_display_width(text: str, profile: CaptionLocaleProfile) -> float:
    """Measure line length in chars (Latin) or full-width display units (CJK=1.0, ASCII=0.5)."""
    if profile.display_width_mode == "chars":
        return float(len(text))
    return sum(1.0 if _is_fullwidth_display_char(ch) else 0.5 for ch in text)


def join_caption_tokens(tokens: Sequence[str], profile: CaptionLocaleProfile) -> str:
    """Join caption tokens using space mode or CJK smart no-phantom-space mode."""
    if not tokens:
        return ""
    if profile.join_mode == "space":
        return " ".join(tokens)
    parts: list[str] = [tokens[0]]
    for tok in tokens[1:]:
        if _needs_cjk_smart_space(parts[-1], tok):
            parts.append(" ")
        parts.append(tok)
    return "".join(parts)


def _tokenize_cjk_fallback_text(text: str) -> list[str]:
    """Segment CJK text into char-level tokens while preserving intact ASCII/math runs."""
    tokens: list[str] = []
    for match in _CJK_CAPTION_TOKEN_RE.finditer(text):
        tok = match.group(0).strip()
        if tok:
            tokens.append(tok)
    return tokens


def _break_oversize_token(
    token: str,
    max_len: int,
    *,
    profile: CaptionLocaleProfile | None = None,
) -> list[str]:
    if profile is None or profile.display_width_mode == "chars":
        if len(token) <= max_len:
            return [token]
        return [token[i : i + max_len] for i in range(0, len(token), max_len)]
    if caption_display_width(token, profile) <= max_len + 1e-9:
        return [token]
    pieces: list[str] = []
    buf: list[str] = []
    cur_w = 0.0
    for ch in token:
        w = 1.0 if _is_fullwidth_display_char(ch) else 0.5
        if buf and cur_w + w > max_len + 1e-9:
            pieces.append("".join(buf))
            buf = [ch]
            cur_w = w
        else:
            buf.append(ch)
            cur_w += w
    if buf:
        pieces.append("".join(buf))
    return pieces


def wrap_caption_lines(
    words: list[str],
    *,
    max_line_len: int | None = None,
    max_lines: int = CAPTION_MAX_LINES,
    locale: str | None = None,
) -> tuple[str, ...] | None:
    """Wrap ``words`` into at most ``max_lines`` balanced lines obeying locale width & kinsoku.

    Preserves 100% bit-identical legacy output for English / Latin locales (``locale=None`` or
    ``en-*``/``es-*``/``fr-*``/``pt-*``/``de-*``). Returns ``None`` if ``words`` cannot fit cleanly.
    """
    if not words:
        return ()

    profile = resolve_caption_locale_profile(locale, words)
    eff_max_len = profile.max_line_len if max_line_len is None else int(max_line_len)

    # Exact legacy path for Latin / English — 100% bit-identical output
    if profile.join_mode == "space" and profile.display_width_mode == "chars":
        joined = " ".join(words)
        if len(joined) <= eff_max_len:
            return (joined,)
        if max_lines < 2 or len(words) < 2:
            return None

        best_split: tuple[float, int] | None = None
        half = len(joined) / 2.0
        for split_idx in range(1, len(words)):
            line1 = " ".join(words[:split_idx])
            line2 = " ".join(words[split_idx:])
            if len(line1) <= eff_max_len and len(line2) <= eff_max_len:
                imbalance = abs(len(line1) - half)
                punct_bonus = -6.0 if line1 and line1[-1] in ".?!;:,—" else 0.0
                orphan_penalty = (
                    8.0
                    if (len(words) - split_idx == 1 and len(line2) <= 5 and len(words) >= 4)
                    else 0.0
                )
                score = imbalance + punct_bonus + orphan_penalty
                if best_split is None or score < best_split[0]:
                    best_split = (score, split_idx)

        if best_split is None:
            return None
        idx = best_split[1]
        return (" ".join(words[:idx]), " ".join(words[idx:]))

    # CJK / Korean display-width-aware + kinsoku-guarded wrapping path
    joined = join_caption_tokens(words, profile)
    total_w = caption_display_width(joined, profile)
    if total_w <= eff_max_len + 1e-9:
        return (joined,)
    if max_lines < 2 or len(words) < 2:
        return None

    best_cjk_split: tuple[float, int] | None = None
    half_w = total_w / 2.0
    for split_idx in range(1, len(words)):
        line1 = join_caption_tokens(words[:split_idx], profile)
        line2 = join_caption_tokens(words[split_idx:], profile)
        if profile.kinsoku_line_start and line2 and line2[0] in profile.kinsoku_line_start:
            continue
        w1 = caption_display_width(line1, profile)
        w2 = caption_display_width(line2, profile)
        if w1 <= eff_max_len + 1e-9 and w2 <= eff_max_len + 1e-9:
            imbalance = abs(w1 - half_w)
            punct_bonus = -6.0 if line1 and line1[-1] in profile.clause_punct else 0.0
            if profile.join_mode == "cjk_smart":
                orphan_penalty = 4.0 if (w2 <= 2.0 and total_w >= 8.0) else 0.0
            else:
                orphan_penalty = (
                    6.0 if (len(words) - split_idx == 1 and w2 <= 3.0 and len(words) >= 4) else 0.0
                )
            score = imbalance + punct_bonus + orphan_penalty
            if best_cjk_split is None or score < best_cjk_split[0]:
                best_cjk_split = (score, split_idx)

    if best_cjk_split is None:
        return None
    idx = best_cjk_split[1]
    return (
        join_caption_tokens(words[:idx], profile),
        join_caption_tokens(words[idx:], profile),
    )


def _beat_caption_word_stream(
    beat: ReconciledBeat,
    global_scene_start_s: float,
    *,
    locale: str | None = None,
) -> list[tuple[str, float, float]]:
    """Return ``[(text, global_start_s, global_end_s), ...]`` strictly from ``caption_text``."""
    sp_start = global_scene_start_s + beat.effective_speech_start_s
    sp_end = global_scene_start_s + beat.effective_speech_end_s
    if beat.caption_words:
        raw_items = [
            (
                cw.text,
                max(sp_start, min(sp_end, global_scene_start_s + cw.start_s)),
                max(sp_start, min(sp_end, global_scene_start_s + cw.end_s)),
            )
            for cw in beat.caption_words
            if cw.text.strip()
        ]
        profile = resolve_caption_locale_profile(locale, [item[0] for item in raw_items])
    else:
        profile = resolve_caption_locale_profile(locale, [beat.caption_text])
        if profile.join_mode == "cjk_smart":
            tokens = _tokenize_cjk_fallback_text(beat.caption_text)
        else:
            tokens = [t for t in beat.caption_text.split() if t]
        if not tokens:
            return []
        step = max(0.01, (sp_end - sp_start) / len(tokens))
        raw_items = [
            (tok, sp_start + i * step, sp_start + (i + 1) * step) for i, tok in enumerate(tokens)
        ]

    # Guard against any pathological single token > profile.max_line_len
    normalized: list[tuple[str, float, float]] = []
    for tok, s, e in raw_items:
        pieces = _break_oversize_token(tok, profile.max_line_len, profile=profile)
        if len(pieces) == 1:
            normalized.append((tok, s, max(s, e)))
        else:
            step = (max(s, e) - s) / len(pieces)
            for k, piece in enumerate(pieces):
                normalized.append((piece, s + k * step, s + (k + 1) * step))
    return normalized


def build_caption_cues(
    timeline: ReconciledTimeline,
    *,
    locale: str | None = None,
) -> list[CaptionCue]:
    """Segment synchronized captions strictly within each beat's active speech window."""
    cues: list[CaptionCue] = []

    for rs in timeline.scenes:
        g_scene_start = rs.global_start_s
        for beat in rs.beats:
            tokens = _beat_caption_word_stream(beat, g_scene_start, locale=locale)
            if not tokens:
                continue

            profile = resolve_caption_locale_profile(locale, [t[0] for t in tokens])
            eff_locale = (
                locale
                if locale is not None
                else (profile.locale if profile.display_width_mode != "chars" else None)
            )
            beat_sp_start = g_scene_start + beat.effective_speech_start_s
            beat_sp_end = g_scene_start + beat.effective_speech_end_s
            cur_words: list[tuple[str, float, float]] = []

            def _flush(
                buf: list[tuple[str, float, float]],
                cap_start_s: float,
                cap_end_s: float,
                _profile: CaptionLocaleProfile = profile,
                _eff_locale: str | None = eff_locale,
            ) -> None:
                if not buf:
                    return
                texts = [t[0] for t in buf]
                lines = wrap_caption_lines(texts, locale=_eff_locale)
                if lines is None:
                    # Fallback greedy split guarantees <=max_line_len, <=2 lines, respecting kinsoku
                    mid = max(1, len(texts) // 2)
                    if (
                        _profile.kinsoku_line_start
                        and mid < len(texts)
                        and texts[mid][0] in _profile.kinsoku_line_start
                    ):
                        if mid + 1 < len(texts):
                            mid += 1
                        elif mid > 1:
                            mid -= 1
                    _flush(buf[:mid], cap_start_s, cap_end_s, _profile, _eff_locale)
                    _flush(buf[mid:], cap_start_s, cap_end_s, _profile, _eff_locale)
                    return
                s = max(cap_start_s, min(cap_end_s, buf[0][1]))
                e = min(cap_end_s, max(s + 0.05, buf[-1][2]))
                if e - s < 0.05:
                    s = max(cap_start_s, e - 0.05)
                cues.append(CaptionCue(index=len(cues) + 1, start_s=s, end_s=e, lines=lines))

            for tok, s, e in tokens:
                if not cur_words:
                    cur_words = [(tok, s, e)]
                    continue

                prev_tok, _, prev_e = cur_words[-1]
                gap = s - prev_e
                cand_words = [w[0] for w in cur_words] + [tok]
                cand_dur = e - cur_words[0][1]
                cur_dur = prev_e - cur_words[0][1]
                if profile.display_width_mode == "chars":
                    cur_chars = len(" ".join(w[0] for w in cur_words))
                    punct_break = (
                        prev_tok[-1] in ".?!;" and (cur_dur >= 1.5 or cur_chars >= 36)
                    ) or (prev_tok[-1] in ",:—" and (cur_dur >= 2.6 or cur_chars >= 52))
                else:
                    cur_width = caption_display_width(
                        join_caption_tokens([w[0] for w in cur_words], profile),
                        profile,
                    )
                    sent_thresh = 16.0 if profile.join_mode == "cjk_smart" else 20.0
                    clause_thresh = 24.0 if profile.join_mode == "cjk_smart" else 30.0
                    punct_break = (
                        prev_tok[-1] in "。？！.?!；;"
                        and (cur_dur >= 1.5 or cur_width >= sent_thresh)
                    ) or (
                        prev_tok[-1] in "、,:—…" and (cur_dur >= 2.6 or cur_width >= clause_thresh)
                    )

                # Must break on natural pause, max duration, or 2-line fit failure
                fit_lines = wrap_caption_lines(cand_words, locale=eff_locale)
                must_break = (
                    gap >= CAPTION_GAP_SPLIT_S
                    or cand_dur > CAPTION_MAX_DURATION_S
                    or fit_lines is None
                )

                if must_break or punct_break:
                    # Kinsoku guard across cue boundaries: never strand trailing punctuation at cue start
                    if (
                        profile.kinsoku_line_start
                        and tok
                        and tok[0] in profile.kinsoku_line_start
                        and len(cur_words) >= 2
                        and cur_words[-1][0]
                        and cur_words[-1][0][0] not in profile.kinsoku_line_start
                    ):
                        _flush(cur_words[:-1], beat_sp_start, beat_sp_end)
                        cur_words = [cur_words[-1], (tok, s, e)]
                    else:
                        _flush(cur_words, beat_sp_start, beat_sp_end)
                        cur_words = [(tok, s, e)]
                else:
                    cur_words.append((tok, s, e))

            _flush(cur_words, beat_sp_start, beat_sp_end)

    # Enforce strict monotonicity & non-overlap without extending across scene/beat boundaries
    final_cues: list[CaptionCue] = []
    for idx, cue in enumerate(cues):
        start_s = cue.start_s
        end_s = cue.end_s
        if final_cues and start_s < final_cues[-1].end_s:
            start_s = final_cues[-1].end_s
        if idx + 1 < len(cues) and end_s > cues[idx + 1].start_s:
            end_s = cues[idx + 1].start_s
        if end_s <= start_s:
            end_s = start_s + 0.05
        final_cues.append(
            CaptionCue(
                index=len(final_cues) + 1,
                start_s=round(start_s, 3),
                end_s=round(end_s, 3),
                lines=cue.lines,
            )
        )
    return final_cues


def _format_srt_ts(seconds: float) -> str:
    ms_total = max(0, round(seconds * 1000))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1_000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def _format_vtt_ts(seconds: float) -> str:
    ms_total = max(0, round(seconds * 1000))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1_000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d}.{ms:03d}"


def write_captions(cues: list[CaptionCue], srt_path: Path, vtt_path: Path) -> None:
    """Write synchronized UTF-8 (no BOM) ``captions.srt`` and ``captions.vtt``."""
    srt_path.parent.mkdir(parents=True, exist_ok=True)
    srt_blocks: list[str] = []
    vtt_blocks: list[str] = ["WEBVTT", ""]

    for cue in cues:
        body = "\n".join(cue.lines)
        srt_blocks.append(
            f"{cue.index}\n{_format_srt_ts(cue.start_s)} --> {_format_srt_ts(cue.end_s)}\n{body}"
        )
        vtt_blocks.append(
            f"{_format_vtt_ts(cue.start_s)} --> {_format_vtt_ts(cue.end_s)}\n{body}\n"
        )

    srt_content = ("\n\n".join(srt_blocks) + "\n") if srt_blocks else ""
    vtt_content = "\n".join(vtt_blocks)
    if not vtt_content.endswith("\n"):
        vtt_content += "\n"

    srt_path.write_text(srt_content, encoding="utf-8", newline="\n")
    vtt_path.write_text(vtt_content, encoding="utf-8", newline="\n")


def _escape_ffmetadata(value: str) -> str:
    cleaned = value.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    for ch in ("\\", "=", ";", "#"):
        cleaned = cleaned.replace(ch, f"\\{ch}")
    return cleaned


def build_chapters(timeline: ReconciledTimeline) -> list[ChapterMarker]:
    """Group adjacent scenes sharing ``chapter_marker_label`` into GOP-aligned chapters."""
    markers: list[ChapterMarker] = []
    for rs in timeline.scenes:
        label = (rs.scene.chapter_marker_label or rs.scene.title).strip()
        if markers and markers[-1].title == label:
            prev = markers[-1]
            markers[-1] = ChapterMarker(
                title=prev.title,
                start_frame=prev.start_frame,
                end_frame=rs.global_end_frame,
                start_ms=round(prev.start_frame * 1000 / timeline.fps),
                end_ms=round(rs.global_end_frame * 1000 / timeline.fps),
            )
        else:
            markers.append(
                ChapterMarker(
                    title=label,
                    start_frame=rs.global_start_frame,
                    end_frame=rs.global_end_frame,
                    start_ms=round(rs.global_start_frame * 1000 / timeline.fps),
                    end_ms=round(rs.global_end_frame * 1000 / timeline.fps),
                )
            )
    return markers


def write_ffmetadata(title: str, chapters: list[ChapterMarker], path: Path) -> None:
    """Write ``FFMETADATA1`` chapter marker file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        ";FFMETADATA1",
        f"title={_escape_ffmetadata(title)}",
    ]
    for ch in chapters:
        lines.extend(
            [
                "[CHAPTER]",
                "TIMEBASE=1/1000",
                f"START={ch.start_ms}",
                f"END={ch.end_ms}",
                f"title={_escape_ffmetadata(ch.title)}",
            ]
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------
# Stage 4b: YouTube Publish Pack (`05_output/youtube_publish_pack.md`)
# ---------------------------------------------------------------------------

YOUTUBE_MIN_CHAPTER_S = 10.0
YOUTUBE_FULL_LECTURE_MIN_S = 300.0
YOUTUBE_MIN_CHAPTER_COUNT = 3
YOUTUBE_MAX_TITLE_LEN = 100

_YT_SPOKEN_NUM_PAT = (
    r"(?:"
    r"\d+"
    r"|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:[-\s](?:one|two|three|four|five|six|seven|eight|nine))?"
    r"|(?:ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)"
    r"|(?:one|two|three|four|five|six|seven|eight|nine)"
    r")"
)
_YT_VOCAL_TAG_RE = re.compile(r"<(?:short pause|breath|chuckle)>", re.IGNORECASE)
_YT_CHAPTER_PREFIX_RE = re.compile(
    rf"^\s*(?:chapter\s+{_YT_SPOKEN_NUM_PAT}|ch\.?\s*\d+)\s*[:\-–—|]*\s*",
    re.IGNORECASE,
)
_YT_CHAPTER_PAREN_RE = re.compile(
    rf"\s*[\(\[]\s*(?:chapter\s+{_YT_SPOKEN_NUM_PAT}|ch\.?\s*\d+)\s*[\)\]]\s*",
    re.IGNORECASE,
)
_YT_CHAPTER_INLINE_RE = re.compile(
    rf"\b(?:chapter\s+{_YT_SPOKEN_NUM_PAT}|ch\.?\s*\d+)\b\s*[:\-–—|]*",
    re.IGNORECASE,
)
_YT_LATEX_FRAC_RE = re.compile(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}")
_YT_LATEX_SQRT_RE = re.compile(r"\\sqrt\s*\{([^{}]*)\}")
_YT_LATEX_WRAP_RE = re.compile(
    r"\\(?:text|mathrm|mathbf|mathit|mathsf|mathcal|mathbb|operatorname|boldsymbol)\s*\{([^{}]*)\}"
)
_YT_LATEX_FORMAT_NOOP_RE = re.compile(
    r"\\(?:left|right|big|Big|bigg|Bigg|quad|qquad|displaystyle|textstyle)\b"
)
_YT_LATEX_SYMBOL_MAP: dict[str, str] = {
    "times": "×",
    "cdot": "·",
    "leq": "≤",
    "le": "≤",
    "geq": "≥",
    "ge": "≥",
    "neq": "≠",
    "ne": "≠",
    "approx": "≈",
    "pm": "±",
    "infty": "∞",
    "to": "→",
    "rightarrow": "→",
    "leftarrow": "←",
    "leftrightarrow": "↔",
    "Rightarrow": "⇒",
}
_YT_LATEX_CMD_RE = re.compile(r"\\([A-Za-z]+)")
_YT_SUPERSCRIPT_DIGITS: dict[str, str] = {
    "0": "⁰",
    "1": "¹",
    "2": "²",
    "3": "³",
    "4": "⁴",
    "5": "⁵",
    "6": "⁶",
    "7": "⁷",
    "8": "⁸",
    "9": "⁹",
}


def format_youtube_timestamp(start_ms: int, *, include_hours: bool = False) -> str:
    """Format a millisecond offset as a YouTube chapter timestamp (``MM:SS`` or ``H:MM:SS``)."""
    total_seconds = max(0, int(start_ms)) // 1000
    if include_hours or total_seconds >= 3600:
        hrs, rem = divmod(total_seconds, 3600)
        mins, secs = divmod(rem, 60)
        return f"{hrs}:{mins:02d}:{secs:02d}"
    mins, secs = divmod(total_seconds, 60)
    return f"{mins:02d}:{secs:02d}"


def validate_youtube_chapters(
    chapters: Sequence[ChapterMarker],
    total_duration_s: float,
) -> tuple[list[ChapterMarker], list[str]]:
    """Validate YouTube chapter markers against YouTube Help 9884579 constraints.

    Guarantees entry 0 starts at ``0 ms`` (``00:00``), preserves exact
    ``ReconciledTimeline`` frame-aligned start times for all chapters, warns on
    any chapter shorter than ``10.0s``, and warns when fewer than 3 chapters
    exist on full lectures (``>= 300.0s``).
    """
    warnings: list[str] = []
    total_ms = max(0, round(float(total_duration_s) * 1000))
    include_hours = total_duration_s >= 3600.0 or any(ch.start_ms >= 3_600_000 for ch in chapters)

    if not chapters:
        warnings.append("No chapters provided; synthesized default 00:00 chapter.")
        validated = [
            ChapterMarker(
                title="Introduction",
                start_frame=0,
                end_frame=0,
                start_ms=0,
                end_ms=total_ms,
            )
        ]
    else:
        validated = list(chapters)
        first = validated[0]
        if first.start_ms != 0 or first.start_frame != 0:
            warnings.append(
                f"YouTube chapters must start at 00:00; adjusted first chapter "
                f"{first.title!r} start_ms from {first.start_ms} to 0."
            )
            validated[0] = ChapterMarker(
                title=first.title,
                start_frame=0,
                end_frame=first.end_frame,
                start_ms=0,
                end_ms=first.end_ms,
            )

    for idx, ch in enumerate(validated):
        if idx > 0 and ch.start_ms <= validated[idx - 1].start_ms:
            warnings.append(
                f"YouTube chapter {ch.title!r} start_ms ({ch.start_ms}) is not strictly "
                f"after previous chapter start_ms ({validated[idx - 1].start_ms})."
            )
        if ch.end_ms > ch.start_ms:
            dur_ms = ch.end_ms - ch.start_ms
        elif idx + 1 < len(validated):
            dur_ms = max(0, validated[idx + 1].start_ms - ch.start_ms)
        else:
            dur_ms = max(0, total_ms - ch.start_ms)
        dur_s = dur_ms / 1000.0
        if dur_s < YOUTUBE_MIN_CHAPTER_S:
            ts = format_youtube_timestamp(ch.start_ms, include_hours=include_hours)
            warnings.append(
                f"YouTube chapter {ch.title!r} at {ts} is {dur_s:.1f}s "
                f"(< {YOUTUBE_MIN_CHAPTER_S:.1f}s YouTube minimum chapter length)."
            )

    if (
        total_duration_s >= YOUTUBE_FULL_LECTURE_MIN_S
        and len(validated) < YOUTUBE_MIN_CHAPTER_COUNT
    ):
        warnings.append(
            f"YouTube requires at least {YOUTUBE_MIN_CHAPTER_COUNT} chapters for seek-bar "
            f"chapters; found {len(validated)} chapter(s) across {total_duration_s:.1f}s lecture."
        )

    return validated, warnings


def _strip_raw_latex(text: str) -> str:
    """Convert any raw LaTeX/math syntax into clean plain prose for YouTube metadata."""
    cleaned = text.replace("$$", "").replace("$", "")
    # Unwrap \text{...}, \mathrm{...}, \frac{a}{b}, \sqrt{x} iteratively for simple nesting
    for _ in range(3):
        cleaned = _YT_LATEX_WRAP_RE.sub(r"\1", cleaned)
        cleaned = _YT_LATEX_FRAC_RE.sub(r"(\1) / (\2)", cleaned)
        cleaned = _YT_LATEX_SQRT_RE.sub(r"sqrt(\1)", cleaned)
    cleaned = _YT_LATEX_FORMAT_NOOP_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\\[,;:! ]", " ", cleaned)

    def _replace_cmd(match: re.Match[str]) -> str:
        cmd = match.group(1)
        return _YT_LATEX_SYMBOL_MAP.get(cmd, cmd)

    cleaned = _YT_LATEX_CMD_RE.sub(_replace_cmd, cleaned)
    cleaned = cleaned.replace("\\", "")
    # Clean superscripts and subscripts before removing braces
    cleaned = re.sub(
        r"\^\{?([0-9])\}?",
        lambda m: _YT_SUPERSCRIPT_DIGITS.get(m.group(1), m.group(1)),
        cleaned,
    )
    cleaned = re.sub(r"\^\{?([A-Za-z0-9+-]+)\}?", r" to the \1", cleaned)
    cleaned = re.sub(r"([A-Za-z])_\{?([0-9]+)\}?", r"\1\2", cleaned)
    cleaned = re.sub(r"([A-Za-z])_\{?([A-Za-z][A-Za-z0-9]*)\}?", r"\1 \2", cleaned)
    cleaned = cleaned.replace("{", "").replace("}", "").replace("^", "").replace("_", " ")
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned


def _sanitize_standalone_text(text: str) -> str:
    """Strip anchor/vocal tags, raw LaTeX, and ``Chapter N`` / ``Ch. N`` leaks."""
    cleaned = schemas.strip_anchor_tags(text)
    cleaned = _YT_VOCAL_TAG_RE.sub(" ", cleaned)
    cleaned = _strip_raw_latex(cleaned)
    cleaned = _YT_CHAPTER_PAREN_RE.sub(" ", cleaned)
    cleaned = _YT_CHAPTER_PREFIX_RE.sub("", cleaned)
    cleaned = _YT_CHAPTER_INLINE_RE.sub("", cleaned)
    cleaned = re.sub(r"[\r\n]+", " ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    cleaned = cleaned.strip(" :-–—|")
    return cleaned


def _truncate_youtube_title(title: str, max_len: int = YOUTUBE_MAX_TITLE_LEN) -> str:
    text = re.sub(r"\s{2,}", " ", title).strip()
    if len(text) <= max_len:
        return text
    cut = text[: max_len - 1].rsplit(" ", 1)[0].rstrip(" :-–—,;")
    return f"{cut}…" if cut else text[: max_len - 1] + "…"


def _extract_youtube_key_concepts(storyboard: schemas.DirectorStoryboard) -> list[str]:
    """Collect deduplicated plain-text key concepts with zero raw LaTeX."""
    seen: set[str] = set()
    concepts: list[str] = []

    def _push(raw: str) -> None:
        item = _sanitize_standalone_text(raw)
        key = item.lower()
        if item and key not in seen:
            seen.add(key)
            concepts.append(item)

    for scene in storyboard.scenes:
        for term in scene.new_technical_terms:
            _push(term)
    for entry in storyboard.symbol_palette.values():
        meaning = _sanitize_standalone_text(entry.meaning)
        spoken = _sanitize_standalone_text(entry.spoken_as)
        if meaning and spoken and spoken.lower() not in meaning.lower():
            _push(f"{meaning} ({spoken})")
        elif meaning:
            _push(meaning)
        elif spoken:
            _push(spoken)
    if not concepts:
        for scene in storyboard.scenes:
            _push(scene.title)
    return concepts[:10]


def _build_youtube_title_candidates(
    core_title: str,
    key_concepts: Sequence[str],
    running_example: str,
) -> list[str]:
    """Build 3 distinct standalone YouTube-safe title candidates (zero ``Chapter N`` leaks)."""
    lead_concept = next(
        (c for c in key_concepts if c.lower() not in core_title.lower()),
        key_concepts[0] if key_concepts else "",
    )
    second_concept = next(
        (c for c in key_concepts if c != lead_concept and c.lower() not in core_title.lower()),
        "",
    )

    raw_candidates: list[str] = []
    if lead_concept and len(core_title) + len(lead_concept) + 22 <= YOUTUBE_MAX_TITLE_LEN:
        raw_candidates.append(f"{core_title}: {lead_concept} Explained Visually")
    else:
        raw_candidates.append(f"{core_title} — Visual Intuition")

    if lead_concept and second_concept:
        raw_candidates.append(f"How {lead_concept} & {second_concept} Really Work")
    elif lead_concept:
        raw_candidates.append(f"Why {lead_concept} Matters in {core_title}")
    else:
        raw_candidates.append(f"Understanding {core_title} from First Principles")

    if (
        running_example
        and len(running_example) <= 45
        and running_example.lower() not in core_title.lower()
    ):
        raw_candidates.append(f"{core_title} Explained Through {running_example}")
    else:
        raw_candidates.append(f"The Visual Intuition Behind {core_title}")

    fallbacks = [
        f"{core_title} — Visual Deep Dive",
        f"Building Intuition for {core_title}",
        f"{core_title}: Step-by-Step Visual Breakdown",
    ]
    candidates: list[str] = []
    seen: set[str] = set()
    for raw in [*raw_candidates, *fallbacks]:
        clean = _truncate_youtube_title(_sanitize_standalone_text(raw))
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            candidates.append(clean)
        if len(candidates) == 3:
            break
    return candidates


def _extract_first_pause_and_ponder(
    storyboard: schemas.DirectorStoryboard,
    timeline: ReconciledTimeline,
    *,
    include_hours: bool,
) -> tuple[str | None, str | None]:
    """Return ``(clean_prompt, timestamp_str)`` for the first ``pause_and_ponder=True`` beat."""
    beat_time_ms: dict[str, int] = {}
    for rs in timeline.scenes:
        for rb in rs.beats:
            beat_time_ms[rb.beat_id] = max(
                0, round((rs.global_start_s + rb.effective_timeline_start_s) * 1000)
            )

    for scene in storyboard.scenes:
        for beat in scene.beats:
            if beat.audio_track.pause_and_ponder:
                raw_text = beat.audio_track.caption_text.strip() or beat.audio_track.spoken_text
                prompt = _sanitize_standalone_text(raw_text)
                if prompt:
                    ts_ms = beat_time_ms.get(beat.beat_id)
                    ts_str = (
                        format_youtube_timestamp(ts_ms, include_hours=include_hours)
                        if ts_ms is not None
                        else None
                    )
                    return prompt, ts_str
    return None, None


def _write_text_atomic(path: Path, content: str) -> Path:
    """Atomically write UTF-8 text to ``path`` via tmp file + ``fsync`` + ``os.replace``."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if content and not content.endswith("\n"):
        content += "\n"
    tmp_path = target.with_name(f"{target.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def _load_book_attribution(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
) -> dict[str, str] | None:
    """Resolve optional book/author attribution from ``book_memory.json`` or ``chapter_knowledge.json``."""
    attribution: dict[str, str] = {}

    book_memory_candidates: list[Path] = []
    proj_path = workspace / "project.json"
    if proj_path.is_file():
        try:
            proj = schemas.load_project_manifest(proj_path)
            book_memory_candidates.append((workspace / proj.book_memory_path).resolve())
        except (OSError, ValueError, ValidationError):
            pass
    default_bm = (workspace.parent / "book_memory.json").resolve()
    if default_bm not in book_memory_candidates:
        book_memory_candidates.append(default_bm)

    for bm_path in book_memory_candidates:
        if not bm_path.is_file():
            continue
        try:
            bm = schemas.load_book_memory(bm_path)
            if bm.book_title.strip():
                attribution["book_title"] = bm.book_title.strip()
            if bm.authors:
                attribution["authors"] = ", ".join(a.strip() for a in bm.authors if a.strip())
            break
        except (OSError, ValueError, ValidationError):
            continue

    if "book_title" not in attribution:
        ck_path = workspace / "01_ingested" / "chapter_knowledge.json"
        if ck_path.is_file():
            try:
                ck_data = json.loads(ck_path.read_text(encoding="utf-8"))
                bt = str(ck_data.get("book_title") or "").strip()
                if bt:
                    attribution["book_title"] = bt
            except (OSError, ValueError, json.JSONDecodeError):
                pass

    return attribution or None


def write_youtube_publish_pack(
    storyboard: schemas.DirectorStoryboard,
    timeline: ReconciledTimeline,
    chapters: Sequence[ChapterMarker],
    path: Path,
    *,
    quality: Literal["final", "draft"] = "final",
    book_attribution: Mapping[str, str] | None = None,
    loudness_info: Mapping[str, Any] | None = None,
) -> Path:
    """Atomically write ``05_output/youtube_publish_pack.md`` with YouTube-ready chapters & metadata."""
    validated_chapters, chapter_warnings = validate_youtube_chapters(
        chapters, timeline.total_duration_s
    )
    include_hours = timeline.total_duration_s >= 3600.0 or any(
        ch.start_ms >= 3_600_000 for ch in validated_chapters
    )

    core_title = _sanitize_standalone_text(storyboard.title)
    if not core_title:
        for scene in storyboard.scenes:
            candidate = _sanitize_standalone_text(scene.title)
            if candidate:
                core_title = candidate
                break
    if not core_title:
        core_title = "Visual Concept Explainer"

    running_example = _sanitize_standalone_text(storyboard.running_example)
    key_concepts = _extract_youtube_key_concepts(storyboard)
    title_candidates = _build_youtube_title_candidates(core_title, key_concepts, running_example)

    # Opening 2-sentence standalone hook summary
    if running_example:
        if running_example[-1] in ".!?":
            hook_s1 = (
                f"{running_example} This visual lecture unpacks {core_title} from first principles."
            )
        else:
            hook_s1 = (
                f"Starting with {running_example}, this visual lecture builds intuition for "
                f"{core_title} from the ground up."
            )
    else:
        hook_s1 = (
            f"This visual lecture builds deep intuition for {core_title} from first principles."
        )

    if key_concepts:
        preview_concepts = ", ".join(key_concepts[:3])
        hook_s2 = (
            f"Step by step, we connect concrete examples to the core ideas behind "
            f"{preview_concepts}."
        )
    else:
        hook_s2 = (
            "Step by step, we move from a concrete puzzle to clear visual intuition and formalism."
        )

    chapter_lines = [
        f"{format_youtube_timestamp(ch.start_ms, include_hours=include_hours)} "
        f"{' '.join(ch.title.split())}"
        for ch in validated_chapters
    ]
    concept_lines = [f"- {concept}" for concept in key_concepts] or [f"- {core_title}"]

    # Source Attribution block (the ONLY permitted location for book/author credit)
    attr_lines: list[str] = []
    if book_attribution:
        book_title = (
            book_attribution.get("book_title")
            or book_attribution.get("title")
            or book_attribution.get("book")
            or ""
        ).strip()
        authors = (book_attribution.get("authors") or book_attribution.get("author") or "").strip()
        publisher = (book_attribution.get("publisher") or "").strip()
        year = (book_attribution.get("year") or "").strip()
        url = (book_attribution.get("url") or "").strip()
        note = (book_attribution.get("note") or "").strip()

        if book_title and authors:
            line = f'Adapted from concepts in "{book_title}" by {authors}.'
        elif book_title:
            line = f'Adapted from concepts in "{book_title}".'
        elif authors:
            line = f"Adapted from source material by {authors}."
        else:
            line = f"Adapted from source material in `{storyboard.book_id}`."
        attr_lines.append(line)
        pub_parts = [p for p in (publisher, year) if p]
        if pub_parts:
            attr_lines.append(f"Publication: {', '.join(pub_parts)}")
        if url:
            attr_lines.append(f"Reference: {url}")
        if note:
            attr_lines.append(note)
        known_keys = {
            "book_title",
            "title",
            "book",
            "authors",
            "author",
            "publisher",
            "year",
            "url",
            "note",
        }
        for k, v in book_attribution.items():
            if k not in known_keys and str(v).strip():
                attr_lines.append(f"{k}: {str(v).strip()}")
    else:
        attr_lines.append(
            f"Adapted from source material in `{storyboard.book_id}` "
            "(add book title, author(s), and publisher link here before publishing)."
        )

    description_lines = [
        f"{hook_s1} {hook_s2}",
        "",
        "Chapters:",
        *chapter_lines,
        "",
        "Key Concepts:",
        *concept_lines,
        "",
        "Source Attribution:",
        *attr_lines,
        "",
        "<!-- CTL_SPEC3_EXPLORABLE_LINK -->",
        "<!-- CTL_SPEC3_SHORTS_LINKS -->",
    ]

    # Pinned Comment Draft from first pause_and_ponder=True beat
    ponder_prompt, ponder_ts = _extract_first_pause_and_ponder(
        storyboard, timeline, include_hours=include_hours
    )
    if ponder_prompt:
        ts_prefix = f"Pause & Ponder ({ponder_ts}): " if ponder_ts else "Pause & Ponder: "
        pinned_comment = (
            f"{ts_prefix}{ponder_prompt}\n"
            "Drop your prediction or reasoning in the replies before jumping ahead!"
        )
    else:
        pinned_comment = (
            f"Which visual step or intuition clicked most for you in this breakdown of "
            f"{core_title}? Share your questions or edge cases below!"
        )

    # Upload Verification Checklist metadata
    total_dur_fmt = format_youtube_timestamp(
        round(timeline.total_duration_s * 1000), include_hours=include_hours
    )
    zero_ts = format_youtube_timestamp(0, include_hours=include_hours)
    quality_note = (
        "final (1080p30 — release candidate)"
        if quality == "final"
        else "draft (480p15 — preview only; re-assemble with --quality final before uploading)"
    )

    lufs_summary = "Target -14.0 LUFS / -1.0 dBTP (verify with two-pass loudnorm in final mode)"
    if loudness_info:
        mode = str(loudness_info.get("mode") or "")
        pass2 = loudness_info.get("pass2")
        target_lufs_val = loudness_info.get("target_lufs")
        target_tp_val = loudness_info.get("target_tp")
        if isinstance(pass2, Mapping) and "output_i" in pass2:
            out_i = pass2.get("output_i")
            out_tp = pass2.get("output_tp", target_tp_val)
            lufs_summary = f"Measured {out_i} LUFS / {out_tp} dBTP ({mode})"
        elif target_lufs_val is not None:
            lufs_summary = f"Target {target_lufs_val} LUFS / {target_tp_val} dBTP ({mode})"

    chapters_status = (
        f"{len(validated_chapters)} chapter(s), starts at `{zero_ts}`, 0 warnings"
        if not chapter_warnings
        else f"{len(validated_chapters)} chapter(s), starts at `{zero_ts}`, "
        f"{len(chapter_warnings)} warning(s) — review warnings above"
    )
    duration_line = (
        f"> **Total Duration:** `{total_dur_fmt}` ({timeline.total_duration_s:.2f}s, "
        f"{timeline.total_frames} frames @ {timeline.fps} fps)"
    )

    md_lines: list[str] = [
        f"# YouTube Publish Pack — {core_title}",
        "",
        f"> **Render Quality:** `{quality}` — {quality_note}",
        duration_line,
        "",
        "## 1. Title Candidates",
        "",
        *(f"{idx}. {cand}" for idx, cand in enumerate(title_candidates, start=1)),
        "",
        "## 2. Copy-Paste YouTube Description",
        "",
        "```text",
        *description_lines,
        "```",
        "",
    ]

    if chapter_warnings:
        md_lines.extend(
            [
                "### YouTube Chapter Warnings",
                "",
                *(f"- {w}" for w in chapter_warnings),
                "",
            ]
        )

    md_lines.extend(
        [
            "## 3. Pinned Comment Draft",
            "",
            "```text",
            pinned_comment,
            "```",
            "",
            "## 4. Upload Verification Checklist",
            "",
            f"- [ ] **Quality:** `{quality}` (`05_output/lecture_{quality}.mp4`)",
            f"- [ ] **Duration:** `{total_dur_fmt}` ({timeline.total_duration_s:.2f}s)",
            f"- [ ] **Audio Loudness (LUFS):** {lufs_summary}",
            "- [ ] **Caption Sidecars:** Upload `05_output/captions.vtt` (or `05_output/captions.srt`) in YouTube Studio Subtitles",
            f"- [ ] **YouTube Chapters:** {chapters_status}",
            "- [ ] **Standalone Audio Check:** Confirm zero spoken/visual book, chapter, page, or study-sheet leaks; keep attribution strictly in the Source Attribution block above",
            "",
        ]
    )

    return _write_text_atomic(Path(path), "\n".join(md_lines))


# ---------------------------------------------------------------------------
# Stage 4c: Opt-In `--youtube-endscreen` Lossless Visual & Standalone Music Coda
# ---------------------------------------------------------------------------


def clamp_endscreen_duration_s(duration_s: float) -> float:
    """Clamp requested YouTube end-screen coda duration strictly into ``[10.0, 20.0]`` s."""
    return max(ENDSCREEN_MIN_DURATION_S, min(ENDSCREEN_MAX_DURATION_S, float(duration_s)))


def _discover_vertical_music_dir(workspace: Path) -> Path | None:
    """Locate ``<BOOK_DIR>/music_vertical`` (or local ``03_audio/music_vertical``) if present."""
    ws = workspace.resolve()
    candidates: list[Path] = []
    proj_path = ws / "project.json"
    if proj_path.is_file():
        try:
            proj = schemas.load_project_manifest(proj_path)
            bm_p = Path(proj.book_memory_path)
            if not bm_p.is_absolute():
                bm_p = (ws / bm_p).resolve()
            candidates.append(bm_p.parent / "music_vertical")
        except (OSError, ValueError, ValidationError):
            pass
    for fallback in (ws.parent / "music_vertical", ws / "03_audio" / "music_vertical"):
        if fallback not in candidates:
            candidates.append(fallback)
    for cand in candidates:
        if cand.is_dir():
            return cand
    return None


def _read_wav_stereo_float32(wav_path: Path) -> tuple[Any, int]:
    """Load a PCM WAV (16/24-bit mono or stereo) into float32 ``(N, 2)`` in ``[-1, 1]``."""
    import numpy as np

    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    if nframes == 0:
        return np.zeros((0, 2), dtype=np.float32), sr

    if sw == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 3:
        raw_u8 = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        vals = (
            raw_u8[:, 0].astype(np.int32)
            | (raw_u8[:, 1].astype(np.int32) << 8)
            | (raw_u8[:, 2].astype(np.int32) << 16)
        )
        vals = np.where(vals >= 0x800000, vals - 0x1000000, vals)
        data = vals.astype(np.float32) / 8388608.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width {sw} in {wav_path}")

    if nch == 1:
        stereo = np.stack([data, data], axis=1)
    else:
        stereo = data.reshape(-1, nch)[:, :2]
    return stereo, sr


def _write_wav_stereo_pcm16(
    wav_path: Path, samples: Any, sample_rate: int = MASTER_SAMPLE_RATE
) -> None:
    """Atomically write stereo float32 ``(N, 2)`` samples to 16-bit PCM WAV."""
    import numpy as np

    wav_path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = np.round(clipped * 32767.0).astype(np.int16)
    tmp_path = wav_path.with_name(f"{wav_path.stem}.tmp.{os.getpid()}.wav")
    try:
        with wave.open(str(tmp_path), "wb") as wf:
            wf.setnchannels(MASTER_CHANNELS)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm.tobytes())
        os.replace(tmp_path, wav_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def build_endscreen_music_bed(
    workspace: Path,
    lecture_music_bed_path: Path,
    *,
    lecture_samples: int,
    coda_samples: int,
    out_wav_path: Path,
) -> tuple[Path, dict[str, Any]]:
    """Extend ambient music bed across the opt-in YouTube end-screen coda (Gate 2 Hook 7.7).

    Inspects ``vertical_manifest.json["phase_locked"]`` when a book vertical stem kit exists:
      - ``phase_locked == True``: phase-aligned vertical stem splice (``stem_pause_bed.wav`` /
        ``full_arrangement.wav``) into the coda window.
      - ``phase_locked == False`` (or legacy crossfade): ``2.5s`` equal-power ``acrossfade``
        joining the lecture bed and coda stem.
    Applies a gentle ``+2.0 dB`` swell after narration ends and a ``2.5s`` exponential fade-out
    to silence, leaving ``03_audio/music_bed_48k.wav`` untouched.
    """
    import numpy as np

    total_samples = lecture_samples + coda_samples
    lecture_s = lecture_samples / float(MASTER_SAMPLE_RATE)
    coda_s = coda_samples / float(MASTER_SAMPLE_RATE)

    vertical_dir = _discover_vertical_music_dir(workspace)
    vertical_manifest: dict[str, Any] | None = None
    phase_locked = False
    coda_source: Path = lecture_music_bed_path
    coda_source_kind = "lecture_music_bed_loop"

    if vertical_dir is not None:
        manifest_path = vertical_dir / "vertical_manifest.json"
        if manifest_path.is_file():
            try:
                loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    vertical_manifest = loaded
                    phase_locked = bool(loaded.get("phase_locked", False))
            except (OSError, json.JSONDecodeError):
                vertical_manifest = None
        for stem_name in ("stem_pause_bed.wav", "full_arrangement.wav", "stem_derivation.wav"):
            cand = vertical_dir / stem_name
            if cand.is_file():
                coda_source = cand
                coda_source_kind = f"vertical:{stem_name}"
                break

    if coda_source_kind == "lecture_music_bed_loop":
        res_cand = lecture_music_bed_path.parent / "resolution.wav"
        if res_cand.is_file():
            coda_source = res_cand
            coda_source_kind = "legacy:resolution.wav"

    out_wav_path.parent.mkdir(parents=True, exist_ok=True)
    raw_ext_path = out_wav_path.with_name(f"{out_wav_path.stem}.raw.{os.getpid()}.wav")

    try:
        if phase_locked and coda_source_kind.startswith("vertical:"):
            strategy = "phase_locked_vertical"
            crossfade_s = min(0.25, max(0.05, lecture_s * 0.2), max(0.05, coda_s * 0.2))
            # Normalize stem to 48kHz stereo and phase-align to exact lecture_samples bar offset
            stem_48k_path = out_wav_path.with_name(f"{out_wav_path.stem}.stem.{os.getpid()}.wav")
            try:
                _run_cmd(
                    [
                        "ffmpeg",
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-i",
                        str(coda_source),
                        "-ar",
                        str(MASTER_SAMPLE_RATE),
                        "-ac",
                        str(MASTER_CHANNELS),
                        "-c:a",
                        "pcm_s16le",
                        str(stem_48k_path),
                    ]
                )
                base_arr, base_sr = _read_wav_stereo_float32(lecture_music_bed_path)
                if base_sr != MASTER_SAMPLE_RATE:
                    base_48k = out_wav_path.with_name(f"{out_wav_path.stem}.base.{os.getpid()}.wav")
                    try:
                        _run_cmd(
                            [
                                "ffmpeg",
                                "-y",
                                "-hide_banner",
                                "-loglevel",
                                "error",
                                "-i",
                                str(lecture_music_bed_path),
                                "-ar",
                                str(MASTER_SAMPLE_RATE),
                                "-ac",
                                str(MASTER_CHANNELS),
                                "-c:a",
                                "pcm_s16le",
                                str(base_48k),
                            ]
                        )
                        base_arr, _ = _read_wav_stereo_float32(base_48k)
                    finally:
                        base_48k.unlink(missing_ok=True)
                stem_arr, _ = _read_wav_stereo_float32(stem_48k_path)
            finally:
                stem_48k_path.unlink(missing_ok=True)

            if len(base_arr) < lecture_samples:
                pad_n = lecture_samples - len(base_arr)
                base_arr = np.vstack([base_arr, np.zeros((pad_n, 2), dtype=np.float32)])
            else:
                base_arr = base_arr[:lecture_samples]

            if len(stem_arr) == 0:
                coda_arr = np.zeros((coda_samples, 2), dtype=np.float32)
            else:
                offset = lecture_samples % len(stem_arr)
                rolled = np.concatenate([stem_arr[offset:], stem_arr[:offset]], axis=0)
                reps = (coda_samples // len(rolled)) + 2
                coda_arr = np.tile(rolled, (reps, 1))[:coda_samples]

            xfade_n = min(round(crossfade_s * MASTER_SAMPLE_RATE), lecture_samples, coda_samples)
            combined = np.zeros((total_samples, 2), dtype=np.float32)
            combined[:lecture_samples] = base_arr
            combined[lecture_samples:] = coda_arr
            if xfade_n > 1 and len(stem_arr) > 0:
                pre_off = (lecture_samples - xfade_n) % len(stem_arr)
                pre_rolled = np.concatenate([stem_arr[pre_off:], stem_arr[:pre_off]], axis=0)
                pre_reps = (xfade_n // len(pre_rolled)) + 2
                pre_stem = np.tile(pre_rolled, (pre_reps, 1))[:xfade_n]
                theta = np.linspace(0.0, math.pi / 2.0, xfade_n, dtype=np.float32)[:, None]
                combined[lecture_samples - xfade_n : lecture_samples] = base_arr[
                    lecture_samples - xfade_n : lecture_samples
                ] * np.cos(theta) + pre_stem * np.sin(theta)
        else:
            strategy = "acrossfade_2_5s"
            crossfade_s = min(
                ENDSCREEN_CROSSFADE_S,
                max(0.10, lecture_s * 0.40),
                max(0.10, coda_s * 0.40),
            )
            coda_in_dur = coda_s + crossfade_s + 0.5
            filter_expr = (
                f"[0:a]aformat=sample_fmts=fltp:sample_rates={MASTER_SAMPLE_RATE}:"
                f"channel_layouts=stereo,apad,atrim=end_sample={lecture_samples},"
                f"asetpts=PTS-STARTPTS[m0];"
                f"[1:a]aformat=sample_fmts=fltp:sample_rates={MASTER_SAMPLE_RATE}:"
                f"channel_layouts=stereo,atrim=duration={coda_in_dur:.6f},"
                f"asetpts=PTS-STARTPTS[m1];"
                f"[m0][m1]acrossfade=d={crossfade_s:.4f}:c1=qsin:c2=qsin,"
                f"apad,atrim=end_sample={total_samples}[mout]"
            )
            _run_cmd(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(lecture_music_bed_path),
                    "-stream_loop",
                    "-1",
                    "-i",
                    str(coda_source),
                    "-filter_complex",
                    filter_expr,
                    "-map",
                    "[mout]",
                    "-ar",
                    str(MASTER_SAMPLE_RATE),
                    "-ac",
                    str(MASTER_CHANNELS),
                    "-c:a",
                    "pcm_s16le",
                    str(raw_ext_path),
                ]
            )
            combined, _ = _read_wav_stereo_float32(raw_ext_path)
            if len(combined) < total_samples:
                pad_n = total_samples - len(combined)
                combined = np.vstack([combined, np.zeros((pad_n, 2), dtype=np.float32)])
            else:
                combined = combined[:total_samples]
    finally:
        raw_ext_path.unlink(missing_ok=True)

    # Apply +2.0 dB gentle swell after narration ends and 2.5s exponential fade-out to silence
    if coda_samples > 0:
        env = np.ones(coda_samples, dtype=np.float32)
        swell_gain = float(10.0 ** (ENDSCREEN_MUSIC_SWELL_DB / 20.0))
        swell_n = min(round(1.5 * MASTER_SAMPLE_RATE), max(1, coda_samples // 4))
        if swell_n > 1:
            ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, swell_n, dtype=np.float32)))
            env[:swell_n] = 1.0 + (swell_gain - 1.0) * ramp
            env[swell_n:] = swell_gain
        else:
            env[:] = swell_gain

        fade_out_s = min(ENDSCREEN_MUSIC_FADE_OUT_S, max(0.25, coda_s * 0.5))
        fade_n = min(coda_samples, max(2, round(fade_out_s * MASTER_SAMPLE_RATE)))
        u = np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
        # Exponential decay (-60 dB across fade_n) with 50ms cosine floor to exact 0.0
        exp_curve = np.exp(-6.907755 * u).astype(np.float32)
        tail_n = min(fade_n, round(0.05 * MASTER_SAMPLE_RATE))
        if tail_n > 1:
            taper = 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, tail_n, dtype=np.float32)))
            exp_curve[-tail_n:] *= taper
        exp_curve[-1] = 0.0
        env[-fade_n:] *= exp_curve

        combined[lecture_samples:total_samples] *= env[:, None]

    _write_wav_stereo_pcm16(out_wav_path, combined, MASTER_SAMPLE_RATE)
    return out_wav_path, {
        "phase_locked": phase_locked,
        "vertical_manifest_found": vertical_manifest is not None,
        "strategy": strategy,
        "crossfade_s": round(crossfade_s, 4),
        "coda_stem_source": coda_source_kind,
        "swell_db": ENDSCREEN_MUSIC_SWELL_DB,
        "fade_out_s": ENDSCREEN_MUSIC_FADE_OUT_S,
        "total_samples": total_samples,
    }


def _normalize_coda_mp4_to_quality_profile(
    src_mp4: Path,
    out_mp4: Path,
    *,
    quality: Literal["final", "draft"],
    coda_frames: int,
) -> None:
    """Normalize a raw coda MP4 to exact ``QUALITY_PROFILES[quality]`` stream parity."""
    prof = _ENDSCREEN_QUALITY_PROFILES[quality]
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_mp4.with_name(f"{out_mp4.stem}.norm.{os.getpid()}.mp4")
    vf = (
        f"scale={prof['width']}:{prof['height']}:flags=bicubic,"
        f"fps={prof['fps']},setsar=1,format=yuv420p,"
        "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv,"
        "setpts=PTS-STARTPTS"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src_mp4),
        "-vf",
        vf,
        "-frames:v",
        str(coda_frames),
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-level:v",
        str(prof["level"]),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(prof["fps"]),
        "-fps_mode",
        "cfr",
        "-crf",
        str(prof["ffmpeg_crf"]),
        "-preset",
        str(prof["ffmpeg_preset"]),
        "-g",
        str(prof["gop"]),
        "-keyint_min",
        str(prof["gop"]),
        "-sc_threshold",
        "0",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-video_track_timescale",
        str(prof["timescale"]),
        "-an",
        "-movflags",
        "+faststart",
        str(tmp_mp4),
    ]
    try:
        _run_cmd(cmd)
        os.replace(tmp_mp4, out_mp4)
    except BaseException:
        tmp_mp4.unlink(missing_ok=True)
        raise


def _coerce_assemble_theme(
    theme: Any | None = None,
    *,
    workspace: Path | None = None,
) -> dict[str, Any]:
    """Resolve active V6 ``ThemeManifest`` dict for end-screen codas and fallback grading."""
    plugin_root = Path(__file__).resolve().parents[3]
    if theme is not None:
        if isinstance(theme, str):
            return ctl_tokens.load_theme_dict(theme, plugin_root=plugin_root)
        if hasattr(theme, "model_dump"):
            return dict(theme.model_dump(mode="json"))
        if isinstance(theme, Mapping) and "surfaces" in theme and "postprod" in theme:
            return dict(theme)
    return ctl_tokens.resolve_theme_dict(workspace, plugin_root=plugin_root)


def _generate_pure_ffmpeg_themed_coda(
    out_mp4: Path,
    *,
    quality: Literal["final", "draft"],
    coda_frames: int,
    theme: Any | None = None,
    workspace: Path | None = None,
) -> None:
    """Deterministic pure-FFmpeg themed backdrop coda matching ``QUALITY_PROFILES[quality]``."""
    resolved_theme = _coerce_assemble_theme(theme, workspace=workspace)
    canvas_hex = "0x" + str(resolved_theme["surfaces"]["canvas_bg"]).strip().lstrip("#").upper()
    fade_hex = "0x" + str(resolved_theme["postprod"]["edge_dip_hex"]).strip().lstrip("#").upper()

    prof = _ENDSCREEN_QUALITY_PROFILES[quality]
    fps = int(prof["fps"])
    dur_s = coda_frames / float(fps)
    fade_d = min(2.0, max(0.5, dur_s * 0.2))
    fade_st = max(0.0, dur_s - fade_d)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_mp4.with_name(f"{out_mp4.stem}.ff.{os.getpid()}.mp4")
    vf = (
        f"fade=t=in:st=0:d=0.6:color={fade_hex},"
        f"fade=t=out:st={fade_st:.4f}:d={fade_d:.4f}:color={fade_hex},"
        "setsar=1,format=yuv420p,"
        "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c={canvas_hex}:s={prof['width']}x{prof['height']}:r={fps}:d={dur_s + 0.5:.4f}",
        "-vf",
        vf,
        "-frames:v",
        str(coda_frames),
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-level:v",
        str(prof["level"]),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-fps_mode",
        "cfr",
        "-crf",
        str(prof["ffmpeg_crf"]),
        "-preset",
        str(prof["ffmpeg_preset"]),
        "-g",
        str(prof["gop"]),
        "-keyint_min",
        str(prof["gop"]),
        "-sc_threshold",
        "0",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-video_track_timescale",
        str(prof["timescale"]),
        "-an",
        "-movflags",
        "+faststart",
        str(tmp_mp4),
    ]
    try:
        _run_cmd(cmd)
        os.replace(tmp_mp4, out_mp4)
    except BaseException:
        tmp_mp4.unlink(missing_ok=True)
        raise


def build_youtube_endscreen_coda(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
    *,
    quality: Literal["final", "draft"],
    duration_s: float = ENDSCREEN_DEFAULT_DURATION_S,
    out_mp4: Path,
    prefer_playwright: bool = True,
    theme: Any | None = None,
) -> tuple[VideoStreamProbe, dict[str, Any]]:
    """Build a stream-parity YouTube end-screen visual coda via lazy Playwright or pure FFmpeg.

    Strictly defers any ``render_assets`` / Jinja2 / Playwright imports to this function body so
    ``assemble.py`` remains 100% offline with zero top-level browser dependencies.
    """
    resolved_theme = _coerce_assemble_theme(theme, workspace=workspace)
    tokens_dict = ctl_tokens.compile_tokens_dict(resolved_theme)
    tokens_css = ctl_tokens.render_css_variables(tokens_dict)

    prof = _ENDSCREEN_QUALITY_PROFILES[quality]
    fps = int(prof["fps"])
    clamped_s = clamp_endscreen_duration_s(duration_s)
    coda_frames = max(1, round(clamped_s * fps))
    actual_dur_s = coda_frames / float(fps)

    # Sanitize quiet domain-level header (zero "Chapter N" / "Ch. N" leaks!)
    coda_title = _sanitize_standalone_text(storyboard.title) or "Visual Concept Explainer"
    key_concepts = _extract_youtube_key_concepts(storyboard)
    domain_kicker = (key_concepts[0] if key_concepts else "VISUAL LECTURE")[:40].upper()

    renderer_used = "ffmpeg_themed_fallback"
    playwright_error: str | None = None

    if prefer_playwright:
        raw_mp4 = out_mp4.with_name(f"{out_mp4.stem}.pw_raw.{os.getpid()}.mp4")
        try:
            # Strictly lazy/deferred imports — NEVER at module top level!
            import jinja2
            import render_assets

            tpl_dir = Path(__file__).resolve().parent.parent / "templates" / "motion"
            tpl_path = tpl_dir / "youtube_endscreen_coda.html"
            if not tpl_path.is_file():
                raise FileNotFoundError(f"Missing end-screen template: {tpl_path}")

            plugin_root = Path(__file__).resolve().parents[3]
            fonts_dir = plugin_root / "assets" / "fonts"
            font_uris: dict[str, str] = {}
            if fonts_dir.is_dir():
                for ttf in fonts_dir.glob("*.ttf"):
                    font_uris[ttf.name] = f"{render_assets.CTL_VIRTUAL_ORIGIN}/fonts/{ttf.name}"

            env = jinja2.Environment(
                loader=jinja2.FileSystemLoader(str(tpl_dir)),
                autoescape=True,
            )
            tpl = env.get_template("youtube_endscreen_coda.html")
            html = tpl.render(
                width_px=int(prof["width"]),
                height_px=int(prof["height"]),
                font_uris=font_uris,
                theme=resolved_theme,
                tokens=tokens_dict,
                tokens_css=tokens_css,
                spec={
                    "title": coda_title,
                    "domain_kicker": domain_kicker,
                    "duration_s": actual_dur_s,
                    "accent_hex": str(resolved_theme["accents"]["primary"]),
                },
            )
            with render_assets.PlaywrightCardRenderer() as renderer:
                renderer.render_motion(
                    html,
                    width_px=int(prof["width"]),
                    height_px=int(prof["height"]),
                    fps=fps,
                    duration_s=actual_dur_s,
                    keyframe_t_s=min(2.0, actual_dur_s * 0.25),
                    out_mp4=raw_mp4,
                    out_keyframe_png=None,
                    expected_anchors=[],
                    tokens=tokens_dict,
                    workspace_dir=workspace,
                    fonts_dir=fonts_dir if fonts_dir.is_dir() else None,
                    ffmpeg_crf=int(prof["ffmpeg_crf"]),
                    ffmpeg_preset=str(prof["ffmpeg_preset"]),
                    ffmpeg_gop=int(prof["gop"]),
                )
            _normalize_coda_mp4_to_quality_profile(
                raw_mp4,
                out_mp4,
                quality=quality,
                coda_frames=coda_frames,
            )
            renderer_used = "playwright_motion_normalized"
        except Exception as exc:  # noqa: BLE001
            playwright_error = str(exc)
            logger.info(
                "Falling back to deterministic pure-FFmpeg themed end-screen coda: %s",
                playwright_error,
            )
        finally:
            raw_mp4.unlink(missing_ok=True)

    if renderer_used != "playwright_motion_normalized":
        _generate_pure_ffmpeg_themed_coda(
            out_mp4,
            quality=quality,
            coda_frames=coda_frames,
            theme=resolved_theme,
        )

    coda_probe = probe_video_clip(out_mp4, expected_fps=fps)
    meta: dict[str, Any] = {
        "enabled": True,
        "theme_id": str(resolved_theme["theme_id"]),
        "duration_s": round(actual_dur_s, 6),
        "frames": coda_probe.nb_frames,
        "fps": fps,
        "quality": quality,
        "renderer": renderer_used,
        "header_title": coda_title,
        "safe_docks_1080p": ENDSCREEN_SAFE_DOCKS_1080P,
        "narration_silent_during_coda": True,
    }
    if playwright_error:
        meta["playwright_fallback_reason"] = playwright_error
    return coda_probe, meta


# ---------------------------------------------------------------------------
# Stage 5: Stream Parity Gate, Lossless `-c:v copy` Concat & Post-Mux Verify
# ---------------------------------------------------------------------------


def _escape_concat_path(path: Path) -> str:
    return path.resolve().as_posix().replace("'", r"'\''")


def check_stream_parity(
    timeline: ReconciledTimeline,
    *,
    extra_clips: Sequence[VideoStreamProbe] = (),
) -> tuple[bool, list[str]]:
    """Verify all scene MP4s (and any optional coda clips) share identical stream parameters."""
    reasons: list[str] = []
    if not timeline.scenes:
        return False, ["No scenes in timeline."]

    ref = timeline.scenes[0].video_probe

    def _check_probe(label: str, p: VideoStreamProbe) -> None:
        if p.codec_name != "h264":
            reasons.append(f"{label}: codec={p.codec_name!r} (expected 'h264')")
        if p.pix_fmt != "yuv420p":
            reasons.append(f"{label}: pix_fmt={p.pix_fmt!r} (expected 'yuv420p')")
        if (p.width, p.height) != (ref.width, ref.height):
            reasons.append(f"{label}: resolution {p.width}x{p.height} != {ref.width}x{ref.height}")
        if p.profile != ref.profile:
            reasons.append(f"{label}: profile={p.profile!r} != {ref.profile!r}")
        if p.r_frame_rate != ref.r_frame_rate:
            reasons.append(f"{label}: r_frame_rate={p.r_frame_rate!r} != {ref.r_frame_rate!r}")
        if p.time_base != ref.time_base:
            reasons.append(f"{label}: time_base={p.time_base!r} != {ref.time_base!r}")
        if p.color_primaries != ref.color_primaries:
            reasons.append(
                f"{label}: color_primaries={p.color_primaries!r} != {ref.color_primaries!r}"
            )

    for rs in timeline.scenes:
        sid = rs.scene.scene_id
        if rs.render_meta is not None and not rs.render_meta.color_graded:
            reasons.append(f"{sid}: render_meta.color_graded is False")
        _check_probe(sid, rs.video_probe)

    for idx, extra_p in enumerate(extra_clips):
        _check_probe(f"extra_clip_{idx}({extra_p.path.name})", extra_p)

    return len(reasons) == 0, reasons


def _scene_needs_color_grade(rs: ReconciledScene) -> bool:
    """Return True if a scene has verified metadata stating it was NOT yet color-graded."""
    return rs.render_meta is not None and not rs.render_meta.color_graded


def build_fallback_video_filtergraph(
    timeline: ReconciledTimeline,
    *,
    extra_clip_count: int = 0,
    theme: Any | None = None,
    workspace: Path | None = None,
    saturation_boost: float | None = None,
) -> str:
    """Build per-input FFmpeg filtergraph normalizing streams and grading ONLY ungraded clips."""
    resolved_theme = _coerce_assemble_theme(theme, workspace=workspace)
    sat = (
        float(saturation_boost)
        if saturation_boost is not None
        else float(resolved_theme["postprod"]["saturation_boost"])
    )
    apply_sat = abs(sat - 1.0) > 1e-4
    target_w, target_h = (1920, 1080) if timeline.quality == "final" else (854, 480)
    n_scenes = len(timeline.scenes)
    total_clips = n_scenes + max(0, int(extra_clip_count))
    parts: list[str] = []
    for idx, rs in enumerate(timeline.scenes):
        grade_prefix = (
            f"eq=saturation={sat:.2f}," if (_scene_needs_color_grade(rs) and apply_sat) else ""
        )
        out_pad = "vout" if total_clips == 1 else f"v{idx}"
        parts.append(
            f"[{idx}:v]{grade_prefix}"
            f"scale={target_w}:{target_h}:flags=bicubic,"
            f"fps={timeline.fps},setsar=1,format=yuv420p,"
            f"setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv,"
            f"setpts=PTS-STARTPTS[{out_pad}]"
        )
    for extra_idx in range(max(0, int(extra_clip_count))):
        idx = n_scenes + extra_idx
        out_pad = "vout" if total_clips == 1 else f"v{idx}"
        parts.append(
            f"[{idx}:v]"
            f"scale={target_w}:{target_h}:flags=bicubic,"
            f"fps={timeline.fps},setsar=1,format=yuv420p,"
            f"setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv,"
            f"setpts=PTS-STARTPTS[{out_pad}]"
        )
    if total_clips > 1:
        v_inputs = "".join(f"[v{idx}]" for idx in range(total_clips))
        parts.append(f"{v_inputs}concat=n={total_clips}:v=1:a=0[vout]")
    return ";".join(parts)


def mux_final_mp4(
    workspace: Path,
    timeline: ReconciledTimeline,
    master_audio_path: Path,
    ffmetadata_path: Path,
    captions_srt_path: Path,
    output_mp4_path: Path,
    *,
    has_captions: bool,
    extra_video_clips: Sequence[VideoStreamProbe] = (),
) -> tuple[bool, list[str]]:
    """Run lossless ``-c:v copy`` concat & mux (or per-clip normalizing fallback)."""
    output_mp4_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = workspace / "05_output" / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    parity_ok, fallback_reasons = check_stream_parity(timeline, extra_clips=extra_video_clips)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    all_video_paths = [rs.video_probe.path for rs in timeline.scenes] + [
        p.path for p in extra_video_clips
    ]

    if parity_ok:
        concat_list = tmp_dir / "concat_list.txt"
        concat_list.write_text(
            "\n".join(f"file '{_escape_concat_path(vp)}'" for vp in all_video_paths) + "\n",
            encoding="utf-8",
        )
        cmd.extend(
            [
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-i",
                str(master_audio_path),
                "-i",
                str(ffmetadata_path),
            ]
        )
        if has_captions:
            cmd.extend(["-i", str(captions_srt_path)])

        cmd.extend(["-map", "0:v:0", "-map", "1:a:0"])
        if has_captions:
            cmd.extend(["-map", "3:s:0"])
        cmd.extend(["-map_metadata", "2", "-map_chapters", "2", "-c:v", "copy"])
    else:
        logger.warning(
            "Stream parity check failed (%s); using defensive per-clip normalizing transcode.",
            "; ".join(fallback_reasons),
        )
        for vp in all_video_paths:
            cmd.extend(["-i", str(vp)])
        n_clips = len(all_video_paths)
        audio_idx = n_clips
        meta_idx = n_clips + 1
        sub_idx = n_clips + 2

        cmd.extend(["-i", str(master_audio_path), "-i", str(ffmetadata_path)])
        if has_captions:
            cmd.extend(["-i", str(captions_srt_path)])

        video_fg = build_fallback_video_filtergraph(
            timeline,
            extra_clip_count=len(extra_video_clips),
            workspace=workspace,
        )
        timescale = 30000 if timeline.quality == "final" else 15000
        level = "4.1" if timeline.quality == "final" else "3.1"

        cmd.extend(["-filter_complex", video_fg, "-map", "[vout]", "-map", f"{audio_idx}:a:0"])
        if has_captions:
            cmd.extend(["-map", f"{sub_idx}:s:0"])
        cmd.extend(
            [
                "-map_metadata",
                str(meta_idx),
                "-map_chapters",
                str(meta_idx),
                "-r",
                str(timeline.fps),
                "-fps_mode",
                "cfr",
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "18",
                "-profile:v",
                "high",
                "-level:v",
                level,
                "-pix_fmt",
                "yuv420p",
                "-g",
                str(timeline.fps * 2),
                "-keyint_min",
                str(timeline.fps * 2),
                "-sc_threshold",
                "0",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-colorspace",
                "bt709",
                "-color_range",
                "tv",
                "-video_track_timescale",
                str(timescale),
            ]
        )

    cmd.extend(["-c:a", "copy", "-metadata:s:a:0", "language=eng"])
    if has_captions:
        cmd.extend(
            [
                "-c:s",
                "mov_text",
                "-metadata:s:s:0",
                "language=eng",
                "-metadata:s:s:0",
                "title=English",
            ]
        )

    use_inner_tmp = ".tmp." not in output_mp4_path.name
    mux_target = (
        output_mp4_path.with_name(f"{output_mp4_path.stem}.tmp.{os.getpid()}.mp4")
        if use_inner_tmp
        else output_mp4_path
    )
    cmd.extend(["-movflags", "+faststart", str(mux_target)])

    try:
        _run_cmd(cmd)
        if use_inner_tmp:
            os.replace(mux_target, output_mp4_path)
    except BaseException:
        if use_inner_tmp:
            mux_target.unlink(missing_ok=True)
        raise
    return parity_ok, fallback_reasons


def verify_muxed_output(
    output_mp4_path: Path,
    timeline: ReconciledTimeline,
    *,
    expect_captions: bool,
) -> dict[str, Any]:
    """Run post-mux ``ffprobe`` integrity gate on the final mastered MP4."""
    proc = _run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_chapters",
            "-show_format",
            str(output_mp4_path),
        ]
    )
    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    chapters = data.get("chapters") or []

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    s_stream = next((s for s in streams if s.get("codec_type") == "subtitle"), None)

    errors: list[str] = []
    if v_stream is None:
        errors.append("Missing video stream.")
    if a_stream is None:
        errors.append("Missing audio stream.")
    if expect_captions and (s_stream is None or s_stream.get("codec_name") != "mov_text"):
        errors.append("Missing mov_text subtitle stream.")
    if len(chapters) < 1:
        errors.append("Expected at least 1 embedded chapter marker.")

    v_dur = float(v_stream.get("duration") or 0.0) if v_stream else 0.0
    a_dur = float(a_stream.get("duration") or 0.0) if a_stream else 0.0
    sync_delta = abs(v_dur - a_dur)
    if sync_delta > 0.15:
        errors.append(
            f"A/V duration mismatch ({sync_delta:.4f}s > 0.15s): video={v_dur:.4f}s, "
            f"audio={a_dur:.4f}s."
        )

    if v_stream is not None:
        if v_stream.get("codec_name") != "h264":
            errors.append(f"Unexpected video codec: {v_stream.get('codec_name')!r}")
        if v_stream.get("pix_fmt") != "yuv420p":
            errors.append(f"Unexpected pix_fmt: {v_stream.get('pix_fmt')!r}")
    if a_stream is not None:
        if a_stream.get("codec_name") != "aac":
            errors.append(f"Unexpected audio codec: {a_stream.get('codec_name')!r}")
        if int(a_stream.get("sample_rate") or 0) != MASTER_SAMPLE_RATE:
            errors.append(f"Unexpected audio sample_rate: {a_stream.get('sample_rate')!r}")
        if int(a_stream.get("channels") or 0) != MASTER_CHANNELS:
            errors.append(f"Unexpected audio channels: {a_stream.get('channels')!r}")

    if errors:
        raise RuntimeError("Post-mux integrity check failed: " + "; ".join(errors))

    return {
        "video_codec": v_stream.get("codec_name") if v_stream else None,
        "width": int(v_stream.get("width") or 0) if v_stream else 0,
        "height": int(v_stream.get("height") or 0) if v_stream else 0,
        "r_frame_rate": v_stream.get("r_frame_rate") if v_stream else None,
        "pix_fmt": v_stream.get("pix_fmt") if v_stream else None,
        "video_duration_s": round(v_dur, 6),
        "audio_codec": a_stream.get("codec_name") if a_stream else None,
        "audio_sample_rate": int(a_stream.get("sample_rate") or 0) if a_stream else 0,
        "audio_channels": int(a_stream.get("channels") or 0) if a_stream else 0,
        "audio_duration_s": round(a_dur, 6),
        "av_sync_delta_s": round(sync_delta, 6),
        "subtitle_codec": s_stream.get("codec_name") if s_stream else None,
        "chapters_count": len(chapters),
    }


def _compute_global_pacing_summary(timeline: ReconciledTimeline) -> dict[str, Any]:
    total_words = 0
    active_speech_s = 0.0
    for rs in timeline.scenes:
        for beat in rs.beats:
            total_words += (
                len(beat.words)
                if beat.words
                else len(re.sub(r"<[^>]+>", " ", beat.spoken_text).split())
            )
            active_speech_s += max(0.0, beat.effective_speech_end_s - beat.effective_speech_start_s)
    total_dur = timeline.total_duration_s
    silence_s = max(0.0, total_dur - active_speech_s)
    return {
        "spoken_words": total_words,
        "total_duration_s": round(total_dur, 6),
        "active_speech_s": round(active_speech_s, 6),
        "silence_s": round(silence_s, 6),
        "silence_ratio": round(silence_s / total_dur, 6) if total_dur > 0 else 0.0,
        "overall_wpm": round(total_words / (total_dur / 60.0), 2) if total_dur > 0 else 0.0,
        "active_wpm": round(total_words / (active_speech_s / 60.0), 2)
        if active_speech_s > 0
        else 0.0,
    }


def _update_project_manifest_after_assembly(
    workspace: Path,
    *,
    quality: Literal["final", "draft"],
    output_mp4_path: Path,
    timeline: ReconciledTimeline,
    music_bed_path: Path | None,
    target_lufs: float,
    enable_sfx: bool = True,
    youtube_endscreen_s: float | None = None,
) -> None:
    proj_path = workspace / "project.json"
    if not proj_path.is_file():
        return
    try:
        proj = schemas.load_project_manifest(proj_path)
    except (OSError, ValueError, ValidationError) as exc:
        logger.warning("Skipping project.json assembly update: %s", exc)
        return

    now = datetime.now(UTC)
    music_cfg_hash = schemas.canonical_sha256(
        {
            "music_enabled": music_bed_path is not None,
            "music_bed_sha256": (
                schemas.file_sha256_or_none(music_bed_path) if music_bed_path is not None else None
            ),
        }
    )
    expected_tier = "final_1080p30" if quality == "final" else "draft_480p15"
    # Backward-compatible DAG hash guard (v4_plan_verified.md §2.2 & Spec 2 §5.1):
    # Only include sfx_events_hashes & enable_sfx when at least one scene has sfx_events.json
    # so pre-V4 workspaces preserve bit-identical v1.0 assembly input hashes.
    # When ambient_clips is empty, hash bare sfx_events.json identically to V4/V5.1;
    # when ambient_clips is non-empty, fold referenced ambient WAV SHA-256s for reactivity.
    sfx_hashes: list[tuple[str, str | None]] = []
    for rs in timeline.scenes:
        sid = rs.scene.scene_id
        sfx_json = workspace / "04_scenes" / sid / "sfx_events.json"
        sfx_sha = schemas.file_sha256_or_none(sfx_json)
        if sfx_sha is not None:
            try:
                sfx_man = schemas.SfxEventManifest.model_validate_json(
                    sfx_json.read_text(encoding="utf-8")
                )
                if sfx_man.ambient_clips:
                    amb_wav_hashes = []
                    for clip in sfx_man.ambient_clips:
                        wav_p = _resolve_ambient_wav_path(
                            clip.wav_path, workspace=workspace, scene_id=sid
                        )
                        amb_wav_hashes.append(
                            [
                                clip.asset_id,
                                schemas.file_sha256_or_none(wav_p) if wav_p is not None else None,
                            ]
                        )
                    sfx_sha = schemas.canonical_sha256(
                        {"sfx_events_json": sfx_sha, "ambient_wavs": amb_wav_hashes}
                    )
            except (OSError, ValueError, ValidationError):
                pass
        sfx_hashes.append((sid, sfx_sha))

    extra_hash_kwargs: dict[str, Any] = {}
    if any(h is not None for _, h in sfx_hashes):
        extra_hash_kwargs["sfx_events_hashes"] = sfx_hashes
        extra_hash_kwargs["enable_sfx"] = enable_sfx
    if youtube_endscreen_s is not None and youtube_endscreen_s > 0.0:
        extra_hash_kwargs["youtube_endscreen_s"] = youtube_endscreen_s

    input_hash = schemas.compute_assembly_input_hash(
        scene_mp4_hashes=[
            (
                rs.scene.scene_id,
                rs.render_meta.mp4_sha256
                if rs.render_meta is not None and rs.render_meta.quality == expected_tier
                else schemas.file_sha256(rs.video_probe.path),
            )
            for rs in timeline.scenes
        ],
        audio_manifest_hashes=[
            (
                rs.scene.scene_id,
                schemas.file_sha256_or_none(
                    workspace / "03_audio" / f"{rs.scene.scene_id}_audio_manifest.json"
                ),
            )
            for rs in timeline.scenes
        ],
        beat_offset_hashes=[
            (
                rs.scene.scene_id,
                schemas.file_sha256_or_none(
                    workspace / "04_scenes" / rs.scene.scene_id / "actual_beat_offsets.json"
                ),
            )
            for rs in timeline.scenes
        ],
        music_cfg_hash=music_cfg_hash,
        target_lufs=target_lufs,
        quality=quality,
        **extra_hash_kwargs,
    )
    rel_out = output_mp4_path.resolve().relative_to(workspace.resolve()).as_posix()
    stage_rec = schemas.StageRecord(
        status="done",
        input_hash=input_hash,
        output_hash=schemas.file_sha256(output_mp4_path),
        artifact_path=rel_out,
        updated_at=now,
        error_message=None,
    )
    if quality == "final":
        proj.stages.assembly_final = stage_rec
    else:
        proj.stages.assembly_draft = stage_rec
    proj.updated_at = now
    schemas.save_project_manifest(proj, proj_path)


# ---------------------------------------------------------------------------
# End-to-End Orchestrator & CLI
# ---------------------------------------------------------------------------


def assemble_lecture(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
    *,
    quality: Literal["final", "draft"] = "final",
    no_music: bool = False,
    no_ponder_chime: bool = False,
    no_sfx: bool = False,
    target_lufs: float = -14.0,
    target_tp: float = -1.0,
    target_lra: float = 11.0,
    strict_timing: bool = False,
    fast_draft: bool = False,
    dry_run: bool = False,
    caption_locale: str | None = None,
    youtube_endscreen: bool = False,
    endscreen_duration_s: float = ENDSCREEN_DEFAULT_DURATION_S,
    endscreen_prefer_playwright: bool = True,
) -> dict[str, Any]:
    """Execute Stages 0-5 of FFmpeg mastering and lossless MP4 assembly."""
    t0 = time.monotonic()
    timeline = build_reconciled_timeline(
        workspace,
        storyboard,
        quality=quality,
        strict_timing=strict_timing,
    )
    use_soxr = detect_soxr_support()
    music_bed_candidate = workspace / "03_audio" / "music_bed_48k.wav"
    music_bed_path = (
        None if no_music else (music_bed_candidate if music_bed_candidate.is_file() else None)
    )
    enable_sfx = _resolve_enable_sfx(workspace, no_sfx=no_sfx)
    enable_ponder_chime = not no_ponder_chime

    out_dir = workspace / "05_output"
    out_dir.mkdir(parents=True, exist_ok=True)
    output_mp4_name = "lecture_final.mp4" if quality == "final" else "lecture_draft.mp4"
    output_mp4_path = out_dir / output_mp4_name
    srt_path = out_dir / "captions.srt"
    vtt_path = out_dir / "captions.vtt"
    ffmeta_path = out_dir / "chapters.ffmetadata"
    publish_pack_path = out_dir / "youtube_publish_pack.md"
    report_path = out_dir / "assembly_report.json"

    cues = build_caption_cues(timeline, locale=caption_locale)
    chapters = build_chapters(timeline)

    clamped_endscreen_s = (
        clamp_endscreen_duration_s(endscreen_duration_s) if youtube_endscreen else None
    )
    planned_coda_frames = (
        round(clamped_endscreen_s * timeline.fps) if clamped_endscreen_s is not None else 0
    )

    if dry_run:
        parity_ok, fallback_reasons = check_stream_parity(timeline)
        dry_report: dict[str, Any] = {
            "schema_version": "1.0",
            "dry_run": True,
            "quality": quality,
            "fps": timeline.fps,
            "total_frames": timeline.total_frames + planned_coda_frames,
            "total_duration_s": round(
                (timeline.total_frames + planned_coda_frames) / float(timeline.fps), 6
            ),
            "use_soxr": use_soxr,
            "music_enabled": music_bed_path is not None,
            "sfx_enabled": enable_sfx,
            "stream_parity_ok": parity_ok,
            "fallback_reasons": fallback_reasons,
            "chapters_count": len(chapters),
            "captions_count": len(cues),
            "warnings": timeline.warnings,
            "overrun_audit": timeline.overrun_audit,
        }
        if youtube_endscreen and clamped_endscreen_s is not None:
            dry_report["youtube_endscreen"] = {
                "enabled": True,
                "duration_s": round(planned_coda_frames / float(timeline.fps), 6),
                "frames": planned_coda_frames,
                "safe_docks_1080p": ENDSCREEN_SAFE_DOCKS_1080P,
            }
        return dry_report

    # Stage 1: Frame-locked per-scene voice stems & voice master concat
    voice_master_path, voice_placements = render_scene_voice_stems_and_concat(
        workspace,
        timeline,
        use_soxr=use_soxr,
    )

    # Stage 2: Optional D-minor micro-SFX & ambient clips bus, vocal conditioning, music ducking
    if enable_sfx or _workspace_has_ambient_clips(workspace, timeline):
        sfx_bus_path, sfx_stats = build_sfx_bus_wav(
            workspace,
            timeline,
            enable_sfx=enable_sfx,
            enable_ponder_chime=enable_ponder_chime,
        )
    else:
        (workspace / "03_audio" / "sfx_bus_48k.wav").unlink(missing_ok=True)
        sfx_bus_path = None
        sfx_stats = {
            "events_total": 0,
            "events_mixed": 0,
            "scene_sfx_events_mixed": 0,
            "ponder_chimes_mixed": 0,
            "ponder_chimes_deduped": 0,
            "events_dropped_refractory": 0,
            "events_dropped_density": 0,
            "events_dropped_rate_limit": 0,
            "ambient_clips_total": 0,
            "ambient_clips_mixed": 0,
            "ambient_clips_dropped_narration_overlap": 0,
            "sfx_bus_path": None,
        }

    # Optional Stage 4c: YouTube End-Screen lossless visual coda + standalone music coda
    extra_video_clips: list[VideoStreamProbe] = []
    endscreen_meta: dict[str, Any] | None = None
    effective_music_bed_path = music_bed_path
    total_master_samples = timeline.total_samples
    effective_endscreen_s: float | None = None
    coda_frames = 0

    if youtube_endscreen and clamped_endscreen_s is not None:
        tmp_dir = out_dir / ".tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        coda_mp4_path = tmp_dir / f"youtube_endscreen_coda_{quality}.mp4"
        coda_probe, endscreen_meta = build_youtube_endscreen_coda(
            workspace,
            storyboard,
            quality=quality,
            duration_s=clamped_endscreen_s,
            out_mp4=coda_mp4_path,
            prefer_playwright=endscreen_prefer_playwright,
        )
        coda_frames = coda_probe.nb_frames
        coda_samples = coda_frames * timeline.samples_per_frame
        effective_endscreen_s = coda_frames / float(timeline.fps)
        total_master_samples = timeline.total_samples + coda_samples
        extra_video_clips.append(coda_probe)

        if music_bed_path is not None and music_bed_path.is_file():
            ext_music_path = tmp_dir / f"music_bed_endscreen_{quality}_48k.wav"
            effective_music_bed_path, music_coda_meta = build_endscreen_music_bed(
                workspace,
                music_bed_path,
                lecture_samples=timeline.total_samples,
                coda_samples=coda_samples,
                out_wav_path=ext_music_path,
            )
            endscreen_meta["music_coda"] = music_coda_meta
        else:
            endscreen_meta["music_coda"] = {"enabled": False, "strategy": "silent"}

    pre_master_path = mix_pre_master(
        workspace,
        timeline,
        voice_master_path,
        music_bed_path=effective_music_bed_path,
        enable_ponder_chime=enable_ponder_chime,
        sfx_bus_path=sfx_bus_path,
        total_samples_override=total_master_samples if youtube_endscreen else None,
    )

    # Stage 3: Two-pass linear loudnorm -> master_audio.m4a
    master_audio_path = workspace / "03_audio" / "master_audio.m4a"
    loudness_info = run_two_pass_loudnorm(
        pre_master_path,
        master_audio_path,
        target_lufs=target_lufs,
        target_tp=target_tp,
        target_lra=target_lra,
        fast_draft=(fast_draft and quality == "draft"),
    )

    # Stage 4: Captions, FFMETADATA1 chapters & YouTube Publish Pack
    write_captions(cues, srt_path, vtt_path)
    write_ffmetadata(storyboard.title, chapters, ffmeta_path)
    write_youtube_publish_pack(
        storyboard,
        timeline,
        chapters,
        publish_pack_path,
        quality=quality,
        book_attribution=_load_book_attribution(workspace, storyboard),
        loudness_info=loudness_info,
    )

    # Stage 5: Stream parity gate -> atomic mux to tmp -> verify -> os.replace
    tmp_mp4 = output_mp4_path.with_name(f"{output_mp4_path.stem}.tmp.{os.getpid()}.mp4")
    tmp_mp4.unlink(missing_ok=True)
    try:
        used_stream_copy, fallback_reasons = mux_final_mp4(
            workspace,
            timeline,
            master_audio_path,
            ffmeta_path,
            srt_path,
            tmp_mp4,
            has_captions=len(cues) > 0,
            extra_video_clips=extra_video_clips,
        )

        probe_summary = verify_muxed_output(
            tmp_mp4,
            timeline,
            expect_captions=len(cues) > 0,
        )
        os.replace(tmp_mp4, output_mp4_path)
    except BaseException:
        tmp_mp4.unlink(missing_ok=True)
        raise

    total_frames_out = timeline.total_frames + coda_frames
    total_duration_out = total_frames_out / float(timeline.fps)
    elapsed = round(time.monotonic() - t0, 3)
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "quality": quality,
        "output_mp4": output_mp4_path.resolve().relative_to(workspace.resolve()).as_posix(),
        "captions_srt": srt_path.resolve().relative_to(workspace.resolve()).as_posix(),
        "captions_vtt": vtt_path.resolve().relative_to(workspace.resolve()).as_posix(),
        "chapters_ffmetadata": ffmeta_path.resolve().relative_to(workspace.resolve()).as_posix(),
        "youtube_publish_pack": publish_pack_path.resolve()
        .relative_to(workspace.resolve())
        .as_posix(),
        "used_stream_copy": used_stream_copy,
        "fallback_reasons": fallback_reasons,
        "use_soxr": use_soxr,
        "music_enabled": music_bed_path is not None,
        "ponder_chime_enabled": enable_ponder_chime,
        "sfx_enabled": enable_sfx,
        "sfx_events_mixed": sfx_stats["events_mixed"],
        "sfx_events_dropped_rate_limit": sfx_stats["events_dropped_rate_limit"],
        "sfx_telemetry": sfx_stats,
        "fps": timeline.fps,
        "samples_per_frame": timeline.samples_per_frame,
        "total_frames": total_frames_out,
        "total_duration_s": round(total_duration_out, 6),
        "probe": probe_summary,
        "loudness": loudness_info,
        "pacing_summary": _compute_global_pacing_summary(timeline),
        "voice_placements": voice_placements,
        "chapters": [
            {
                "title": ch.title,
                "start_frame": ch.start_frame,
                "end_frame": ch.end_frame,
                "start_ms": ch.start_ms,
                "end_ms": ch.end_ms,
            }
            for ch in chapters
        ],
        "captions_count": len(cues),
        "overrun_audit": timeline.overrun_audit,
        "warnings": timeline.warnings,
        "elapsed_wall_s": elapsed,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    if caption_locale is not None:
        report["caption_locale"] = caption_locale
    if endscreen_meta is not None:
        report["youtube_endscreen"] = endscreen_meta
    schemas.save_json_atomic(report_path, report)
    _update_project_manifest_after_assembly(
        workspace,
        quality=quality,
        output_mp4_path=output_mp4_path,
        timeline=timeline,
        music_bed_path=music_bed_path,
        target_lufs=target_lufs,
        enable_sfx=enable_sfx,
        youtube_endscreen_s=effective_endscreen_s,
    )
    return report


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="assemble.py",
        description="Stage 6: Overrun-reconciled FFmpeg audio mastering & lossless MP4 assembly.",
    )
    parser.add_argument(
        "--workspace", type=Path, required=True, help="Chapter workspace directory."
    )
    parser.add_argument(
        "--quality",
        choices=("final", "draft"),
        default="final",
        help="Target render quality (final=1080p30, draft=480p15).",
    )
    parser.add_argument(
        "--storyboard",
        default="02_pedagogy/director_storyboard.json",
        help="Storyboard JSON path (relative to workspace or absolute).",
    )
    parser.add_argument("--no-music", action="store_true", help="Omit music bed cleanly.")
    parser.add_argument(
        "--no-ponder-chime",
        action="store_true",
        help="Disable procedural Pause & Ponder diegetic chime.",
    )
    parser.add_argument(
        "--no-sfx",
        action="store_true",
        help="Disable D-minor studio micro-SFX bus (overrides project.config.enable_sfx).",
    )
    parser.add_argument("--target-lufs", type=float, default=-14.0, help="Target integrated LUFS.")
    parser.add_argument("--target-tp", type=float, default=-1.0, help="Target true peak dBTP.")
    parser.add_argument("--target-lra", type=float, default=11.0, help="Target loudness range LRA.")
    parser.add_argument(
        "--strict-timing",
        action="store_true",
        help="Abort with exit code 2 on severe timing overruns or video/audio frame mismatches.",
    )
    parser.add_argument(
        "--fast-draft",
        action="store_true",
        help="In draft mode, skip two-pass loudnorm and encode pre-master directly to AAC 128k.",
    )
    parser.add_argument(
        "--caption-locale",
        default=None,
        help=(
            "Optional BCP-47 caption wrapping locale (e.g. en-US, es-419, ja-JP, zh-CN, ko-KR). "
            "Omit for legacy English/auto-CJK behavior."
        ),
    )
    parser.add_argument(
        "--youtube-endscreen",
        action="store_true",
        default=False,
        help=(
            "Opt-in: append a stream-parity themed ambient visual coda (default 15.0s, "
            "zero narration, smooth music swell & exponential fade-out) for YouTube End-Screen cards."
        ),
    )
    parser.add_argument(
        "--endscreen-duration-s",
        type=float,
        default=ENDSCREEN_DEFAULT_DURATION_S,
        help="YouTube end-screen coda duration in seconds, clamped to [10.0, 20.0] (default: 15.0).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate timeline, parity, captions & chapters without invoking FFmpeg muxing.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve()

    try:
        sb_path = Path(args.storyboard)
        if not sb_path.is_absolute():
            sb_path = workspace / sb_path
        if not sb_path.is_file():
            raise AssemblyInputError(f"Storyboard not found: {sb_path}")

        storyboard = schemas.DirectorStoryboard.model_validate_json(
            sb_path.read_text(encoding="utf-8")
        )
        report = assemble_lecture(
            workspace,
            storyboard,
            quality=args.quality,
            no_music=args.no_music,
            no_ponder_chime=args.no_ponder_chime,
            no_sfx=args.no_sfx,
            target_lufs=args.target_lufs,
            target_tp=args.target_tp,
            target_lra=args.target_lra,
            strict_timing=args.strict_timing,
            fast_draft=args.fast_draft,
            dry_run=args.dry_run,
            caption_locale=args.caption_locale,
            youtube_endscreen=args.youtube_endscreen,
            endscreen_duration_s=args.endscreen_duration_s,
        )
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return EXIT_OK
    except (StrictTimingError, AssemblyInputError, ValueError, ValidationError) as exc:
        print(f"VALIDATION/TIMING ERROR: {exc}", file=sys.stderr)
        return EXIT_VALIDATION_ERROR
    except (RuntimeError, OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"RUNTIME ERROR: {exc}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
