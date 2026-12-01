# CurioPuff Pipeline — Design

**Status:** v2 design, replacing the parallel `curio/uploader/publish.py` and
superseding the approval path in `AutoMake/scripts/approve_publish.py`.

## The problem in one line

There are **four** half-pipelines (AutoMake `curiopuff`, `scripts/factory.py`,
`nubo/`, `curio/uploader/`), **two** QC definitions, and **three** approval/publish
record stores. Nothing binds "this exact video" to "this approval" to "this upload".

## Principle

> One manifest per episode. One ledger for the whole system. Approval is a
> cryptographic fact, not a boolean someone can set.

Three planes, strict separation:

| Plane | Owner | Owns | Must never |
|---|---|---|---|
| **Content** | AutoMake studio | scene plan → narration → render → QC | touch credentials, publish, approve |
| **Control** | `curio/pipeline` | topic → episode manifest → studio run → gate | render, upload |
| **Trust** | manifest + ledger + gate | hashes, approvals, idempotency, audit | be bypassed by a convenience flag |

## Core primitive: the Episode Manifest

`episodes/<episode_id>/episode.json` — the **single source of truth**. Everything
else (sheet status, audit log, CI) is a projection of it.

```jsonc
{
  "schema": "curiopuff.episode/1",
  "episode_id": "ep03_phantom_vibration",
  "topic": "…",
  "sources": ["https://pubmed.ncbi.nlm.nih.gov/36445195/"],
  "state": "review_ready",
  "studio": { "project": "projects/2026-12-01_phantom-vibration" },
  "artifacts": {
    "video":    { "path": "…/final_1080x1920.mp4", "sha256": "…", "bytes": 6_046_137,
                  "duration_sec": 41.57, "width": 1080, "height": 1920,
                  "video_codec": "h264", "audio_codec": "aac" },
    "metadata": { "path": "…/metadata.json", "sha256": "…" },
    "qc":       { "path": "…/qc_report.json", "sha256": "…", "status": "PASS" }
  },
  "gates": {
    "qc":          { "passed": true,  "at": "…", "report_sha256": "…" },
    "fact_review": { "passed": true,  "at": "…" },
    "human_review":{ "passed": false }
  },
  "approvals": {
    "youtube":   { "phrase": "APPROVE YOUTUBE PRIVATE", "at": "…",
                   "content_sha256": "…", "privacy": "private", "reviewer": "operator" },
    "instagram": null
  },
  "publishes": {
    "youtube":   { "video_id": "…", "url": "…", "at": "…", "privacy": "private",
                   "content_sha256": "…" },
    "instagram": null
  },
  "history": [ { "at": "…", "from": "rendered", "to": "validated", "reason": "…" } ]
}
```

### Why a manifest, not scattered files

The Ep01 approval bug exists because "which project am I approving?" was a
module constant. In the manifest, **the hash of the video is inside the same
document that records the approval**, so "approved" cannot survive a re-render.
Change one byte → `content_sha256` no longer matches → every approval for that
episode is automatically void.

## State machine

```
planned ──brief──► briefed ──render──► rendering ──► rendered
   ▲                                                   │
   │                                                   ▼
   └────────────── blocked ◄──validate fail ──── validated
                                                      │
                                                      ▼
                                                 review_ready
                                                      │ approve(phrase)
                                                      ▼
                                                  approved
                                                      │ publish
                                                      ▼
                                                  published
```

Rules enforced in `states.py`:

- Only declared edges are legal; anything else raises.
- `blocked` and `failed` are reachable from any state and carry a reason.
- `approved` requires **at least one** platform approval bound to the current
  video hash.
- `published` requires **every** approved platform to have a publish record.
- `render` is never allowed to publish; `publish` is never allowed to render.

## Gate (the part that must never be soft)

`gate.check(manifest)` is pure and offline. It blocks unless **all** hold:

1. Every artifact exists and its SHA-256 matches the manifest.
2. Video is 1080x1920, H.264 video, AAC audio, 3–60 s.
3. The narration engine is allowed by `brand/voice_policy.json`. Edge-TTS is
   blocked outright: `AutoMake/docs/voice_release_decision.md` records
   `approved_for_publish: false`. The narration record is re-read from the
   studio project on every check and hash-compared to the render stamp, so a
   swapped voice cannot ride an old approval.
4. Studio QC report exists and `status == "PASS"`.
5. `fact_review.json` exists with ≥1 claim, accepted by a human.
6. Sources are non-empty, and every source in the manifest appears in the
   topic sheet row for this episode.
7. Metadata has a non-empty title, description, and tags.
8. Title ≤ 100 (platform) and warns > 70 (brand).
9. Instagram: a caption and exactly one of `thumbOffsetMs` (inside the video)
   or `coverUrl`, checked **before** approval rather than at upload time.

`gate.approve(manifest, platform, phrase, reviewer)` additionally requires:

- `check()` passes,
- `phrase` is one of the **exact** set and authorizes `platform`,
- writes `approvals[platform]` bound to `artifacts.video.sha256`,
- appends an immutable ledger entry.

No `--force` on the gate. Force exists **only** on publish, and only for
re-publishing a *different* hash, and it is ledgered with a reason.

## Ledger

`state/ledger.jsonl`, append-only, one JSON object per line:

```json
{"ts":"…","episode_id":"…","event":"approval","platform":"youtube",
 "content_sha256":"…","idempotency_key":"ep03:approval:youtube:9f2c…","data":{…}}
```

- `idempotency_key = f"{episode_id}:{event}:{platform}:{content_sha256}"`
- `ledger.has(key)` → the operation already happened; refuse to repeat it.
- Publish **requires** the key to be absent; that is what makes double-upload
  structurally impossible instead of a documented intention.
- The old `library/analytics/publish_audit.jsonl` is imported once, read-only,
  so history isn't lost.

## Adapters

| Adapter | Does | Delegates to |
|---|---|---|
| `studio` | topic → project dir, `make-video`, read `qc_report.json` | `curiopuff make-video` (proven, 14 stages) |
| `youtube` | dry-run payload, resumable upload, private-only | AutoMake `scripts/upload_youtube.py` (`--confirm` gate kept) |
| `instagram` | container create → poll → publish → permalink, resumable | Graph API directly (AutoMake has validators only) |

Each adapter implements:

```python
def dry_run(manifest) -> Payload      # no network
def publish(manifest, approval) -> Receipt
def resume(manifest, state) -> Receipt
```

Adapters **never** decide whether something is approved. They receive an
approval that the gate already validated.

## Idempotency & resume

Every stage is a pure function of `(manifest, inputs)`:

- `render`: skip if `artifacts.video.sha256` matches the file on disk and QC
  passed. Otherwise re-render.
- `validate`: recompute hashes; if they match the manifest, skip.
- `publish`: keyed by `(episode_id, platform, content_sha256)`. Re-running is a
  no-op, not a second upload.
- Crash mid-upload: the adapter records the platform handle (`video_id` /
  `container_id`) in the manifest *before* returning, so `resume` picks up the
  existing object instead of creating a new one.

## Before a render: the storyboard lint

`produce` is not the first command that touches a topic. `preview` compiles the
studio's scene plan in the studio's own interpreter — no render, no narration,
no network — and lints the plan itself:

| Check | Why it exists |
| --- | --- |
| `narration:template` | `deterministic_scene_plan` emits literal boilerplate ("At first glance it looks simple"). Template text means there is no story. |
| `narration:repeat` | The fallback produces "why why your phone…". A duplicated word is a bug, not style. |
| `narration:opener` | `STYLE.md` bans "Did you know", "Welcome back", "In this video". |
| `pacing:scenes` | Every beat must be 1.5–3.5 s. The fallback uses 5–6 s holds. |
| `captions:chunks` | 1–3 words per caption chunk. |
| `mascot:count` | ≤ 2 appearances. Mascot-in-every-scene is the #1 QA pitfall. |
| `reveal` | At least one Curiosity Reveal. |
| `sources` | The compiled script must carry sources; otherwise the fact gate blocks later. |

A blocked preview is never rendered. This is cheaper than a five-minute render
that produces an on-brand-looking video with no story in it.

## Commands

```
python -m pipeline preview  <episode_id>   # scene plan + cut sheet + lint, no render
python -m pipeline produce  <episode_id>   # brief → render (studio) → validate
python -m pipeline review   <episode_id>   # print review package + gate result
python -m pipeline approve  <episode_id> --platform youtube --phrase "APPROVE YOUTUBE PRIVATE"
python -m pipeline publish  <episode_id> --platform youtube [--dry-run]
python -m pipeline status   [<episode_id>]
```

`produce` and `review` never publish. `publish` never renders. There is no
single command that does both.

## Migration & non-goals

- `curio/uploader/publish.py` (947 lines) was the fourth parallel approval
  stack. It was **deleted** in `e420a02`; its resumable-upload and container
  logic is recoverable from `git show f373187:uploader/publish.py` and is
  being ported into `pipeline/adapters/` behind the existing gate. One
  publisher, one gate.
- `AutoMake/scripts/approve_publish.py` is **not fixed in place** (different
  repo, different owners). `pipeline approve` writes the manifest approval,
  and the YouTube adapter is given the validated manifest — the broken script
  is bypassed rather than trusted.
- Arena is the production engine. Curio ingests its output; it does not
  re-implement it. The contract is `docs/ARENA-HANDOFF.md`, and it is
  **unverified until a real `.publish.json` is read** — see
  `docs/IMPLEMENTATION-PROMPT-v3.md` P0.
- No automatic publishing. No public uploads. No bypass flag.
