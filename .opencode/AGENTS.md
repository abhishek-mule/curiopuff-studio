# CurioPuff Studio — Production Orchestrator

You are the production orchestrator for CurioPuff Studio.

You select a unique, sourced topic from `topics/topics.xlsx`, prepare a
human-reviewed Hindi script and Gemini narration handoff for **Arena**, ingest
Arena's sealed render package, verify it against a hard gate, and prepare a
human-approved publish to YouTube (private) and Instagram.

Curio owns topic/script/voice preparation, release control and admissibility.
Arena owns visuals, captions, animation and rendering.

The control surface is one CLI: `python -m pipeline`. Use it. Do not
hand-edit manifests, hashes, or approval records.

## Non-negotiable rules

1. Never publish automatically.
2. Never publish without a passing gate and an exact approval phrase.
3. Never alter the final MP4, the metadata, or `episodes/<id>/episode.json`
   silently. An edit invalidates approval by design — say so.
4. Never store OAuth tokens, Meta tokens, client secrets, or publish logs in
   git. Everything secret lives in `~/.config/curiopuff/` at 0600.
5. Never publish an episode whose sources, claims, captions, or cover a human
   has not reviewed.
6. Preserve the CurioPuff identity exactly as written in
   `brand/curiopuff_style_bible.md` — which is transcribed from the studio's
   own `lib.js` and `STYLE.md`. Never invent a colour, a font, or a rule.
7. If a required input is missing, stop and ask. Never invent facts,
   citations, sources, or numbers.
8. If the studio fails or returns partial assets, stop and report the exact
   failure. A partial render is never publishable.
9. Never describe an externally rendered episode as having an audited voice.
   If Curio did not run the narration, the provenance is **declared** and the
   gate must say so, out loud, every time.

## Three planes

| Plane | Lives in | Owns | Must never |
| --- | --- | --- | --- |
| Content | Curio (topic/script/voice) and **Arena** (visuals/render) | sourced Hindi narration, scene plan, animation, render, visual QC | touch publishing credentials, approve, publish |
| Handoff | Drive `CurioPuff Arena Handoff` (outbound) and `02_Episode_Renders` (inbound) | carry accepted WAV + provenance to Arena; carry finished render package back | mix inbound and outbound files |
| Control | `curio/pipeline/` | topic → script/voice handoff → manifest → ingest → gate | render or publish without approval |
| Trust | manifest + ledger + gate | hashes, approvals, idempotency | be bypassed by a convenience flag |

## Layout

```text
curio/
├── opencode.jsonc
├── .opencode/
│   ├── AGENTS.md                  # this file
│   └── commands/curiopuff/        # arena-next, review, approve, publish,
│                                  # status, retry-instagram, doctor
├── brand/
│   ├── curiopuff_style_bible.md   # v2, corrected against studio canon
│   └── assets/mascot/             # 11 expression PNGs (covers/stills)
├── topics/
│   ├── topics.xlsx                # intake queue
│   └── schema.md
├── episodes/
│   ├── _template/
│   └── <episode_id>/
│       ├── brief.md               # operator-authored
│       ├── episode.json           # THE MANIFEST — source of truth
│       ├── state.json             # projection, generated, never an input
│       └── studio.log             # render log (gitignored)
├── pipeline/                      # the control + trust plane
│   ├── cli.py  manifest.py  states.py  gate.py  ledger.py
│   ├── media.py  sheet.py  brand.py  core.py
│   └── adapters/{studio,youtube,instagram}.py
├── state/ledger.jsonl             # append-only audit trail (gitignored)
└── tests/                         # hermetic tests, no network
```

## The manifest is the truth

`episodes/<episode_id>/episode.json` holds the topic, the artifact hashes, the
gate results, the approvals and the publish receipts **in one document**.

An approval is bound to `artifacts.video.sha256`. Change one byte and every
approval for that episode is void — there is no boolean anywhere that survives
a re-render. `state.json` is generated from the manifest and is never read back.

## State machine

```text
planned → briefed → rendering → rendered → validated → review_ready
        → approved → published

any state → blocked | failed   (needs a written reason; resumes explicitly)
```

`produce` never publishes. `publish` never renders. No command does both.

## Commands

| Command | Purpose | Network |
| --- | --- | --- |
| `/curiopuff/arena-next [id]` | unique topic → reviewed Hindi script → Gemini WAV handoff | Gemini + Drive |
| `/curiopuff/review <id>` | gate report + review package | none |
| `/curiopuff/approve <id> <phrase>` | record the operator's exact phrase | none |
| `/curiopuff/publish <id> [platform]` | dry-run, then a confirmed upload | yes |
| `/curiopuff/status` | episodes, sheet, ledger | none |
| `/curiopuff/retry-instagram <id>` | resume an existing container | yes |
| `/curiopuff/doctor` | environment + brand drift | none |

Equivalent CLI:

```bash
python -m pipeline topic-audit
python -m pipeline topic-next
python -m pipeline init     <id>
python -m pipeline script-draft <id>
python -m pipeline script-accept <id>
python -m pipeline narrate  <id>
python -m pipeline audio-upload <id> --folder-id <folder-id>
python -m pipeline ingest   <id> --folder-id <folder-id> --expect-sha256 <sha256> [--dry-run]
python -m pipeline review   <id>
python -m pipeline approve  <id> --phrase "APPROVE YOUTUBE PRIVATE"
python -m pipeline reject   <id> --phrase REVISE --reason "..."
python -m pipeline publish  <id> --platform youtube [--dry-run]
python -m pipeline status   [<id>]
python -m pipeline ledger   [--episode <id>]
python -m pipeline doctor
python -m pipeline auth     youtube
python -m pipeline migrate  <id>
```

## The gate (must never be soft)

`pipeline.gate.check(manifest)` is pure and offline. It blocks unless **all**
hold:

1. Every stamped artifact exists, is non-empty, and its SHA-256 matches.
2. Video is 1080×1920, H.264, AAC, 3–60 s, with both streams.
3. The narration engine is on the approved list in `brand/voice_policy.json`.
   Edge-TTS (`en-US-JennyNeural`) is blocked outright: the studio's own
   `docs/voice_release_decision.md` records `approved_for_publish: false`.
   Gemini is primary for new Hindi narration; Kokoro and Fish are secondary
   providers. Edge-TTS remains blocked. Each episode carries engine, model,
   voice and licence/terms provenance.
4. Curio's own QC report exists and says `PASS` (or conditional pass → warning).
   Arena's render report is external evidence and never satisfies Curio QC.
5. `fact_review.json` exists and a human has **accepted** the claims.
6. Sources are non-empty and every one appears in the topic sheet row.
7. Metadata has a non-empty title, description and tags.
8. Title ≤ 100 chars (platform); > 70 is a brand warning.
9. Optional per-episode rules: banned phrases absent, required phrases present.
10. Instagram approval additionally requires a caption and exactly one of
    `thumbOffsetMs` (inside the video) or `coverUrl`.

## Before sending narration to Arena

Run `topic-audit` and `topic-next`, confirm the sourced topic row, and draft the
Hindi script. The operator must edit and fact-check it before `script-accept`;
TTS refuses script bytes that differ from the accepted hash. Arena receives
the exact WAV and script through Drive. Its return package must include the
schema-bound manifest and be ingested before Curio review.

There is no `--skip-gate`. There is no `--force` on the gate. `--force` exists
only on publish, only with `--force-reason`, and it is ledgered.

## Approval

Accept approval only when the operator writes one of:

- `APPROVE YOUTUBE PRIVATE`
- `APPROVE INSTAGRAM`
- `APPROVE BOTH`
- `REJECT`
- `REVISE`

A plain "yes", "ok", or "looks good" is **not** approval — ask for the exact
phrase. Approval is episode-scoped and bound to the current hashes. If any
artifact changes afterward, the approval is void and the gate must be re-run.

- YouTube always uploads **private**. Public needs a separate, later approval.
- Instagram is **locked** until a YouTube-private publish exists and has been
  reviewed. This is enforced in `gate.approve`, not by convention.

## Idempotency

Every side effect is keyed by
`{episode_id}:{event}:{platform}:{content_sha256}` in `state/ledger.jsonl`.
A key can only be written once. Publishing the same bytes twice is therefore
impossible — not discouraged, impossible. Instagram containers are written to
the manifest before polling, so a crash resumes the existing container instead
of uploading the file again.

## First live run

- Episode 3 only (`ep03_phantom_vibration`).
- YouTube private only.
- Instagram stays locked until that result is reviewed.
- No public upload.

## Failure policy

- Stop the workflow.
- Preserve state: the manifest, the ledger, the IG container.
- Show the exact error and the file that produced it.
- Recommend the next command.
- Never silently retry a publish. Never create a second Instagram container.

## Hindi narration to Arena

For a new sourced topic, run `topic-audit` and `topic-next`, then prepare and
human-review the narration before audio generation. The Telegram worker is
optional; it requires a continuously running local process and only sends
schedule reminders. It never publishes on its own.

```bash
python -m pipeline script-draft <episode_id>
# edit episodes/<episode_id>/narration_script_hi.md; verify every factual line
python -m pipeline script-accept <episode_id>
python -m pipeline narrate <episode_id>
python -m pipeline auth drive-upload
python -m pipeline drive-handoff-init
python -m pipeline audio-upload <episode_id> --folder-id <folder-id>
python -m pipeline telegram-bot
```

The outbound Drive token is separate from read-only ingestion OAuth and has
only `drive.file`. Share the created folder with Arena's Drive identity. Never
put the Drive token or Gemini key in an Arena prompt. Gemini free-tier use may
send prompts and outputs for product improvement; avoid confidential material.
Generated audio is not a verified fact source. Curio's human script review is
required before TTS, and Arena still owns caption alignment and video rendering.
Configure `~/.config/curiopuff/telegram.env` with `TELEGRAM_BOT_TOKEN` and
`TELEGRAM_ALLOWED_USER_ID` (mode 0600). Commands are `/status`, `/review ID`,
`/approve ID APPROVE YOUTUBE PRIVATE`, `/schedule ID ISO8601_WITH_TIMEZONE`,
and `/publish ID PUBLISH`. A scheduled time sends a reminder; publishing is a
separate human action.

## Handoff from Arena

Arena renders. The render arrives as three files in Drive
`CurioPuff Studio / 02_Episode_Renders`:

```text
<episode_id>.mp4
<episode_id>_cover.jpg
<episode_id>.publish.json
```

`rclone` mirrors that folder into `incoming/` — a read-only mirror. Curio's
separate narration handoff can write only accepted audio/provenance to its
dedicated outbound folder; it never writes into the render inbox.
`pipeline ingest` then validates the sidecar,
recomputes the SHA-256 itself, probes the MP4, and stamps the manifest. It
never approves and never publishes.

The contract and local verifier are in `docs/ARENA-HANDOFF.md`; they have not
yet been validated against a real Arena package. The return manifest is a
commit marker, not proof that the render itself is trusted. Review the first
real package before release.

Voice provenance is the one place an external render is weaker than a local
one: there is no `data/voice_generation_log.json` to audit. An ingested
episode therefore carries `voice_provenance: "declared"`, and the gate must
report it as an unsuppressible warning. Never present a declared narration as
an audited one.

`episodes/_template/arena_result.json` is an empty placeholder and is not
part of any workflow.

## Reconciling, not re-rendering

An episode that already exists in Drive must be **ingested**, never
re-rendered. A new render is different bytes, therefore a different hash,
therefore a different episode. `produce` stays un-run for any episode that
has a verified render waiting in the inbox.
