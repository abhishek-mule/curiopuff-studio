# CurioPuff Studio

Local-first episode production. One topic in, one gated, human-approved
publish out.

```text
topics.xlsx → brief → AutoMake render → hard gate → YOUR REVIEW
            → exact approval phrase → dry-run → typed PUBLISH
            → YouTube private / Instagram Reel → manifest + ledger
```

Rendering happens locally in the **AutoMake** studio (voice, render and QC all
live there). This repo is the orchestrator and the trust layer: it decides what
happens next and whether it is allowed to happen.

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
| `.opencode/commands/curiopuff/` | `produce-next`, `review`, `approve`, `publish`, `status`, `retry-instagram`, `doctor` |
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
| `adapters/studio.py` | invokes `AutoMake` and stamps artifacts |
| `adapters/youtube.py` | private-only upload |
| `adapters/instagram.py` | Reels container lifecycle + resume |

## Setup

```bash
python3 -m pip install -r requirements.txt   # openpyxl; Google libs for publishing
python3 -m pipeline doctor                  # environment, studio, brand drift
```

Credentials — only needed for a real publish, never in git, always 0600:

```text
~/.config/curiopuff/youtube_client_secret.json   # OAuth client (Desktop app)
~/.config/curiopuff/youtube_token.json           # written by `pipeline auth youtube`
~/.config/curiopuff/meta.env                     # IG_USER_ID=... / META_ACCESS_TOKEN=...
```

## Daily loop

```bash
opencode run "/curiopuff/produce-next"        # init → render → validate, stops
opencode run "/curiopuff/review ep03_phantom_vibration"
opencode run "/curiopuff/approve ep03_phantom_vibration APPROVE YOUTUBE PRIVATE"
opencode run "/curiopuff/publish ep03_phantom_vibration youtube"
opencode run "/curiopuff/status"
```

Or directly:

```bash
python -m pipeline init     ep03_phantom_vibration --project projects/2026-12-01_phantom-vibration
python -m pipeline preview  ep03_phantom_vibration            # cut sheet + lint, no render
python -m pipeline produce  ep03_phantom_vibration
python -m pipeline facts    ep03_phantom_vibration            # read every claim
python -m pipeline facts    ep03_phantom_vibration --accept   # human attestation
python -m pipeline review   ep03_phantom_vibration            # gate + package
python -m pipeline approve  ep03_phantom_vibration --phrase "APPROVE YOUTUBE PRIVATE"
python -m pipeline publish  ep03_phantom_vibration --platform youtube --dry-run
python -m pipeline publish  ep03_phantom_vibration --platform youtube
```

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
4. Studio QC report says `PASS`.
5. A human has accepted the fact review claims.
6. Sources exist and every source is on the topic sheet row.
7. Title, description and tags are present; title ≤ 100 (warn > 70).
8. Optional per-episode rules: banned phrases absent, required phrases present.
9. Instagram approval additionally requires a caption and exactly one of
   `thumbOffsetMs` (inside the video) or `coverUrl`.

Then approval additionally requires the exact phrase, and Instagram additionally
requires a prior YouTube-private publish.

## Before a render

```bash
python -m pipeline preview <id>
```

Compiles the studio's scene plan without rendering, then lints it: template
boilerplate, duplicated words, 1.5–3.5 s beats, 1–3 word captions, ≤2 mascot
scenes, a Curiosity Reveal, and sources in the script.

The studio's fallback planner fails this lint by design — it produces lines like
"At first glance it looks simple" and a literal "why why". A blocked preview is
never rendered.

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

55 tests, hermetic: synthetic 1080×1920 media, a fake studio root, a temp topic
sheet, and a temp ledger. No network, no real credentials, no writes outside
`tmp`.

## First live run

Episode 3 only (`ep03_phantom_vibration`), YouTube private only. Instagram stays
locked until that result has been reviewed. Public is a separate, later
approval.

## Legacy

The Arena-over-GitHub handoff and the old `uploader/publish.py` are retired.
Rendering is local now. `episodes/*/arena_handoff.md` is kept for history and is
not read by anything.
