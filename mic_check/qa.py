"""Basic measurable gates for generated PCM WAV chunks and final master."""
import math
import wave
from pathlib import Path

def inspect(path: Path) -> dict:
    with wave.open(str(path), "rb") as w:
        frames, rate, width, channels = w.getnframes(), w.getframerate(), w.getsampwidth(), w.getnchannels()
        raw = w.readframes(frames)
    duration = frames / rate if rate else 0
    if width == 2 and raw:
        samples = memoryview(raw).cast("h")
        peak = max(abs(x) for x in samples)
        clipped = sum(abs(x) >= 32767 for x in samples)
    else:
        peak, clipped = 0, 0
    dbfs = 20 * math.log10(peak / 32768) if peak else float("-inf")
    return {"duration_seconds": round(duration, 3), "sample_rate": rate, "channels": channels,
            "peak_dbfs": round(dbfs, 2), "clipped_samples": clipped}

def report(chunks: list[Path], expected_seconds: float | None = None) -> list[str]:
    problems = []
    total = 0.0
    for path in chunks:
        try:
            stats = inspect(path)
        except Exception as exc:
            problems.append(f"{path.name}: unreadable WAV ({exc})")
            continue
        total += stats["duration_seconds"]
        if stats["duration_seconds"] < 1: problems.append(f"{path.name}: under 1 second")
        if stats["peak_dbfs"] < -40: problems.append(f"{path.name}: peak below -40 dBFS")
        if stats["clipped_samples"]: problems.append(f"{path.name}: clipped samples present")
    if expected_seconds and abs(total - expected_seconds) / expected_seconds > .15:
        problems.append(f"total duration {total:.1f}s outside 15% of expected {expected_seconds:.1f}s")
    return problems
