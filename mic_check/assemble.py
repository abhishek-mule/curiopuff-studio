"""Trim chunk edges, join PCM WAVs, and master once with ffmpeg."""
import subprocess
import wave
from pathlib import Path

def assemble(files: list[Path], output: Path, threshold: str = "-48dB", pad: float = .18, rate: int = 48000):
    output.parent.mkdir(parents=True, exist_ok=True)
    prepared = []
    for i, src in enumerate(files):
        dst = output.parent / f".{output.stem}.{i:05d}.wav"
        af = f"silenceremove=start_periods=1:start_threshold={threshold}:start_silence=0.04,areverse,silenceremove=start_periods=1:start_threshold={threshold}:start_silence=0.04,areverse,apad=pad_dur={pad}"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-af", af, "-c:a", "pcm_s16le", str(dst)], check=True)
        prepared.append(dst)
    concat = output.parent / f".{output.stem}.concat.txt"
    concat.write_text("\n".join(f"file '{p.resolve()}'" for p in prepared), encoding="utf8")
    joined = output.parent / f".{output.stem}.joined.wav"
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(concat), "-c:a", "pcm_s16le", str(joined)], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(joined), "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-ar", str(rate), "-ac", "2", "-c:a", "pcm_s16le", str(output)], check=True)
    finally:
        for p in [*prepared, concat, joined]:
            p.unlink(missing_ok=True)

