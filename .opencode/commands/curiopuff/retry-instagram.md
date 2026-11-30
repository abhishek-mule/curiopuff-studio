---
description: Resume a failed Instagram publish without re-uploading the MP4
---

Resume the Instagram publish for episode `$1`.

1. Read `episodes/$1/state.json` and the latest record for `$1` in
   `uploader/published_log.json`. Report the container state
   (`IN_PROGRESS` / `FINISHED` / `PUBLISHED` / `ERROR` / `EXPIRED`).
2. If the container is already `PUBLISHED`, stop — do not create a new
   container. Report the existing media ID and permalink.
3. Confirm the operator still wants to resume. This is a publish action, so
   require the exact approval phrase `APPROVE INSTAGRAM` (or `APPROVE BOTH`)
   for this episode, bound to the current file hashes.
4. Re-run the dry-run first; it must pass.
5. Resume with the uploader (it queries the existing container first and
   never re-uploads while a valid one exists):

   ```bash
   python3 uploader/publish.py $1 --destination instagram \
     --approval "APPROVE INSTAGRAM"
   ```

   Only if the container is `ERROR`/`EXPIRED`, and only on the operator's
   explicit request, add `--fresh-ig-container` and say so out loud.

6. Report the outcome: media ID, permalink, audit record, topic-sheet status.
   On failure again, preserve state and show the exact error — never silently
   retry, never create a duplicate container.
