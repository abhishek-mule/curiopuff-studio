"""Read-only media facts via ffprobe.

ffprobe is the only external binary the trust plane depends on, and it is
used purely for reading. If it is missing, :func:`probe` raises a clear error
instead of silently passing a check — a gate that cannot measure is not a gate.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .core import PipelineError

#: CurioPuff episodic window. Platform limit is 60s; the brand renders 25-45s.
MIN_DURATION_SEC = 3.0
MAX_DURATION_SEC = 60.0
EXPECTED_WIDTH = 1080
EXPECTED_HEIGHT = 1920
EXPECTED_VIDEO_CODEC = "h264"
EXPECTED_AUDIO_CODEC = "aac"
EXPECTED_FPS = 30.0


def have_ffprobe() -> bool:
    return shutil.which("ffprobe") is not None


def _require() -> None:
    if not have_ffprobe():
        raise PipelineError(
            "ffprobe not found on PATH; the pipeline cannot verify media.",
            hint="Install ffmpeg (it ships ffprobe) and re-run.",
        )


def probe(path: Path) -> dict[str, Any]:
    """Return a flat, stable summary of a media file."""
    _require()
    if not path.exists():
        raise PipelineError(f"Cannot probe missing file: {path}")
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json",
         "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0:
        raise PipelineError(
            f"ffprobe failed on {path.name}: {proc.stderr.strip()[:300]}",
            hint="The file may be truncated or not a video.",
        )
    raw = json.loads(proc.stdout or "{}")
    streams = raw.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    fmt = raw.get("format") or {}

    duration = _first_float(fmt.get("duration"), video.get("duration"), audio.get("duration"))
    return {
        "duration_sec": round(duration, 3) if duration else None,
        "width": video.get("width"),
        "height": video.get("height"),
        "video_codec": video.get("codec_name"),
        "audio_codec": audio.get("codec_name"),
        "fps": _parse_rate(video.get("avg_frame_rate")),
        "has_video": bool(video),
        "has_audio": bool(audio),
        "bytes": path.stat().st_size,
        "bit_rate": _first_int(fmt.get("bit_rate")),
    }


def _first_float(*values: Any) -> float | None:
    for v in values:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f > 0:
            return f
    return None


def _first_int(*values: Any) -> int | None:
    for v in values:
        try:
            return int(v)
        except (TypeError, ValueError):
            continue
    return None


def _parse_rate(rate: Any) -> float | None:
    if not rate or rate in ("0/0", "N/A"):
        return None
    try:
        num, _, den = str(rate).partition("/")
        value = float(num) / float(den or 1)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return round(value, 2)


def frame_size_label(width: int | None, height: int | None) -> str:
    return f"{width or '?'}x{height or '?'}"


def extract_cover(video: Path, out: Path, *, at_sec: float) -> Path:
    """Grab a JPEG frame at ``at_sec`` for the review package.

    This is a convenience for the human reviewer, never a publishable cover —
    the cover must come from the studio's own render.
    """
    if not shutil.which("ffmpeg"):
        raise PipelineError("ffmpeg not found; cannot extract a review frame.")
    out.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, at_sec):.3f}",
         "-i", str(video), "-frames:v", "1", "-q:v", "3", str(out)],
        capture_output=True, text=True, timeout=120,
    )
    if proc.returncode != 0 or not out.exists():
        raise PipelineError(f"Cover frame extraction failed: {proc.stderr.strip()[:300]}")
    return out
