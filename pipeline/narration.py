"""Reviewed Hindi script drafting, Gemini narration, and Drive handoff."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

from . import sheet
from .core import EPISODES_DIR, REPO_ROOT, STATE_DIR, PipelineError, load_json, save_json, sha256_file

SCRIPT_MODEL = os.environ.get("CURIO_SCRIPT_MODEL", "gemini-3.8-flash")


def episode_paths(episode_id: str) -> dict[str, Path]:
    if not episode_id or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in episode_id):
        raise PipelineError("Invalid episode id; use letters, numbers, underscore or hyphen.")
    root = STATE_DIR / "narration" / episode_id
    return {
        "script": EPISODES_DIR / episode_id / "narration_script_hi.md",
        "accepted": root / "script.accepted.json",
        "audio": root / "master.wav",
        "provenance": root / "narration_provenance.json",
        "cache": root / "tts_state.json",
    }


def _row(episode_id: str) -> dict[str, Any]:
    row = sheet.row(episode_id)
    if not row:
        raise PipelineError(f"No topic row for {episode_id}.", hint="Add a sourced row to topics/topics.xlsx first.")
    duplicates = [(other, why) for left, right, why in sheet.duplicate_pairs(sheet.rows())
                  for current, other in ((left, right), (right, left))
                  if current.get("episode_id") == episode_id]
    if duplicates:
        other, reason = duplicates[0]
        raise PipelineError(f"Topic for {episode_id} appears to duplicate {other['episode_id']} ({reason}).", hint="Resolve the topic-sheet collision before drafting narration.")
    if not row.get("_sources") or not row.get("_key_points"):
        raise PipelineError("Hindi script drafting requires non-empty key points and source URLs.")
    return row


def draft(episode_id: str, *, model: str = SCRIPT_MODEL) -> Path:
    row = _row(episode_id)
    try:
        from google import genai
    except ImportError as exc:
        raise PipelineError("google-genai is not installed.", hint="Install mic_check/requirements.txt into mic_check/.venv.") from exc
    key = os.getenv("GEMINI_API_KEY") or next((x.strip() for x in os.getenv("GEMINI_KEYS", "").split(",") if x.strip()), None)
    if not key:
        # mic_check/run.py loads this file for TTS; text drafting runs in this process.
        try:
            from dotenv import load_dotenv
            load_dotenv(REPO_ROOT / "mic_check" / ".env.local")
            key = os.getenv("GEMINI_API_KEY") or next((x.strip() for x in os.getenv("GEMINI_KEYS", "").split(",") if x.strip()), None)
        except ImportError:
            pass
    if not key:
        raise PipelineError("GEMINI_API_KEY is not configured.", hint="Set it in mic_check/.env.local; the key is never written into the repo or logs.")
    client = genai.Client(api_key=key)
    prompt = f"""Write a short, accurate, engaging spoken Hindi narration for a vertical educational video.
Return only the narration in Devanagari Hindi, without headings or production notes.
Use only the supplied key points. Do not add facts, numbers, causal claims, quotes, or details not present in those points. Preserve uncertainty. Keep the narration concise (about 120-150 Hindi words unless the points require less). Use natural spoken Hindi and explain unavoidable English terms simply.

Topic: {str(row.get('topic') or '').strip()}
Working title: {str(row.get('working_title') or '').strip()}
Approved key points (source of factual claims):
{chr(10).join('- ' + str(x) for x in row['_key_points'])}
Source URLs for the human fact reviewer (do not invent citations):
{chr(10).join('- ' + str(x) for x in row['_sources'])}
"""
    for attempt in range(3):
        try:
            response = client.models.generate_content(model=model, contents=prompt)
            text = str(getattr(response, "text", "") or "").strip()
            break
        except Exception as exc:
            message = str(exc).lower()
            retryable = any(token in message for token in ("429", "500", "502", "503", "504", "timeout", "temporar", "resource_exhausted"))
            if not retryable or attempt == 2:
                raise PipelineError(f"Gemini script draft failed: {exc}") from exc
            time.sleep(2 ** attempt)
    if not text:
        raise PipelineError("Gemini returned an empty script.")
    paths = episode_paths(episode_id)
    paths["script"].parent.mkdir(parents=True, exist_ok=True)
    paths["script"].write_text(text + "\n", encoding="utf-8")
    paths["accepted"].unlink(missing_ok=True)
    return paths["script"]


def accept(episode_id: str) -> Path:
    paths = episode_paths(episode_id)
    script = paths["script"]
    if not script.exists() or not script.read_text(encoding="utf-8").strip():
        raise PipelineError(f"Narration script is missing or empty: {script}")
    row = _row(episode_id)
    data = {"episode_id": episode_id, "sha256": sha256_file(script), "reviewed_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(), "sources": row["_sources"], "key_points": row["_key_points"]}
    save_json(paths["accepted"], data)
    return paths["accepted"]


def _require_accepted(episode_id: str) -> tuple[dict[str, Path], dict[str, Any]]:
    paths = episode_paths(episode_id)
    accepted = load_json(paths["accepted"], None)
    if not isinstance(accepted, dict) or not paths["script"].exists():
        raise PipelineError("No accepted Hindi script.", hint=f"Review {paths['script']}, then run `python -m pipeline script-accept {episode_id}`.")
    if sha256_file(paths["script"]) != accepted.get("sha256"):
        raise PipelineError("The script changed after review.", hint="Review the new text and accept it again before generating audio.")
    return paths, accepted


def generate(episode_id: str) -> dict[str, Any]:
    paths, accepted = _require_accepted(episode_id)
    venv_python = REPO_ROOT / "mic_check" / ".venv" / "bin" / "python"
    if not venv_python.exists():
        raise PipelineError(f"mic_check virtualenv not found: {venv_python}", hint="Follow mic_check/README.md setup instructions.")
    cmd = [str(venv_python), str(REPO_ROOT / "mic_check" / "run.py"), str(paths["script"]), "--output", str(paths["audio"]), "--state", str(paths["cache"]), "--provenance", str(paths["provenance"])]
    result = subprocess.run(cmd, cwd=REPO_ROOT / "mic_check", text=True, capture_output=True)
    if result.returncode:
        raise PipelineError("Gemini narration generation failed.", hint=(result.stderr or result.stdout)[-1800:])
    if not paths["audio"].exists() or paths["audio"].stat().st_size == 0:
        raise PipelineError("Narration command completed without a master WAV.")
    provenance = load_json(paths["provenance"], {})
    if provenance.get("script_sha256") != accepted["sha256"] or provenance.get("audio_sha256") != sha256_file(paths["audio"]):
        raise PipelineError("Narration provenance does not match the accepted script and output audio.")
    provenance["episode_id"] = episode_id
    provenance["sources"] = _row(episode_id)["_sources"]
    provenance["provider_data_note"] = "Gemini API free-tier prompts and outputs may be used to improve Google products; check current terms before sending sensitive material."
    save_json(paths["provenance"], provenance)
    return {"audio": str(paths["audio"]), "sha256": provenance["audio_sha256"], "bytes": paths["audio"].stat().st_size, "provenance": str(paths["provenance"]), "stdout": result.stdout[-1000:]}


def upload(episode_id: str, folder_id: str) -> dict[str, Any]:
    paths, accepted = _require_accepted(episode_id)
    if not paths["audio"].exists() or not paths["provenance"].exists():
        raise PipelineError("Generate narration before uploading it.")
    provenance = load_json(paths["provenance"], {})
    if provenance.get("script_sha256") != accepted.get("sha256") or provenance.get("audio_sha256") != sha256_file(paths["audio"]):
        raise PipelineError("Narration audio/provenance does not match the currently accepted script and audio bytes.", hint="Run `python -m pipeline narrate <episode_id>` again, then retry the upload.")
    from .drive_upload import upload_file
    sha = sha256_file(paths["audio"])
    name = f"{episode_id}-voice-{sha[:12]}.wav"
    media = upload_file(paths["audio"], folder_id, name=name, mime_type="audio/wav", description=f"CurioPuff Hindi narration; SHA-256 {sha}")
    prov_name = f"{episode_id}-narration_provenance-{sha[:12]}.json"
    provenance_file = upload_file(paths["provenance"], folder_id, name=prov_name, mime_type="application/json", description=f"Narration provenance for audio SHA-256 {sha}")
    script_sha = sha256_file(paths["script"])
    script_name = f"{episode_id}-script-{script_sha[:12]}.txt"
    script_file = upload_file(paths["script"], folder_id, name=script_name, mime_type="text/plain", description=f"Human-accepted Hindi narration script; SHA-256 {script_sha}")
    receipt = {"episode_id": episode_id, "audio_sha256": sha, "script_sha256": script_sha, "drive_audio_file_id": media["id"], "drive_provenance_file_id": provenance_file["id"], "drive_script_file_id": script_file["id"], "uploaded_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()}
    save_json(paths["audio"].with_suffix(".drive.json"), receipt)
    return receipt
