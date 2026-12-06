#!/usr/bin/env python3
"""Run one script through normalization, synthesis, assembly, and QA."""
import argparse, datetime as dt, hashlib, json, os, re, sys
from pathlib import Path
import yaml
from dotenv import load_dotenv
from normalize import normalize
from chunk import chunk
from tts import digest, state_read, state_write, synthesize
from assemble import assemble
from qa import inspect, report

ROOT = Path(__file__).resolve().parent

def main() -> int:
    load_dotenv(ROOT / ".env.local")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("script", type=Path, help="Input UTF-8 narration text")
    parser.add_argument("--config", type=Path, default=ROOT / "config.yaml")
    parser.add_argument("--expected-minutes", type=float, help="QA target; use 60 for an hour master")
    parser.add_argument("--output", type=Path, help="Optional final WAV path")
    parser.add_argument("--state", type=Path, help="Optional per-project cache state path")
    parser.add_argument("--provenance", type=Path, help="Write provenance JSON beside the generated master")
    parser.add_argument("--dry-run", action="store_true", help="Normalize and report chunk sizing without API calls")
    args = parser.parse_args()
    config = yaml.safe_load(args.config.read_text(encoding="utf8"))
    paths = config["paths"]
    script_path = args.script.resolve()
    raw = script_path.read_text(encoding="utf8")
    narration = normalize(raw, config.get("language", "hi"))
    pieces = chunk(narration, config.get("target_chars", 1800), config.get("hard_chars", 3000))
    if not pieces:
        raise SystemExit("No narration text after normalization")
    print(f"Prepared {len(pieces)} chunks from {script_path.name} ({len(narration)} normalized characters).")
    if args.dry_run:
        for i, part in enumerate(pieces, 1): print(f"{i:04d}: {len(part)} chars")
        return 0
    keys = [k.strip() for k in (os.getenv("GEMINI_KEYS") or os.getenv("GEMINI_API_KEY", "")).split(",") if k.strip()]
    state_path = args.state.resolve() if args.state else ROOT / paths["state"]
    state = state_read(state_path)
    chunk_dir = ROOT / paths["chunks"] / script_path.stem
    chunk_dir.mkdir(parents=True, exist_ok=True)
    outputs = []
    for idx, text in enumerate(pieces):
        key = digest(text, config["voice"], config["model"], config["style"])
        out = chunk_dir / f"{idx:05d}-{key[:12]}.wav"
        record = state.get(key, {})
        if not (record.get("status") == "done" and out.exists()):
            print(f"Generating chunk {idx + 1}/{len(pieces)} ({len(text)} chars)...", flush=True)
            try:
                synthesize(text, out, config, keys)
                state[key] = {"status": "done", "file": str(out.relative_to(ROOT)), "voice": config["voice"], "model": config["model"]}
                state_write(state_path, state)
            except Exception as exc:
                state[key] = {"status": "failed", "error": str(exc), "voice": config["voice"], "model": config["model"]}
                state_write(state_path, state)
                raise
        outputs.append(out)
    expected_seconds = args.expected_minutes * 60 if args.expected_minutes else None
    problems = report(outputs, expected_seconds)
    output_path = args.output.resolve() if args.output else ROOT / paths["output"] / f"{script_path.stem}.wav"
    report_path = output_path.with_suffix(".report.txt")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"Run: {dt.datetime.now().astimezone().isoformat()}", f"Input: {script_path}", f"Chunks: {len(outputs)}"]
    lines.extend(f"{i:04d} {p.name} {json.dumps(inspect(p))}" for i, p in enumerate(outputs, 1))
    lines.extend(["", "Problems:", *(problems or ["None"])])
    report_path.write_text("\n".join(lines) + "\n", encoding="utf8")
    if problems:
        print("QA failed; see", report_path, file=sys.stderr)
        return 1
    master = output_path
    assemble(outputs, master, config.get("silence_threshold_db", "-48"), config.get("silence_pad_seconds", .18), config.get("output_sample_rate", 48000))
    final_stats = inspect(master)
    if final_stats["sample_rate"] != config.get("output_sample_rate", 48000) or final_stats["channels"] != 2:
        raise SystemExit(f"Master format mismatch: expected {config.get('output_sample_rate', 48000)} Hz stereo; got {final_stats}")
    if final_stats["clipped_samples"]:
        raise SystemExit("Master contains clipped samples")
    if args.provenance:
        provenance = {"schema": "curiopuff.narration/1", "engine": "gemini", "model": config["model"], "voice": config["voice"], "license": "google-gemini-api-terms", "language": config.get("language", "hi"), "script_sha256": hashlib.sha256(script_path.read_bytes()).hexdigest(), "audio_sha256": hashlib.sha256(master.read_bytes()).hexdigest(), "sample_rate": final_stats["sample_rate"], "channels": final_stats["channels"]}
        args.provenance.parent.mkdir(parents=True, exist_ok=True)
        args.provenance.write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Created {master}\nQA report: {report_path}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
