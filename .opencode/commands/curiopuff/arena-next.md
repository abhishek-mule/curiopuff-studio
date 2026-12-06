---
description: Prepare a unique sourced topic, reviewed Hindi narration, and Arena handoff
---

Prepare the next new episode for Arena. **Do not render video locally or
publish.**

Episode: `$1`. If empty, run `python -m pipeline topic-audit`, then
`python -m pipeline topic-next`. If a priority tie or likely duplicate exists,
stop and ask the operator to resolve it. Never invent a topic, source, or claim.

1. Confirm the sheet row has human-curated topic, key points and source URLs.
2. Run `python -m pipeline init <id>` if the manifest does not exist.
3. Run `python -m pipeline script-draft <id>` and show the generated script.
   Read every factual line against the row's sources. Ask the operator to edit
   and verify it; stop before accepting or generating audio.
4. After the operator confirms the edited script is ready, run
   `python -m pipeline script-accept <id>`, then `python -m pipeline narrate <id>`.
5. Upload the WAV, accepted script and provenance with
   `python -m pipeline audio-upload <id> --folder-id <folder-id>`.
6. Present `docs/ARENA-AUDIO-HANDOFF-PROMPT.md` with the episode ID and Drive
   folder ID. Arena renders and uploads the exact package, with
   `return_manifest.json` uploaded last.
7. After Arena supplies the video SHA-256 and render-folder ID, run ingest
   `--dry-run`, show the plan, and stop. Never ingest without the operator's
   decision to continue.

Every edit to the accepted script invalidates its accepted hash and requires
re-review before narration. Curio review, Curio QC, fact acceptance and
publishing remain separate steps.
