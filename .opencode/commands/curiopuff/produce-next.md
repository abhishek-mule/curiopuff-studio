---
description: Select a topic, create brief + Arena handoff, commit to GitHub, then stop
---

Run the first half of the CurioPuff production workflow defined in
`.opencode/AGENTS.md`. **This command stops after committing the handoff. It
never downloads, validates, or publishes anything.**

Requested episode: $ARGUMENTS (empty = highest-priority `pending` row in
`topics/topics.xlsx`).

Steps:

1. **Select topic.** Lowest `priority` among `pending`, then sheet order. If
   two tie on priority, ask which. If none qualify, stop.
2. **First-run guard.** First live run: Episode 3 or 4 only, YouTube private
   only, Instagram locked until the YouTube-private result is reviewed.
3. **Required-field guard.** Refuse if `topic`, `key_points`, or `sources`
   are empty. Never invent them.
4. **Create brief** at `episodes/<episode_id>/brief.md` from
   `episodes/_template/brief.md`.
5. **Create handoff** at `episodes/<episode_id>/arena_handoff.md` with the
   GitHub contract (files to read, render requirements, completion contract,
   content rules). Reference the Style Bible by path — do not paste it.
6. **Init state** `episodes/<episode_id>/state.json` from the template, status
   `sent_to_arena`.
7. **Update the sheet** status to `sent_to_arena`.
8. **Commit and push to GitHub.** Commit only `episodes/<id>/`,
   `topics/`, and `brand/` changes:

   ```bash
   git add episodes topics brand
   git commit -m "arena(<episode_id>): brief + render handoff"
   git push
   ```

   `git push` requires operator approval — wait for it. If the remote is not
   configured, say so and stop; do not invent a repository URL.

9. **Stop and print exactly:**

   ```text
   Handoff ready. Send it to Arena.

   Episode:  <episode_id>
   Commit:   <short sha>
   Handoff:  episodes/<episode_id>/arena_handoff.md

   Tell Arena to read episodes/<episode_id>/arena_handoff.md via its GitHub
   connector, render, upload artifacts to
   CurioPuff Studio / 02_Episode_Renders, and write back
   episodes/<episode_id>/arena_result.json.

   When Arena reports done, run:
   opencode run "/curiopuff/check-arena <episode_id>"
   ```

Do **not** proceed to download, validation, or publishing. Do **not** treat an
Arena `arena_result.json` as approval — only an exact approval phrase does.

Current sheet status:

!`python3 - <<'PY'
import openpyxl, pathlib
p = pathlib.Path("topics/topics.xlsx")
if not p.exists():
    print("topics/topics.xlsx not found")
else:
    ws = openpyxl.load_workbook(p, read_only=True).active
    for row in ws.iter_rows(values_only=True):
        print(" | ".join("" if c is None else str(c) for c in row))
PY`
