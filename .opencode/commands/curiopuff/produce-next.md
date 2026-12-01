---
description: Pick the next topic, render it in the local studio, validate, then stop for review
---

Run the first half of the CurioPuff workflow in `.opencode/AGENTS.md`.
**This command never publishes.** It ends at "go review".

Episode: `$1`. If empty, find the highest-priority `pending` row in
`topics/topics.xlsx` (lowest `priority` number). If two rows tie, ask the
operator which one. If nothing is pending, stop and say so.

## 1. First-run guard

If this is the first live episode, it must be Episode 3 and YouTube-private
only. Say so explicitly and refuse anything else until that result is reviewed.

## 2. Confirm the brief

The episode needs an operator-written `episodes/<id>/brief.md`. If it does not
exist or still contains template placeholders, stop and ask the operator to
fill it. Never invent a core message, a source, or a number.

## 3. Initialise the manifest

```bash
python -m pipeline init <id> --project projects/<YYYY-MM-DD>_<slug>
```

The slug comes from the working title. `init` reads the topic sheet; it refuses
a row with no topic or no sources.

If the manifest already exists, skip `init` — do not recreate it.

## 4. Preview the plan — before spending a render

```bash
python -m pipeline preview <id>
```

This compiles the scene plan without rendering and prints the cut sheet:
start/end times, narration, captions, visuals, then a lint.

**If the preview is BLOCKED, stop.** Do not render. The usual cause is that the
topic is not in the studio's curated planner list, so it fell back to
`deterministic_scene_plan` — generic template lines, 5–6 s scenes, and no
sources. Show the operator the cut sheet and the failing checks. A topic-
specific scene plan has to exist before this episode is rendered.

A passing preview means the plan has no template boilerplate, 1.5–3.5 s beats,
1–3 word caption chunks, ≤2 mascot scenes, a Curiosity Reveal, and sources.

## 5. Render

```bash
python -m pipeline produce <id>
```

This drives `AutoMake`:

```bash
python -m curiopuff make-video --topic "<topic>" --project projects/<slug> --json
```

Then it stamps every artifact's SHA-256, reads the studio QC report, and runs
the offline gate. It stops on the first blocking check and writes the reason to
the manifest.

On failure: print the failing check ids with their details, the tail of
`episodes/<id>/studio.log`, and stop. Do not retry blindly.

## 5. Surface the facts

```bash
python -m pipeline facts <id>
```

Print **every claim** with its risk level, caption, and whether a source is
needed, plus the episode's source list. Do not summarise them away.

Then stop and say:

```text
The render is validated. Read the claims above and the brief, then:

  python -m pipeline facts <id> --accept     # if the claims are right
  python -m pipeline reject <id> --phrase REVISE --reason "..."   # if not

Then: /curiopuff/review <id>
```

Do not accept facts on the operator's behalf. Accepting is a human attestation
that every claim matches a source.

## Hard rules

- Never publish, upload, or touch credentials.
- Never edit `episode.json`, an artifact, or its hash by hand.
- If the render fails, preserve the log and the manifest. Report the exact error.
