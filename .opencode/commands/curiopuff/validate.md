---
description: Validate a CurioPuff episode render locally (no network calls)
---

Validate episode `$1` only. Do not publish anything.

1. Run the local dry-run:
   ```bash
   python3 uploader/publish.py $1 --dry-run
   ```
2. Report the review package exactly as printed: duration, resolution/codec,
   cover frame, YouTube title/description/tags, Instagram caption/hashtags,
   citations, SHA-256 hashes, warnings, errors, PASS/FAIL.
3. If it FAILED, list each error and the fix required. Never proceed to an
   approval prompt for a failed validation.
4. If it PASSED, remind the operator of the exact approval phrases:
   `APPROVE YOUTUBE PRIVATE`, `APPROVE INSTAGRAM`, `APPROVE BOTH`, `REJECT`,
   `REVISE`.

A dry run must make zero network calls to YouTube or Meta — if you find
yourself reaching for any upload code, stop.
