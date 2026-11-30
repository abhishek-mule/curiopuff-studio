---
description: Pull Arena's render result, verify it, download artifacts, dry-run, then stop for review
---

Run the second half of the CurioPuff workflow defined in `.opencode/AGENTS.md`.
**This command never publishes.** It ends at the review prompt.

Target episode: `$1` (required — if empty, ask for it).

## 1. Pull

```bash
git pull --ff-only
```

Then read `episodes/$1/arena_result.json`.

- **File missing** → stop: "Arena has not written a result yet." Show the
  path and suggest re-running later. Do not download anything.
- `status` != `render_complete` → stop. If `render_failed`, print
  `failure_reason` and `warnings` verbatim, set the sheet status to `failed`
  or `blocked`, and suggest the recovery action.

## 2. Verify the manifest

For each entry in `artifacts[]`, require `name`, `drive_file_id`, and
`sha256`. Required names:

- `<episode_id>.mp4`
- `<episode_id>_cover.jpg`
- `<episode_id>.publish.json`

Any missing field, missing artifact, or missing Drive file ID → **blocked
render**, not a publishable episode. Stop and report the exact gap.

Also verify `resolution` == `1080x1920`, `video_codec` == `h264`,
`audio_codec` == `aac`, and `duration_sec` within 3–60.

## 3. Download

Fetch the three files from Drive folder
`CurioPuff Studio / 02_Episode_Renders` into `~/CurioPuff/renders/` using
their `drive_file_id`. Verify:

- all three exist and are non-empty
- each local SHA-256 **matches the manifest hash** — a mismatch is a blocked
  render, stop and report it

Record paths, hashes, and byte sizes in `episodes/$1/state.json`, set status
`downloaded`.

## 4. Dry-run

```bash
python3 uploader/publish.py $1 --dry-run
```

Zero network calls by design. On failure, list each error with its fix, set
the sheet status to `blocked`, and stop — never show an approval prompt for a
failed validation.

On success, set status `needs_review` (sheet + `state.json`).

## 5. Review package + stop

Print the dry-run output in full: duration, resolution/codec, cover frame,
YouTube title/description/tags, Instagram caption/hashtags, citations, all
three SHA-256 hashes, warnings, PASS/FAIL.

Then stop with:

```text
Please review:
~/CurioPuff/renders/<episode_id>.mp4
~/CurioPuff/renders/<episode_id>_cover.jpg

Reply with:
APPROVE YOUTUBE PRIVATE
APPROVE INSTAGRAM
APPROVE BOTH
REJECT
REVISE
```

A plain "yes" or "ok" is not an approval — ask for the exact phrase.
Remember: Arena's `render_complete` is not approval. Only the operator's
phrase moves this episode to an approved state.

## Hard rules

- Never download into the repo — artifacts go to `~/CurioPuff/renders/`.
- Never publish, upload, or modify external content.
- Never treat an Arena commit as approval.
- On any failure: preserve partial state, show the exact error, recommend the
  next recovery command, never silently retry.
