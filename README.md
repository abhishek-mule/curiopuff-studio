# CurioPuff Studio

*Arena-first episode production. One sourced topic in, reviewed Hindi script,
Gemini narration handoff, Arena render, one gated, human-approved publish out.*

---

### End-to-End Production and Release Flow

```mermaid
flowchart TD
    subgraph PREP["1 · Topic, script, and narration"]
        T["topics/topics.xlsx<br/>Human-curated topic, key points, source URLs"]
        TA["topic-audit / topic-next<br/>Check completeness and likely duplicates"]
        INIT["pipeline init<br/>Create one episode manifest"]
        DRAFT["script-draft<br/>Draft Hindi narration from the sourced row"]
        EDIT["Human edits and checks script claims<br/>against the listed sources"]
        ACCEPT["script-accept<br/>Bind acceptance to script SHA-256"]
        TTS["Gemini TTS via mic_check<br/>Only accepted script bytes may be narrated"]
        QA["Audio QA + provenance<br/>WAV format, clipping, script/audio hashes"]
        UP["audio-upload<br/>Upload WAV, script, and provenance to Drive"]

        T --> TA --> INIT --> DRAFT --> EDIT --> ACCEPT --> TTS --> QA --> UP
        ACCEPT -- "script hash changed" --> EDIT
        QA -- "QA failed" --> TTS
    end

    subgraph ARENA["2 · Render handoff (Arena is manually operated)"]
        HANDOFF["Google Drive narration handoff folder"]
        HUMANARENA["Operator gives Arena the fixed render prompt<br/>and selects the verified narration"]
        RENDER["Arena renders the vertical episode"]
        RETURN["Drive return folder<br/>Package files first; return_manifest.json last"]
        HANDOFF --> HUMANARENA --> RENDER --> RETURN
    end

    UP --> HANDOFF

    subgraph INGEST["3 · Curio package ingest and release gate"]
        INSPECT["pipeline inspect<br/>Read-only package and source inspection"]
        DRY["pipeline ingest --dry-run<br/>Preview exact files and expected video hash"]
        INGESTOK["pipeline ingest<br/>Download and register only verified package"]
        INGESTCHECK["Ingest-time checks<br/>Package hashes · media · voice policy · source metadata"]
        BLOCKED["BLOCKED<br/>Fix the reported issue; do not bypass the gate"]
        INSPECT --> DRY --> INGESTOK --> INGESTCHECK
        INSPECT -- "inspection failed" --> BLOCKED
        DRY -- "plan failed" --> BLOCKED
        INGESTCHECK -- "failed check" --> BLOCKED
    end

    RETURN --> INSPECT

    subgraph REVIEW["4 · Telegram human review and platform approval"]
        QUEUE["Telegram /queue or /episode<br/>Send the current MP4 preview"]
        WATCH["Human watches the complete video"]
        HUMANQC["Tap Human QC passed<br/>Bind review to video + metadata hashes"]
        MODE["Human-review release mode<br/>This review replaces separate post-render Curio QC<br/>and claim-acceptance steps"]
        GATE["Run release gate again<br/>Technical, voice, source, and metadata checks remain"]
        READY{"All release checks pass?"}
        APPROVE["/approve EPISODE PLATFORM<br/>Approval is per platform and hash-bound"]

        QUEUE --> WATCH --> HUMANQC --> MODE --> GATE --> READY
        WATCH -- "needs revision" --> BLOCKED
        READY -- "no" --> BLOCKED
        READY -- "yes" --> APPROVE
    end

    INGESTCHECK -- "registered" --> QUEUE

    subgraph PUBLISH["5 · Reminder, explicit publish confirmation, and receipt"]
        CHOICE{"Publish now or set a reminder?"}
        SCHEDULE["/schedule EP PLATFORM DATE TIME<br/>Reminder only; it never publishes"]
        REMIND["Telegram sends due reminder"]
        CONFIRM["/publish EP PLATFORM<br/>Type PUBLISH at the confirmation prompt"]
        PLATFORM{"Destination platform?"}
        YT["YouTube adapter<br/>Uploads PRIVATE only"]
        IGGATE{"Has this episode<br/>already published to YouTube private?"}
        NEEDYT["Stop: publish YouTube private first"]
        IG["Instagram adapter<br/>Persist container ID, upload, publish"]
        IGFAIL["Instagram failure<br/>Use instagram-status before any retry"]
        IGSTATUS["Read saved container status<br/>Retry only after checking the existing attempt"]
        RECEIPT["Append publish receipt to manifest + ledger<br/>Idempotency key prevents duplicate publish"]

        APPROVE --> CHOICE
        CHOICE -- "remind me later" --> SCHEDULE --> REMIND
        CHOICE -- "now" --> CONFIRM
        REMIND --> CONFIRM
        CONFIRM --> PLATFORM
        PLATFORM -- "YouTube" --> YT --> RECEIPT
        PLATFORM -- "Instagram" --> IGGATE
        IGGATE -- "yes" --> IG --> RECEIPT
        IGGATE -- "no" --> NEEDYT
        IG -- "upload/publish error" --> IGFAIL --> IGSTATUS
    end

    BLOCKED -. "content or metadata changed; old review/approval is invalid" .-> INSPECT
```

Curio prepares the sourced Hindi narration and hands the WAV to Arena through
Drive. An operator runs Arena using the fixed prompt; Curio does not automate
Arena's web interface. Curio then verifies the returned package and remains the
approval and publishing gate. Arena is the only documented render path for new
episodes.

---

## Why It Looks Like This

There used to be four half-pipelines, two conflicting QC definitions, and three
places that recorded an approval. The failure mode that mattered: an approval
could outlive the render it referred to.

Now there is **one manifest per episode**, and an approval is bound to the
SHA-256 of the video. Re-render one frame and every approval for that episode is
void. Not "should be" — structurally cannot be otherwise.

---

## Layout

| Path | Role |
|---|---|
| `.opencode/AGENTS.md` | Operating rules — the safety contract |
| `.opencode/commands/curiopuff/` | `arena-next`, `review`, `approve`, `publish`, `status`, `retry-instagram`, `doctor` |
| `pipeline/` | Control + trust plane (stdlib only) |
| `brand/curiopuff_style_bible.md` | v2, transcribed from the studio's `lib.js` and `STYLE.md` |
| `topics/topics.xlsx` | Topic intake queue |
| `episodes/<id>/episode.json` | **The manifest** — the single source of truth |
| `state/ledger.jsonl` | Append-only audit trail (gitignored) |
| `tests/` | Hermetic suite, no network, no real credentials |

### The Pipeline Module

| Module | Job |
|---|---|
| `core.py` | Paths, hashing, atomic JSON |
| `manifest.py` | The episode document; approvals bound to bytes |
| `states.py` | The only legal state transitions |
| `gate.py` | Pure, offline validation — empowered to say no |
| `ledger.py` | Append-only events with idempotency keys |
| `media.py` | ffprobe facts (resolution, codecs, duration, fps) |
| `storyboard.py` | Lint the scene plan **before** rendering it |
| `voice.py` | Narration release policy (blocks Edge-TTS) |
| `sheet.py` | Topic sheet read + status write-back |
| `brand.py` | Brand-drift check against the studio's real palette |
| `adapters/youtube.py` | Private-only upload |
| `adapters/instagram.py` | Reels container lifecycle + resume |

---

## Setup

```bash
python3 -m pip install -r requirements.txt   # sheet, Gemini script, Drive and YouTube clients
python3 -m venv mic_check/.venv
mic_check/.venv/bin/pip install -r mic_check/requirements.txt  # Gemini TTS + audio tools
python3 -m pipeline doctor                  # environment, studio, brand drift
```

### Credentials — only needed for a real publish, never in git, always 0600

```text
~/.config/curiopuff/youtube_client_secret.json   # OAuth client (Desktop app)
~/.config/curiopuff/youtube_token.json           # written by `pipeline auth youtube`
~/.config/curiopuff/meta.env                     # IG_USER_ID=... / META_ACCESS_TOKEN=...
~/.config/curiopuff/drive_upload_client_secret.json # Desktop OAuth client (drive.file only)
~/.config/curiopuff/telegram.env                  # optional Telegram token + allowed user ID (0600)
```

Put `GEMINI_API_KEY` in `mic_check/.env.local` with mode 0600. The Gemini API
free tier is quota-limited and its current terms allow Google to use prompts
and outputs to improve products; avoid confidential input.

---

## Hindi Narration → Arena

Topic discovery and source selection remain human-curated in the topic sheet;
`topic-audit` detects duplicates and `topic-next` chooses among unique pending
rows. The row must contain reviewed key points and source URLs. Draft,
fact-check and edit the script before accepting its hash; narration refuses to
run until that acceptance matches the current script bytes.

```bash
python -m pipeline topic-audit
python -m pipeline topic-next
python -m pipeline init <episode_id>
# if the sourced topic row changes before rendering:
python -m pipeline sync-topic <episode_id>
python -m pipeline script-draft <episode_id>
# review/edit episodes/<episode_id>/narration_script_hi.md
python -m pipeline script-accept <episode_id>
python -m pipeline narrate <episode_id>
python -m pipeline auth drive-upload
python -m pipeline drive-handoff-init
python -m pipeline audio-upload <episode_id> --folder-id <folder-id>
# after Arena uploads the sealed package:
python3 -m pipeline ingest <episode_id> --folder-id <render-folder-id> --expect-sha256 <video-sha256>
python3 -m pipeline telegram-bot
# in Telegram: /episode <episode_id>, watch the full preview, tap
# "I watched · Human QC passed", then approve the destination.
```

Share the handoff folder with Arena. Use the prompt in
[`docs/ARENA-AUDIO-HANDOFF-PROMPT.md`](docs/ARENA-AUDIO-HANDOFF-PROMPT.md).

Arena's final video returns through the existing **read-only** Drive ingest
path. YouTube remains private-only and requires a current human approval.

### Optional Telegram Worker

Store `TELEGRAM_BOT_TOKEN` and
`TELEGRAM_ALLOWED_USER_ID` in `~/.config/curiopuff/telegram.env` with mode
0600, then run `python3 -m pipeline telegram-bot` in a persistent user service.
It provides a read-only `/library` view of known Drive videos and their Curio
readiness, plus a `/queue` of rendered episodes with title buttons. Tap a title
to open the episode and receive its MP4 preview in the private reviewer chat.
No episode ID needs to be remembered or typed. Watch the full video, then tap
"I watched · Human QC passed"; this records a review bound to the exact video
and publish metadata. The gate still verifies media, artifact hashes, voice
policy, sources, and publish metadata. Rendered video QC and the separate
post-render fact checklist are replaced by this explicit human review. Factual
script/source review remains part of the pre-render script workflow.

```text
/queue
/library
/episode EPISODE_ID
/approve EPISODE_ID YOUTUBE       # or INSTAGRAM
/schedule EPISODE_ID YOUTUBE 2026-12-10 18:30
/publish EPISODE_ID YOUTUBE       # final confirmation button follows
```

Use `INSTAGRAM` instead of `YOUTUBE` for a Reel. Times without an explicit
offset use Asia/Kolkata (IST). `/schedules` lists reminders and
`/cancel_schedule EPISODE_ID PLATFORM` cancels one. Due reminders include
Review, Prepare publish, and Cancel buttons. A second, hash-bound confirmation
is required to publish; a schedule never publishes unattended. YouTube remains
private-only in this workflow.

---

## Arena Return and Release

Arena writes the exact package from
[`docs/ARENA-HANDOFF.md`](docs/ARENA-HANDOFF.md), then uploads
`return_manifest.json` last. Curio checks the folder without downloading:

```bash
python -m pipeline auth drive
python -m pipeline ingest <episode_id> --folder-id <render-folder-id> \
  --expect-sha256 <approved-video-sha256> --dry-run
```

After reviewing the plan, rerun without `--dry-run`. In Telegram, open the
episode, watch the video preview and tap "I watched · Human QC passed". This
replaces Curio's separate post-render visual QC and fact checklist; the human
review is hash-bound, while the technical, source, voice-policy and metadata
checks remain active.

---

## State Machine

```text
planned → briefed → rendering → rendered → validated → review_ready
        → approved → published

any state → blocked | failed   (needs a written reason; resumes explicitly)
```

`produce` never publishes. `publish` never renders.

---

## What the Gate Enforces

Offline, pure, no bypass flag:

1. Every artifact exists, is non-empty, and matches its recorded SHA-256.
2. 1080×1920, H.264 video, AAC audio, both streams present, 3–60 s.
3. The narration engine is allowed by `brand/voice_policy.json`. Edge-TTS is
   blocked outright — the studio's own release decision says
   `approved_for_publish: false`.
4. Before any platform approval, a human has watched the complete video and
   recorded a review bound to its SHA-256 and publish metadata.
5. In the default evidence-gate workflow, Curio QC and claim acceptance are
   also required. An episode explicitly moved into `human_video_review` uses
   the recorded full human review in their place.
6. Sources exist and every source is on the topic sheet row.
7. Title, description and tags are present; title ≤ 100 (warn > 70).
8. Optional per-episode rules: banned phrases absent, required phrases present.
9. Instagram approval additionally requires a caption and exactly one of
   `thumbOffsetMs` (inside the video) or `coverUrl`.

Approval additionally requires the exact phrase, and Instagram additionally
requires a prior YouTube-private publish.

---

## Safety Properties

- Dry run makes **zero** network calls and needs no approval.
- `yes` / `ok` / "looks good" are refused; only the five exact phrases work.
- An approval is void the moment the video **or the metadata** changes hash.
- Publishing the same `{episode, platform, hash}` twice is impossible: the
  ledger's idempotency key can only be written once.
- Instagram writes the container ID to the manifest before transferring video
  bytes, so upload failures remain inspectable and cannot silently orphan an
  attempt. Check it with `python -m pipeline instagram-status <episode_id>`;
  that command only reads Meta's container status.
- YouTube uploads `private`; there is no code path to `public` in the adapter.
- Credentials are only ever *stat*-ed by `doctor`, never read or printed.
- `state/`, renders, logs and credentials are gitignored.

---

## Brand Drift

`python -m pipeline doctor` compares the Style Bible's hex values against
`export const C` in the studio's `lib.js`. A colour in the bible that the
studio does not own is reported as drift. The studio always wins.

This exists because an earlier revision of the bible invented an entire
palette. A render built on it would have been off-band.

---

## Tests

```bash
python3 -m pytest tests -q
```

148 tests, hermetic: synthetic 1080×1920 media, a fake studio root, a temp topic
sheet, and a temp ledger. No network, no real credentials, no writes outside
`tmp`.

---

## First Live Run

Episode 3 only (`ep03_phantom_vibration`), YouTube private only. Instagram stays
locked until that result has been reviewed. Public is a separate, later
approval.

---

## Historical Artifacts

The old `uploader/publish.py` is retired. `episodes/*/arena_handoff.md` is
kept for history and is not read by anything.

---

*Built with CurioPuff Studio — where every approval is bound to the bytes, and
every byte is audited.*
