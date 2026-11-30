---
description: Publish an approved CurioPuff episode (requires exact approval phrase)
---

Publish episode `$1` using the local uploader.

Preconditions — stop and report if any fail:

1. `python3 uploader/publish.py $1 --dry-run` passes.
2. The operator has supplied an exact approval phrase for this episode:
   `APPROVE YOUTUBE PRIVATE`, `APPROVE INSTAGRAM`, or `APPROVE BOTH`.
   A plain "yes"/"ok" is NOT approval — ask for the exact phrase.
3. The approval's file hashes match the current artifacts (if the MP4, cover,
   or sidecar changed since the dry-run, re-run the dry-run and re-ask).

Then run, mapping the phrase to `--destination`:

```bash
python3 uploader/publish.py $1 --destination youtube \
  --approval "APPROVE YOUTUBE PRIVATE"
```

```bash
python3 uploader/publish.py $1 --destination instagram \
  --approval "APPROVE INSTAGRAM"
```

```bash
python3 uploader/publish.py $1 --destination both \
  --approval "APPROVE BOTH"
```

Rules:

- Never add `--force` / `--force-reason` unless the operator explicitly asks
  to re-publish an already-published destination, and quote their reason.
- Never change YouTube privacy from `private`. Public needs separate approval.
- The uploader requires its own interactive `PUBLISH` confirmation (or
  `--confirm PUBLISH` when the operator has explicitly pre-confirmed
  non-interactively). Do not bypass it.
- On failure: show the exact error, preserve state, and give the recovery
  command (`/curiopuff/retry-instagram $1` for Instagram). Never silently retry.

After a successful publish, report: YouTube video ID + Studio URL + privacy
status, Instagram media ID + permalink, and the audit record location
(`uploader/published_log.json`). Confirm the topic sheet status was updated.
