# Arena ⇄ Curio handoff contract

Status: **implemented and enforced locally; not yet verified against a real Arena return package.**

The contract and validator are implemented, but that does not prove Arena
conforms. The repo has never held a real Arena `.publish.json` file:

```console
$ find /home/julfi -maxdepth 6 -name "*.publish.json" -not -path "*/node_modules/*"
(no results)
```

The field list below is Curio's contract, not an observed Arena output. Treat
it as mandatory and fail closed until the first real package validates.

## What is actually verified

| Claim | Evidence | Verdict |
| --- | --- | --- |
| The studio writes a `.publish.json` | `grep -rln "sidecar\|content_hash\|thumbOffsetMs"` across `AutoMake/` → **no matches** | **false** — nothing in the local studio emits it |
| A sidecar schema exists in this repo | `arena_handoff.md` § Sidecar contract lists 12 fields | true, but it is *our request*, not Arena's output |
| EP03 was rendered in Arena | operator statement only | unverified — I have no Drive access |
| EP01/EP02 renders exist | operator statement only | unverified |
| `episodes/_template/arena_result.json` describes a real run | it is an empty placeholder with `status: render_failed` | it is a template, never filled in |

Consequence: do not treat the schema as observed. Validate the first Arena
return package against this contract before using it for release.

## The contract we ask Arena to honour

One sidecar per episode, beside the MP4 and the cover:

```text
02_Episode_Renders/
  <episode_id>.mp4
  <episode_id>_cover.jpg
  <episode_id>.publish.json
  timeline.json
  narration_provenance.json
  asset_manifest.json
  curio_clearance.json
  master.m4a
  render_report.json
  return_manifest.json       # uploaded last; commit marker
```

The filename pattern is the only thing ingest should infer from. Fields:

| Field | Type | Required | Why Curio needs it |
| --- | --- | --- | --- |
| `episode_id` | string | yes | identity; must equal the manifest's id, or ingest refuses |
| `sidecar_version` | int | yes | lets the schema evolve without silently reinterpreting old files |
| `video_file` | string | yes | must resolve to the MP4 in the same directory |
| `cover_file` | string | yes | must resolve to the JPG |
| `content_hash` | string | yes | SHA-256 of the MP4 as Arena computed it; Curio **recomputes and compares** |
| `thumbOffsetMs` | int | yes | Instagram cover frame; must fall inside the video |
| `youtube.title` | string | yes | ≤ 100 chars; gate warns > 70 |
| `youtube.description` | string | yes | non-empty |
| `youtube.tags` | string[] | yes | ≥ 1 |
| `instagram.caption` | string | yes | required by the Instagram approval rule |
| `instagram.hashtags` | string[] | yes | may be empty, but the key must exist |
| `sources` | string[] | yes | must match the manifest's sources exactly |
| `voice` | object | **yes (new)** | `{engine, voice, license}` — see below |

The folder also contains the exact eight ingested evidence files listed above,
plus `render_report.json` and `return_manifest.json`. Their formal schemas are
[`arena-render-report-v1.schema.json`](schemas/arena-render-report-v1.schema.json)
and [`arena-return-v1.schema.json`](schemas/arena-return-v1.schema.json).

## Return manifest: commit marker

Arena writes all package artifacts, closes them, then runs:

```bash
python3 scripts/package_arena_return.py <episode_id> \
  --package-dir episodes/<episode_id>/package
```

The command probes the MP4, checks the render report against the output video
and the source narration hash, hashes every required artifact, and atomically
writes `return_manifest.json` last. The manifest lists every other role with
its exact filename, byte count and SHA-256. It intentionally does not contain
its own hash; Curio hashes the marker and records it in the ingestion evidence.

Upload all artifacts to `02_Episode_Renders` first and the return manifest
last. Ingestion independently checks that the Drive marker's `modifiedTime` is
no earlier than any other package file, verifies every listed size and hash,
reprobes the MP4, and refuses missing, duplicate or unexpected files before
promoting any bytes. This is a commit marker, not proof that Arena is trusted.

`render_report.json` uses `curiopuff.arena-render/1`, must say `PASS`, and must
bind the exact input narration SHA-256 and output video SHA-256. Curio still
performs its own codec, dimensions, duration and stream checks; Arena's report
does not satisfy Curio's separate QC or fact-review requirements.

The last row is the only addition. It exists because Curio cannot audit a
video it did not render, and "trust me" is not a provenance record.

`content_hash` is a *claim*, not a trust anchor. Curio hashes the MP4 itself
and refuses on mismatch. Arena's hash is only useful as an early warning that
the file was truncated in transit.

## The voice problem, stated plainly

The current gate (`pipeline/gate.py::_check_voice`) re-reads
`data/voice_generation_log.json` from the studio project and hash-compares it
to the value stamped at render time. That is a *strong* check: it can catch a
narration swapped after approval.

An Arena-rendered MP4 has no such file on this machine. So today:

```console
$ python -m pipeline review ep03_phantom_vibration
  FAIL voice: manifest has no studio project — cannot audit the narration
```

Every ingested render would be blocked at the voice check, forever. That is
correct behaviour for the code as written, and wrong for the new architecture.
The fix is two explicit provenance modes, never a silent downgrade:

| Mode | Used when | Gate behaviour | Shown in review as |
| --- | --- | --- | --- |
| `audited` | Curio ran the render locally (AutoMake) | current behaviour, unchanged | `voice: audited (kokoro/am_michael, Apache-2.0)` |
| `declared` | Curio ingested an external render (Arena) | policy check on the sidecar's `voice` block; **always** a warning | `voice: DECLARED by Arena — engine, voice and licence are unverified` |

Rules for `declared`:

1. `engine` must be allowed by `brand/voice_policy.json`
   (`gemini`, `kokoro`, `fish`). `edge-tts` remains a hard block.
2. `license` must not be `under_review`, `unknown`, or
   `proprietary-unverified`.
3. The warning is not suppressible and is printed in `review`, in the
   approval prompt, and in the ledger entry.
4. The approval records `voice_provenance: "declared"`, so an approval on a
   declared render is visibly weaker than one on an audited render — by
   design, at the point where a human reads it.

If Arena cannot state engine/voice/licence, the episode is not publishable.
That is the honest answer: an unverifiable narrator is an unlicensed narrator
as far as a release gate is concerned.

## Ingest algorithm (what `pipeline ingest` must do)

```text
1  locate <episode_id>.publish.json in the inbox
2  refuse if episode_id != manifest.episode_id
3  refuse if sidecar_version is unknown (fail closed, no best-effort parse)
4  resolve video_file / cover_file; refuse on path escape or missing file
5  sha256 the MP4; refuse if != content_hash
6  ffprobe the MP4: 1080x1920, h264 + aac, 3–60 s, both streams
7  assert manifest.sources == sidecar.sources (set equality, no additions)
8  project the sidecar into artifacts/metadata.json + artifacts/qc.json
   stub, and record voice provenance
9  stamp artifacts.{video,cover,sidecar} with path, sha256, bytes
10 state rendered, ledger event `ingested` keyed on the MP4 hash
11 print the gate report; stop. Ingest never approves and never publishes.
```

Refusal is always a named error with the offending field, never a partial
ingest. A half-written manifest is worse than no ingest.

## Reconciliation, not re-rendering

EP03 exists (per the operator). Re-rendering it would produce different
bytes, a different hash, and therefore a different episode. The rule:

```text
if artifacts.video.sha256 == sha256(inbox/<id>.mp4):
    ingest is a no-op, print "already ingested"
else:
    ingest stamps a NEW hash, which voids every prior approval
```

`python -m pipeline produce ep03_phantom_vibration` must stay un-run. Its
storyboard preview is blocked on 5 lint failures anyway, and the video it
would produce is not the video that already exists.

## What Curio takes from Arena, and what it refuses

| Arena capability | Curio's stance |
| --- | --- |
| research, script, narration, animation, render | **accepted as input**, never re-implemented |
| visual QA contact sheet (`qa_episode.mjs`) | accepted as *evidence*; Curio runs its own independent checks |
| word-level Whisper alignment | accepted as caption source; Curio checks chunk length in the sidecar |
| `.publish.json` | accepted as the handoff, extended only with `voice` |
| `prepare_episode.py` | not called — narration is Arena's job now |
| Arena's own "QA passed" verdict | **downgraded to a claim.** Curio's gate re-probes the file. |
| Arena's voice claim | accepted only as `declared`, and surfaced to the human |

## Independent release checks (Curio's own, non-delegable)

1. SHA-256 recomputed locally, not read from the sidecar.
2. Container/codec/resolution/duration via `ffprobe` — not via the sidecar.
3. Audio stream actually present and non-silent (mean volume threshold).
4. Cover image opens, is 1080x1920 or 9:16, and is ≤ 8 MB (IG limit).
5. `thumbOffsetMs` inside `[0, duration_ms)`.
6. Metadata length limits, banned phrases, required phrases.
7. Sources present in the topic-sheet row.
8. Duplicate detection: the same `video.sha256` may not appear on two
   episode ids, and may not be published twice.
9. Approval phrase exact-match, bound to this hash.
10. Instagram locked until a YouTube-private publish exists and is reviewed.
