"""Sequential Gemini TTS with deterministic chunk cache and resumable state."""
import base64, hashlib, json, os, random, time, wave
from pathlib import Path

def digest(text: str, voice: str, model: str, style: str) -> str:
    return hashlib.sha256("\0".join((text, voice, model, style)).encode()).hexdigest()

def state_read(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}

def state_write(path: Path, state: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    tmp.replace(path)

def _audio(response) -> bytes:
    data = getattr(getattr(response, "output_audio", None), "data", None)
    if data:
        return base64.b64decode(data) if isinstance(data, str) else bytes(data)
    raise RuntimeError("TTS returned no audio data")

def synthesize(text: str, out: Path, config: dict, keys: list[str]) -> None:
    if not keys: raise RuntimeError("Set GEMINI_API_KEY or GEMINI_KEYS before generation")
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise RuntimeError("Install dependencies with: pip install -r requirements.txt") from exc
    model, voice, style = config["model"], config["voice"], config["style"]
    attempts = config.get("retry_attempts", 4)
    for attempt in range(attempts):
        for key in keys:
            try:
                client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
                response = client.interactions.create(
                    model=model,
                    input=[{"type": "user_input", "content": [{
                        "type": "text", "text": text,
                        "annotations": [{"type": "speech_metadata", "style": style}],
                    }]}],
                    response_format={"type": "audio"},
                    generation_config={"speech_config": [{"voice": voice}]},
                )
                audio = _audio(response)
                out.parent.mkdir(parents=True, exist_ok=True)
                # Gemini 3.8 unary TTS returns a complete WAV container.
                if audio[:4] == b"RIFF":
                    out.write_bytes(audio)
                else:
                    with wave.open(str(out), "wb") as wav:
                        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(config.get("sample_rate", 24000)); wav.writeframes(audio)
                return
            except Exception as exc:
                message = str(exc).lower()
                if not any(s in message for s in ("429", "resource_exhausted", "503", "500", "timeout", "temporar")):
                    raise
        if attempt + 1 < attempts:
            time.sleep(config.get("retry_delay_seconds", 30) * (attempt + 1) + random.random() * 3)
    raise RuntimeError(f"TTS exhausted {attempts} retry rounds")
