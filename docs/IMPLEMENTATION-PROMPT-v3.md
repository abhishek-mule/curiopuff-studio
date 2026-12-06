# Implementation prompt — Curio v3

Paste this whole file to an agent working in `curio/`. It supersedes any
earlier plan that treats Curio as a renderer.

---

## Role

You are implementing **Curio v3: the control and release layer**.

Arena produces video. Google Drive carries it. Curio decides whether it is
publishable, collects a human approval, and drives the local publisher.

Curio must never render, narrate, animate, or re-encode. If you find yourself
writing Remotion, ffmpeg filters, or a TTS call, stop — you are rebuilding
Arena.

## Load before touching code

1. `.opencode/AGENTS.md` — the rules that must not be broken.
2. `docs/ARENA-HANDOFF.md` — the contract you are implementing.
3. `DESIGN.md` — why the manifest is the source of truth.
4. `pipeline/manifest.py`, `pipeline/gate.py`, `pipeline/ledger.py`.
5. `episodes/ep03_phantom_vibration/brief.md` — the content rules for the
   first real episode.

## Hard constraints

- No publish without a passing gate **and** the exact phrase
  `APPROVE YOUTUBE PRIVATE` / `APPROVE INSTAGRAM` / `APPROVE BOTH`.
- YouTube uploads `private` only. Public is a separate later approval.
- Instagram stays locked until a YouTube-private publish exists and is
  reviewed (`gate.approve` already enforces this; do not move it).
- Credentials live in `~/.config/curiopuff/` at 0600. Never in git, never in
  logs, never printed, never in an error message.
- An approval is bound to `artifacts.video.sha256`. Any new hash voids it.
- Every side effect is keyed `{episode_id}:{event}:{platform}:{sha[:32]}` and
  written once to `state/ledger.jsonl`.
- Never invent a field, a filename, a schema, or a fact. If the real artifact
  is unavailable, stop and report the exact path you tried.

---

## P0 — Inspect the real artifacts (blocking)

Do not write the ingester until you have seen a real `.publish.json`.

Obtain Drive access by the safest available route:

```bash
# preferred: rclone, no model context, no MCP credentials in a prompt
rclone copy "gdrive:CurioPuff Studio/02_Episode_Renders" ./incoming \
  --include "*.mp4" --include "*.jpg" --include "*.publish.json" --progress
```

Fallback: the operator drops the three files into `incoming/` by hand.

Then produce `docs/ARENA-HANDOFF.observed.md` containing:

- `sha256sum incoming/*`
- `jq -S . incoming/*.publish.json` (full, verbatim)
- `ffprobe -v error -show_streams -show_format` for the MP4
- `identify` or `file` for the cover
- a field-by-field diff against `docs/ARENA-HANDOFF.md` § contract

**Gate:** if the observed schema differs, update the contract document first
and get it agreed. Do not write an adapter that quietly tolerates both.

## P1 — Drive root, one direction only

- `incoming/` is a **read-only mirror**. Curio's separate outbound narration
  uploader writes only accepted WAV/provenance to a dedicated folder, never
  into `incoming/` or the render-return folder.
- Add `.gitignore` entries for `incoming/` (binaries, never committed).
- Implement `pipeline/drive.py` with `pull(source, dest)` that shells out to
  `rclone copy --include ...` and returns the file list. No HTTP client, no
  Google SDK, no OAuth in-process.
- If `rclone` is absent, the command fails with an install instruction and
  the manual-drop path. It must not fall back to downloading via an API.

## P2 — `pipeline ingest <episode_id> --from incoming/`

Implement exactly the algorithm in `docs/ARENA-HANDOFF.md` § Ingest algorithm.

Acceptance tests (hermetic, no network, no rclone):

- happy path stamps `artifacts.{video,cover,sidecar}` with correct hashes and
  moves `briefed → rendered`
- `episode_id` mismatch is refused and **nothing** is written
- unknown `sidecar_version` is refused
- `content_hash` mismatch is refused (simulate a truncated file)
- a 720x1280 file is refused with a media error, not a hash error
- `sources` mismatch is refused; a sidecar with a superset is refused
- `../` in `video_file` is refused
- running ingest twice is a no-op the second time (same hash)
- ingest never sets `approvals.*` and never writes a ledger `publish` event

## P3 — Change detection

- `pipeline watch --once` lists inbox files whose `(name, size, mtime)` are
  not in `state/seen.json`, and prints which episode each maps to.
- A new hash for an existing episode prints `RE-RENDER DETECTED` and warns
  that all approvals for that episode are void. It must not auto-ingest.
- No daemon, no cron, no background thread. One `--once` pass.

## P4 — Independent release QC

Extend the gate with checks Curio owns, not Arena:

- silent-audio detection (`ffmpeg -af volumedetect`, mean below −50 dB → fail)
- cover dimensions and byte size
- `thumbOffsetMs` inside the video
- `video.sha256` not reused by another episode
- captions: 1–3 words per chunk, when the sidecar carries caption data

## P5 — Telegram approval

- `pipeline notify <episode_id>` sends the review card: episode, title,
  duration, resolution, voice provenance, QA result, and the **exact phrase
  to reply**.
- Bot token in `~/.config/curiopuff/telegram.env`, 0600, never logged.
- Inbound replies are matched against the closed phrase set. "yes" / "ok" /
  "👍" are **not** approval — reply with the valid phrases.
- Telegram is a transport for the phrase, not an authority. The manifest
  approval and ledger entry remain the record of truth.
- Implement Telegram as a `notify` adapter only. Do **not** put approval
  logic in the adapter; it calls `gate.approve` with the phrase it received.

## P6 — Reuse the existing publisher

`uploader/publish.py` was deleted in `e420a02`; recover it with
`git show f373187:uploader/publish.py`. Then:

1. Read it. List every place it makes a decision Curio's gate already makes.
2. Keep: the YouTube resumable upload, the Instagram container
   create/poll/publish flow, `published_log.json` reconciliation.
3. Delete: its own approval stack, its own QC, its own env parsing that
   duplicates `~/.config/curiopuff/`.
4. Port the survivors into `pipeline/adapters/{youtube,instagram}.py` rather
   than shelling out to a second entry point. One publisher, one gate.
5. Import `published_log.json` into the ledger with event `migrated:publish`
   so historical uploads cannot be repeated.

If step 4 is too large, keep the script but make it accept the validated
manifest and refuse to run unless `gate.check` passes in-process.

## P7 — Schedule approval (second, separate phrase)

- `APPROVE YOUTUBE PRIVATE` = upload private. Nothing more.
- `APPROVE SCHEDULE <ISO-8601>` = a distinct phrase, a distinct ledger event,
  and it may only succeed when a private publish already exists.
- Never schedule in the same command as the upload.

## P8 — Topic engine

- `topics.xlsx` stays the intake queue. Read, never rewrite history.
- Lost-update guard: re-read the workbook, apply the one cell, write a temp
  file, `os.replace`.
- New rows require `source_urls`; an empty sources cell is a hard reject.

---

## Definition of done

- `python -m pytest tests -q` green, hermetic, no network.
- `python -m pipeline doctor` passes except credential checks.
- `python -m pipeline ingest ep03_phantom_vibration --from incoming/`
  reconciles the existing render, and `review` prints a gate report with
  `voice: DECLARED` as a visible, unsuppressible warning.
- No file in `incoming/` is ever committed.
- `git status --short` after a full ingest shows no binaries and no secrets.

## Do not

- Do not run `produce` for ep03. The render already exists; re-rendering
  creates different bytes and voids the thing you are trying to reconcile.
- Do not add `--skip-gate`.
- Do not let ingest approve, and do not let publish render.
- Do not accept Arena's QA verdict as Curio's QA result.
- Do not write to Drive.
- Do not put a Telegram bot token, Google token, or YouTube secret in this
  repo or in any command output.
