# voicepipe

Resumable, sequential Hindi narration synthesis with Gemini TTS, WAV assembly, loudness mastering, and basic QA.

For episode production, use `python -m pipeline script-draft` → review/edit the
episode script → `script-accept` → `narrate` → `audio-upload`. This standalone
runner remains useful for direct scripts and local audio work. It never
switches voice providers automatically.

## Setup

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

Add your key to the local, gitignored `.env.local` file:

```dotenv
GEMINI_API_KEY=your_key_here
# Or use GEMINI_KEYS=key1,key2 for sequential key rotation
```

Put UTF-8 narration scripts under `data/scripts/`. Preview chunking without spending API quota:

```sh
python run.py data/scripts/story.txt --dry-run
```

Generate the master:

```sh
python run.py data/scripts/story.txt --expected-minutes 60
```

The run is sequential. A SHA-256 cache key includes chunk text, voice, model, and style, so a rerun reuses completed WAVs. Failed calls stop the run; the project does not silently switch voices/providers. Final audio and a per-run report go under `data/out/`.

For unattended execution, install a cron entry with absolute paths and an explicit environment file. Cron does not inherit interactive shell variables. For example:

```cron
30 1 * * * cd /absolute/path/to/curio/mic_check && set -a && . ./.env.local && set +a && ./.venv/bin/python run.py data/scripts/nightly.txt >> logs/nightly.log 2>&1
```

Keep `.env.local` private and outside version control. Ensure the script exists before scheduling. Chunk sizes, voice, style and model live in `config.yaml`.
