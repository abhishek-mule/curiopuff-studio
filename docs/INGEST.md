# Drive ingestion — Phase 6

Status: **implemented and hermetically tested; not yet run against the real
EP04 Drive folder.** No real Arena return package has been observed locally,
so no real ingestion is claimed. See "Current blockers" below.

## The rule

Arena renders. Drive carries. Curio verifies.

`pipeline ingest` never renders, never narrates and never publishes. Its Drive
credential is read-only and is kept separate from the narration uploader. It
pulls a package into `state/staging/`, validates every byte, recomputes every hash
itself, and only then promotes the files into `episodes/<episode_id>/package/`
and stamps the manifest. It never writes to Drive.

## Package contract

The folder must contain exactly these ten files, with these exact names:

| Role | Filename |
| --- | --- |
| video | `<episode_id>.mp4` |
| cover | `<episode_id>_cover.jpg` |
| sidecar | `<episode_id>.publish.json` |
| timeline | `timeline.json` |
| narration provenance | `narration_provenance.json` |
| asset manifest | `asset_manifest.json` |
| clearance | `curio_clearance.json` |
| master audio | `master.m4a` |
| Arena render report | `render_report.json` |
| return commit marker (uploaded last) | `return_manifest.json` |

A missing role, a duplicate role, an unexpected file, or a zero-byte file is a
hard refusal. Ingestion never substitutes a file it did not expect. Finder
droppings (`.DS_Store`, `Thumbs.db`) are ignored.

`return_manifest.json` must use `curiopuff.arena-return/1` and enumerate every
other role exactly once with its filename, byte count and SHA-256. The marker
is uploaded last; Curio verifies its Drive modified time is newest, then
recomputes every listed hash from the downloaded bytes. See
[`ARENA-HANDOFF.md`](ARENA-HANDOFF.md) for the formal schema and packager
command.

`render_report.json` must use `curiopuff.arena-render/1`, identify the same
episode, report `PASS`, and bind the source narration hash and rendered video
hash. It remains Arena evidence; Curio independently probes the media and
still requires its own QC report and human fact review before approval.

The sidecar must declare a supported schema version (`sidecar_version: 1` or
`schemaVersion: "curiopuff.sidecar/1"`), its `episode_id`, and a YouTube
metadata block. If it names `video_file`/`cover_file`, those must resolve to
the exact sibling filenames above; path traversal is refused.

`narration_provenance.json` must explicitly state `engine`, `voice` and
`license`. Accepted shapes:

```json
{"engine": "kokoro", "voice": "am_michael", "license": "apache-2.0"}
```

```json
{"voice": {"engine": "kokoro", "voice": "am_michael", "license": "apache-2.0"}}
```

If the sidecar also carries a `voice` block, the two declarations must agree.
A blocked engine (Edge-TTS) or blocked licence fails ingestion outright.

## Voice provenance

An ingested render is **declared**, not audited. Curio did not run the
narration, so the gate applies `brand/voice_policy.json` to the declaration and
emits an unsuppressible warning:

```text
voice: DECLARED by arena — not audited by Curio: kokoro / am_michael (apache-2.0)
```

The approval record stores `voice_provenance: "declared"`. Never present a
declared narration as an audited one.

## Auth (read-only)

Create a Desktop-app OAuth client with the Drive API enabled, save it at
`~/.config/curiopuff/drive_client_secret.json` (0600), then:

```bash
python -m pipeline auth drive
```

The token is stored at `~/.config/curiopuff/drive_token.json` (0600). Curio
requests `https://www.googleapis.com/auth/drive.readonly` only. A token with
broader Drive scopes is refused.

Outbound narration uses a separate OAuth app/token at
`drive_upload_client_secret.json` / `drive_upload_token.json` and the narrower
`drive.file` scope. Never reuse the read-only ingestion token for writes.

## Commands

Prerequisites, in order:

1. `~/.config/curiopuff/drive_client_secret.json` exists (0600).
2. `python -m pipeline auth drive` has stored a read-only token.
3. `topics/topics.xlsx` has a row for the episode with a real topic and
   source URLs, and `python -m pipeline init <episode_id>` has created the
   manifest. `ingest` binds the package to an existing manifest; it never
   creates a topic or a source.

```bash
# 1. list and plan; downloads nothing
python -m pipeline ingest ep04_troxler_fading \
  --folder-id 1AShNgNqAQwNjnFb_BNY6Nm6SWr1zq8Xc \
  --expect-sha256 e7a9f4cdc234960bde86fc2a8c40aee69afa632c9eabdc2ead5fc05e9a00bb6b \
  --dry-run

# 2. download, validate, promote, stamp; still no approval and no publish
python -m pipeline ingest ep04_troxler_fading \
  --folder-id 1AShNgNqAQwNjnFb_BNY6Nm6SWr1zq8Xc \
  --expect-sha256 e7a9f4cdc234960bde86fc2a8c40aee69afa632c9eabdc2ead5fc05e9a00bb6b
```

The approved SHA-256 is mandatory. Ingestion refuses to guess which render is
authorized.

## What is validated

1. Exact filename plan, no missing/duplicate/unexpected/zero-byte roles.
2. Every download is assembled in a `.part` file and resumed with `Range`.
   A staged file is reused only for the same Drive id, size and modified time.
3. The MP4 SHA-256 is recomputed locally and must equal `--expect-sha256`.
4. `ffprobe`: 1080x1920, H.264 + AAC, both streams, 3–60 s.
5. Identity: sidecar and every JSON document agree on `episode_id`; sidecar
   `content_hash`, when present, agrees with the downloaded MP4.
6. Metadata: non-empty `youtube.title`, `youtube.description`, `youtube.tags`.
7. Sources: if the sidecar lists sources, they must equal the manifest's
   sources exactly. A superset is a mismatch, not an addition.
8. Cover: valid JPEG magic; if the sidecar names a cover hash, it must match.
9. Master audio: MP4/M4A `ftyp` container.
10. Declared voice: explicit engine/voice/licence, allowed by policy.

Failures leave the episode manifest unchanged and the staging directory intact,
so a retry resumes rather than restarting.

## Evidence and approval binding

The evidence hash covers every stamped role, including the ingestion report:

```text
video, cover, sidecar, metadata, timeline, narration, assets, clearance,
master_audio, qc, fact_review, script, ingest_report
```

`manifest.evidence_sha()` re-hashes the files on disk. An approval records both
`content_sha256` (the MP4) and `evidence_sha256` (the whole package). Changing
one byte of the cover, timeline, sidecar, provenance or report voids the
approval even if the MP4 is untouched.

The ingestion report lives in `state/ingest/<episode_id>/` and is itself a
stamped artifact. It is never hand-edited; a hand-edit voids approval.

## Idempotency

The ledger key is `{episode_id}:ingested:{video_sha256[:32]}`. A second ingest
of the same package returns the prior report as a duplicate, downloads nothing,
re-stamps nothing and appends no second ledger event.

If the ledger already has the event but the manifest was not stamped (a crash
between the two), ingestion refuses rather than inventing a recovery. Restore
the manifest from backup and inspect `state/ledger.jsonl`.

## Out-of-band

An ingested episode is marked `intake: "out_of_band"` on the manifest and
`out_of_band` on the topic sheet. `produce` refuses it even if the sheet is
edited back to `pending`: re-rendering would produce different bytes and
invalidate the approved package. The marker is also excluded from
`next_pending`/`produce-next`.

## Frozen episodes

`ep01_`, `ep02_` and `ep03_` are published history. `manifest.save`,
`sheet.set_status`, approval, rejection, publish, ingest, migrate, preview and
produce all refuse them before touching disk.

## Current blockers (real EP04)

- No `~/.config/curiopuff/` credentials; `auth drive` has not been run.
- No real ten-file Arena return package has been observed on this machine.
  The enforced schema is implemented but awaits validation against Arena's
  actual output.
- `topics/topics.xlsx` has no `ep04_troxler_fading` row and no validated
  source URLs for it. Do not invent one.
- The package does not include a Curio `qc_report.json` or
  `fact_review.json`. Ingestion therefore stops at `rendered`; `review` will
  correctly block on `qc` and `facts` until those reviewed artifacts exist.
  This document does not pretend `curio_clearance.json` is either of them.
