# CurioPuff Studio

Arena-first episode production. One sourced topic in, reviewed Hindi script,
Gemini narration handoff, Arena render, one gated, human-approved publish out.

flowchart LR
    subgraph Inputs
        Q[topics.xlsx]
        B[Episode Brief]
        S[Reviewed Hindi Script]
        BA[Brand Assets]
    end

    subgraph ControlPlane["Curio Control Plane"]
        CLI[Python CLI]
        MAN[Episode Manifest]
        STATE[State Machine]
        GATE[Offline Gate]
        LEDGER[Append-only Ledger]
        SHEET[Topic Sheet Adapter]
        TELE[Telegram Approval Worker]
    end

    subgraph Narration
        GEM[Gemini Script Draft]
        TTS[Gemini TTS]
        AUDIO[WAV + Provenance]
    end

    subgraph DriveHandoff
        DRIVEUP[Drive Upload]
        HANDOFF[Arena Handoff Folder]
        DRIVEDOWN[Read-only Drive Ingest]
    end

    subgraph Production
        ARENA[Arena Renderer]
        QC[External Render Report]
    end

    subgraph Publishing
        YT[YouTube Adapter]
        IG[Instagram Adapter]
    end

    Q --> CLI
    B --> CLI
    CLI --> MAN
    CLI --> STATE
    CLI --> GATE
    CLI --> LEDGER
    CLI --> SHEET

    CLI --> GEM --> S
    S --> TTS --> AUDIO
    BA --> HANDOFF
    AUDIO --> DRIVEUP --> HANDOFF
    HANDOFF --> ARENA
    ARENA --> QC --> DRIVEDOWN
    DRIVEDOWN --> GATE
    GATE -->|Approved| YT
    GATE -->|Approved after YouTube| IG
    TELE --> CLI
    
```text
topics.xlsx → Hindi script → Gemini voice → Drive → Arena render
            → hard gate → YOUR REVIEW
            → exact approval phrase → dry-run → typed PUBLISH
            → YouTube private / Instagram Reel → manifest + ledger
```

Curio prepares the sourced Hindi narration and hands the WAV to Arena through
Drive. Arena renders. Curio verifies the returned package and remains the
approval and publishing gate. Arena is the only documented render path for
new episodes.

## Why it looks like this

There used to be four half-pipelines, two conflicting QC definitions, and three
places that recorded an approval. The failure mode that mattered: an approval
could outlive the render it referred to.

Now there is **one manifest per episode**, and an approval is bound to the
SHA-256 of the video. Re-render one frame and every approval for that episode is
void. Not "should be" — structurally cannot be otherwise.

## Layout

| Path | Role |
| --- | --- |
| `.opencode/AGENTS.md` | Operating rules — the safety contract |
| `.opencode/commands/curiopuff/` | `arena-next`, `review`, `approve`, `publish`, `status`, `retry-instagram`, `doctor` |
| `pipeline/` | Control + trust plane (stdlib only) |
| `brand/curiopuff_style_bible.md` | v2, transcribed from the studio's `lib.js` and `STYLE.md` |
| `topics/topics.xlsx` | Topic intake queue |
| `episodes/<id>/episode.json` | **The manifest** — the single source of truth |
| `state/ledger.jsonl` | Append-only audit trail (gitignored) |
| `tests/` | Hermetic suite, no network, no real credentials |

### The pipeline package

| Module | Job |
| --- | --- |
| `core.py` | paths, hashing, atomic JSON |
| `manifest.py` | the episode document, approvals bound to bytes |
| `states.py` | the only legal state transitions |
| `gate.py` | pure, offline validation — allowed to say no |
| `ledger.py` | append-only events with idempotency keys |
| `media.py` | ffprobe facts (resolution, codecs, duration, fps) |
| `storyboard.py` | lint the scene plan **before** rendering it |
| `voice.py` | narration release policy (blocks Edge-TTS) |
| `sheet.py` | topic sheet read + status write-back |
| `brand.py` | brand-drift check against the studio's real palette |
| `adapters/youtube.py` | private-only upload |
| `adapters/instagram.py` | Reels container lifecycle + resume |

## Setup

```bash
python3 -m pip install -r requirements.txt   # sheet, Gemini script, Drive and YouTube clients
python3 -m venv mic_check/.venv
mic_check/.venv/bin/pip install -r mic_check/requirements.txt  # Gemini TTS + audio tools
python3 -m pipeline doctor                  # environment, studio, brand drift
```

Credentials — only needed for a real publish, never in git, always 0600:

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

## Hindi narration → Arena

Topic discovery and source selection remain human-curated in the topic sheet;
`topic-audit` detects duplicates and `topic-next` chooses among unique pending
rows. The row must contain reviewed key points and source URLs. Draft,
fact-check and edit the script before accepting its hash; narration refuses to
run until that acceptance matches the current script bytes.

```bash
python -m pipeline topic-audit
python -m pipeline topic-next
python -m pipeline init <episode_id>
python -m pipeline script-draft <episode_id>
# review/edit episodes/<episode_id>/narration_script_hi.md
python -m pipeline script-accept <episode_id>
python -m pipeline narrate <episode_id>
python -m pipeline auth drive-upload
python -m pipeline drive-handoff-init
python -m pipeline audio-upload <episode_id> --folder-id <folder-id>
```

Share the handoff folder with Arena. Use the prompt in
[`docs/ARENA-AUDIO-HANDOFF-PROMPT.md`](docs/ARENA-AUDIO-HANDOFF-PROMPT.md).
Arena's final video returns through the existing **read-only** Drive ingest
path. YouTube remains private-only and requires a current human approval.

Optional Telegram worker: store `TELEGRAM_BOT_TOKEN` and
`TELEGRAM_ALLOWED_USER_ID` in `~/.config/curiopuff/telegram.env` with mode
0600, then run `python -m pipeline telegram-bot` in a persistent user service.
It can record exact approval and schedule reminders. It requires a separate
`/publish <episode_id> PUBLISH` command at the due time and never publishes
unattended.

## Arena return and release

Arena writes the exact package from
[`docs/ARENA-HANDOFF.md`](docs/ARENA-HANDOFF.md), then uploads
`return_manifest.json` last. Curio checks the folder without downloading:

```bash
python -m pipeline auth drive
python -m pipeline ingest <episode_id> --folder-id <render-folder-id> \
  --expect-sha256 <approved-video-sha256> --dry-run
```

After reviewing the plan, rerun without `--dry-run`, then complete Curio's
separate QC and fact review before the normal review, approval and private
publish commands. Arena's render report is not Curio QC or fact approval.

## State machine

```text
planned → briefed → rendering → rendered → validated → review_ready
        → approved → published

any state → blocked | failed   (needs a written reason; resumes explicitly)
```

`produce` never publishes. `publish` never renders.

## What the gate enforces

Offline, pure, no bypass flag:

1. Every artifact exists, is non-empty, and matches its recorded SHA-256.
2. 1080×1920, H.264 video, AAC audio, both streams present, 3–60 s.
3. The narration engine is allowed by `brand/voice_policy.json`. Edge-TTS is
   blocked outright — the studio's own release decision says
   `approved_for_publish: false`.
4. Curio's own QC report says `PASS`; Arena's report is external evidence only.
5. A human has accepted the fact review claims.
6. Sources exist and every source is on the topic sheet row.
7. Title, description and tags are present; title ≤ 100 (warn > 70).
8. Optional per-episode rules: banned phrases absent, required phrases present.
9. Instagram approval additionally requires a caption and exactly one of
   `thumbOffsetMs` (inside the video) or `coverUrl`.

Then approval additionally requires the exact phrase, and Instagram additionally
requires a prior YouTube-private publish.

## Safety properties

- Dry run makes **zero** network calls and needs no approval.
- `yes` / `ok` / "looks good" are refused; only the five exact phrases work.
- An approval is void the moment the video **or the metadata** changes hash.
- Publishing the same `{episode, platform, hash}` twice is impossible: the
  ledger's idempotency key can only be written once.
- Instagram writes the container to the manifest before polling, so a retry
  resumes by container id instead of re-uploading the MP4.
- YouTube uploads `private`; there is no code path to `public` in the adapter.
- Credentials are only ever *stat*-ed by `doctor`, never read or printed.
- `state/`, renders, logs and credentials are gitignored.

## Brand drift

`python -m pipeline doctor` compares the Style Bible's hex values against
`export const C` in the studio's `lib.js`. A colour in the bible that the
studio does not own is reported as drift. The studio always wins.

This exists because an earlier revision of the bible invented an entire
palette. A render built on it would have been off-brand.

## Tests

```bash
python3 -m pytest tests -q
```

148 tests, hermetic: synthetic 1080×1920 media, a fake studio root, a temp topic
sheet, and a temp ledger. No network, no real credentials, no writes outside
`tmp`.

## First live run

Episode 3 only (`ep03_phantom_vibration`), YouTube private only. Instagram stays
locked until that result has been reviewed. Public is a separate, later
approval.

## Historical artifacts

The old `uploader/publish.py` is retired. `episodes/*/arena_handoff.md` is
kept for history and is not read by anything.
