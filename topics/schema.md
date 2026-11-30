# Topic sheet schema

Source of truth: `topics/topics.xlsx` (sheet name: `topics`).

One row per episode. Never delete a row — set `status` to `failed` or
`archived` instead.

| Column | Type | Required | Notes |
| --- | --- | --- | --- |
| `episode_id` | text | yes | Stable ID, e.g. `ep03_why_ice_floats`. Primary key. |
| `topic` | text | yes | The subject in one line. |
| `working_title` | text | yes | Provisional YouTube title, ≤ 70 chars. |
| `key_points` | text | yes | 2–4 points, separated by `;`. |
| `sources` | text | yes | One URL per line, or `;`-separated. Every claim must map to one. |
| `status` | enum | yes | See below. |
| `priority` | int | yes | Lower number = higher priority. `1` is top. |
| `notes` | text | no | Operator notes, revision requests, Arena feedback. |

## Status values

| Status | Meaning |
| --- | --- |
| `pending` | Ready to be picked up by `/curiopuff/produce-next`. |
| `brief_ready` | `episodes/<id>/brief.md` written. |
| `sent_to_arena` | Handoff sent; waiting on Arena. |
| `rendering` | Arena is rendering. |
| `render_complete` | Arena reports done. |
| `downloaded` | MP4 + cover + sidecar saved locally and hashed. |
| `needs_review` | Dry-run passed; waiting for human approval. |
| `approved_youtube_private` | Operator said `APPROVE YOUTUBE PRIVATE`. |
| `approved_instagram` | Operator said `APPROVE INSTAGRAM`. |
| `approved_both` | Operator said `APPROVE BOTH`. |
| `published_youtube_private` | Live on YouTube as private. |
| `published_instagram` | Live on Instagram. |
| `published_both` | Live on both. |
| `failed` | See `notes` for the error. |
| `blocked` | Missing inputs or Arena failure; cannot proceed. |

## Selection rule

`/curiopuff/produce-next` selects the first `pending` row sorted by
`priority` ascending, then sheet order ascending. If two pending topics tie on
priority, it must ask the operator which one to produce. It never selects a
row that has already been produced (status ≠ `pending`), and refuses to
proceed when required fields (`topic`, `key_points`, `sources`) are empty.
