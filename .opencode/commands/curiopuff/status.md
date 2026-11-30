---
description: Show CurioPuff production status across topics, episodes, and publishes
---

Report CurioPuff Studio status. Read-only — change nothing.

1. Topic sheet: print every row of `topics/topics.xlsx`
   (`episode_id | status | priority | working_title`), plus which row would be
   selected next (first `pending`, priority ascending, then row order).
   If two pending topics tie on priority, ask the operator which to produce.
2. Episode state: for each directory in `episodes/` (skipping `_template`),
   summarize `state.json` — status, dry-run passed, approval phrase, YouTube
   video ID, Instagram container/media state.
3. Renders: list files in `~/CurioPuff/renders/` with sizes.
4. Audit: count records in `uploader/published_log.json` and show the most
   recent entry's episode, destination, and outcome (no secrets, no tokens).
5. Flag anything stuck: episodes in `failed`, dry-run failures, Instagram
   containers left `IN_PROGRESS`/`FINISHED` but unpublished (point at
   `/curiopuff/retry-instagram <episode_id>`), and duplicate-publish warnings.

End with a one-line "Next action" recommendation.
